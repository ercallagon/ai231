"""A bounded evaluator for the spreadsheet formulas Swift can reproduce exactly. Nothing is executed as code: a
formula is tokenised and parsed here, and only the listed functions run on Decimal values. Anything else (another
function, a name, an external or structured reference, a blank used in arithmetic, a cycle, a budget overrun) makes
the value unavailable; it is never replaced by zero or a guess."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN, ROUND_UP, localcontext
import re

MAX_STEPS, MAX_RANGE, MAX_DEPTH, MAX_FORMULA = 4_000_000, 60_000, 60, 2_000
EPOCH = date(1899, 12, 30)


class Unavailable(Exception):
    """Swift cannot reproduce this value."""


class SheetError(Unavailable):
    """A spreadsheet error (#DIV/0!, #N/A): what IFERROR catches."""


CELL = r"\$?[A-Z]{1,3}\$?\d{1,7}"
SHEET = r"(?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)!"
TOKEN = re.compile(
    rf"\s*(?:(?P<string>\"(?:[^\"]|\"\")*\")|(?P<ref>(?:{SHEET})?(?:{CELL}(?::{CELL})?|\$?[A-Z]{{1,3}}:\$?[A-Z]{{1,3}}))"
    r"|(?P<func>[A-Z][A-Z0-9.]*)\(|(?P<bool>TRUE|FALSE)(?![\w(])|(?P<number>\d+(?:\.\d+)?(?:E[+-]?\d{1,3})?)"
    r"|(?P<op><=|>=|<>|[-+*/^&=<>(),%]))")
REFERENCE = re.compile(r"(\$?)([A-Z]{1,3})(\$?)(\d{1,7})")


def column_number(letters):
    number = 0
    for char in letters:
        number = number * 26 + ord(char) - 64
    return number - 1


def column_letters(index):
    out = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        out = chr(65 + rest) + out
    return out


def shifted(formula, rows, columns):
    """A shared formula's text moved to another cell: relative references move, $ references stay."""
    def move(match):
        fixed_c, col, fixed_r, row = match.groups()
        col = col if fixed_c else column_letters(column_number(col) + columns)
        row = row if fixed_r else str(int(row) + rows)
        return f"{fixed_c}{col}{fixed_r}{row}"
    parts = re.split(r"(\"(?:[^\"]|\"\")*\"|'(?:[^']|'')*')", formula)
    return "".join(p if i % 2 else REFERENCE.sub(move, p) for i, p in enumerate(parts))


def tokens(formula):
    if len(formula) > MAX_FORMULA:
        raise Unavailable("formula too long")
    out, at, formula = [], 0, formula.strip().removeprefix("=").replace("_xlfn.", "")
    while at < len(formula):
        match = TOKEN.match(formula, at)
        if not match or match.end() == at:
            raise Unavailable("unsupported syntax")
        out.append((match.lastgroup, match[match.lastgroup]))
        at = match.end()
    return out


def parse(formula):
    items, at, depth = tokens(formula), 0, 0
    levels = (("=", "<>", "<", ">", "<=", ">="), ("&",), ("+", "-"), ("*", "/"), ("^",))

    def peek():
        return items[at] if at < len(items) else (None, None)

    def take(value=None):
        nonlocal at
        item = peek()
        if item[0] is None or value is not None and item[1] != value:
            raise Unavailable("unsupported syntax")
        at += 1
        return item

    def expression(level=0):
        nonlocal depth
        if level == len(levels):
            return unary()
        depth += 1
        if depth > MAX_DEPTH * 6:
            raise Unavailable("formula nested too deeply")
        node = expression(level + 1)
        while peek()[0] == "op" and peek()[1] in levels[level]:
            op = take()[1]
            node = ("op", op, node, expression(level if op == "^" else level + 1))
        depth -= 1
        return node

    def unary():
        if peek() in (("op", "-"), ("op", "+")):
            sign = take()[1]
            return ("neg", unary()) if sign == "-" else unary()
        node = primary()
        while peek() == ("op", "%"):
            take()
            node = ("op", "/", node, ("value", Decimal(100)))
        return node

    def primary():
        kind, value = take()
        if kind == "number":
            return ("value", Decimal(value))
        if kind == "string":
            return ("value", value[1:-1].replace('""', '"'))
        if kind == "bool":
            return ("value", value == "TRUE")
        if kind == "ref":
            return ("ref", value)
        if kind == "func":
            args = []
            while peek() != ("op", ")"):
                args.append(expression())
                if peek() != ("op", ")"):
                    take(",")
            take(")")
            return ("call", value, args)
        if value == "(":
            node = expression()
            take(")")
            return node
        raise Unavailable("unsupported syntax")

    node = expression()
    if at != len(items):
        raise Unavailable("unsupported syntax")
    return node


class Range(list):
    """Rows of cell values."""

    def flat(self):
        return [value for row in self for value in row]


def number(value):
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, Decimal):
        return value
    if value is None:
        raise Unavailable("blank cell used as a number")
    raise Unavailable("text used as a number")  # a spreadsheet may coerce it, so IFERROR must not take its fallback


ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def operand(value):
    """An arithmetic operand: a spreadsheet converts an unambiguous ISO date held as text. No other text is converted."""
    if isinstance(value, str) and ISO_DATE.fullmatch(value):
        try:
            serial = (date.fromisoformat(value) - EPOCH).days
        except ValueError:
            serial = 0
        if serial >= 61:
            return Decimal(serial)
    return number(value)


def ordered(a, b, op):
    """Excel ordering. Text is never converted in a comparison: it sorts above numbers and below TRUE/FALSE."""
    if a is None or b is None:
        raise Unavailable("blank cell compared")
    if isinstance(a, str) or isinstance(b, str):
        rank = lambda v: 2 if isinstance(v, bool) else 1 if isinstance(v, str) else 0
        a, b = ((rank(a), a.casefold() if isinstance(a, str) else 0),
                (rank(b), b.casefold() if isinstance(b, str) else 0))
    else:
        a, b = number(a), number(b)
    return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]


def same(a, b):
    if isinstance(a, str) and isinstance(b, str):
        return a.casefold() == b.casefold()
    return type(a) is type(b) and a == b


def criterion(spec):
    """SUMIFS-style condition: ">=10", "<>north", or an exact value. Wildcards are not supported."""
    op, wanted = "=", spec
    if isinstance(spec, str):
        match = re.match(r"(<=|>=|<>|=|<|>)?(.*)", spec, re.S)
        op, wanted = match[1] or "=", match[2]
        if "*" in wanted or "?" in wanted:
            raise Unavailable("wildcard criteria")
        if re.fullmatch(r"-?\d+(?:\.\d+)?", wanted):
            wanted = Decimal(wanted)

    def test(value):
        if op in ("=", "<>"):
            equal = value is not None and same(value, wanted)
            return equal if op == "=" else not equal
        if isinstance(wanted, Decimal) and isinstance(value, Decimal):
            return {"<": value < wanted, ">": value > wanted, "<=": value <= wanted, ">=": value >= wanted}[op]
        return False
    return test


class Workbook:
    """cells: {sheet: {(row, column): value}} with Decimal, str, bool or None; formulas: {(sheet, row, column): text}.
    saved: {key: value} the file's own formula results, used when this evaluator cannot compute."""

    def __init__(self, cells, formulas, saved, evaluation_datetime=None):
        self.cells, self.formulas, self.saved = cells, formulas, saved
        self.evaluation_datetime = evaluation_datetime
        self.sheets = {name.casefold(): name for name in cells}
        self.extent = {name: max((r for r, _ in found), default=0) for name, found in cells.items()}
        self.done, self.active, self.steps = {}, set(), 0
        self.ranges, self.stack, self.text_dates = {}, [], set()  # text_dates: formulas that compared a text date

    def spend(self, amount=1):
        self.steps += amount
        if self.steps > MAX_STEPS:
            raise Unavailable("calculation budget spent")

    def result(self, key):
        """(state, value): "cached" the file's result (reproduced, or not reproducible here), "computed" by this
        evaluator for a formula with no saved result, else "unavailable" (also when the two disagree)."""
        saved = self.saved.get(key)
        try:
            value = self.evaluate(key)
        except SheetError:
            return "unavailable", None
        except (Unavailable, ArithmeticError, RecursionError):
            return ("cached", saved) if saved is not None else ("unavailable", None)
        if saved is None or self.volatile(parse(self.formulas[key])):
            return "computed", value
        if isinstance(saved, Decimal) and isinstance(value, Decimal):
            agree = abs(saved - value) <= max(abs(value) * Decimal("1e-9"), Decimal("1e-9"))
        else:
            agree = same(saved, value)
        return ("cached", saved) if agree else ("unavailable", None)

    def volatile(self, node):
        if node[0] == "call":
            return node[1] in {"TODAY", "NOW"} or any(self.volatile(arg) for arg in node[2])
        return any(self.volatile(child) for child in node[1:] if isinstance(child, tuple))

    def evaluate(self, key):
        if key in self.done:
            outcome = self.done[key]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        if key in self.active or len(self.active) >= MAX_DEPTH:
            raise Unavailable("circular or too deep")
        self.active.add(key)
        self.stack.append(key)
        try:
            value = self.value(parse(self.formulas[key]), key[0])
            if isinstance(value, Range) or value is None:
                raise Unavailable("no single value")
            self.done[key] = value
            return value
        except (Unavailable, ArithmeticError, ValueError, OverflowError, RecursionError, TypeError, IndexError) as error:
            self.done[key] = error if isinstance(error, Unavailable) else Unavailable(type(error).__name__)
            raise self.done[key] from None
        finally:
            self.active.discard(key)
            self.stack.pop()

    def cell(self, sheet, row, column):
        self.spend()
        key = (sheet, row, column)
        if key in self.formulas:
            state, value = self.result(key)
            if state == "unavailable":
                error = self.done.get(key)
                if isinstance(error, SheetError):
                    raise error
                raise Unavailable("depends on an unavailable value")
            return value
        return self.cells[sheet].get((row, column))

    def reference(self, text, current):
        name, _, span = text.rpartition("!")
        if name:
            name = name.strip("'").replace("''", "'")
            if name.casefold() not in self.sheets:
                raise Unavailable("unknown or external sheet")
            current = self.sheets[name.casefold()]
        first, _, last = span.replace("$", "").partition(":")
        if first.isalpha():
            top, bottom = 1, self.extent[current]
            left, right = column_number(first), column_number(last)
        else:
            a, b = REFERENCE.fullmatch(first), REFERENCE.fullmatch(last or first)
            top, bottom, left, right = int(a[4]), int(b[4]), column_number(a[2]), column_number(b[2])
        if not last:
            return self.cell(current, top, left)
        if (bottom - top + 1) * (right - left + 1) > MAX_RANGE:
            raise Unavailable("range too large")
        span = (current, top, bottom, left, right)
        if span not in self.ranges:  # repeated lookups over one table read it once; only complete ranges are kept
            self.ranges[span] = Range([self.cell(current, r, c) for c in range(left, right + 1)]
                                      for r in range(top, bottom + 1))
        found = self.ranges[span]
        found.text_dated = any((current, r, c) in self.text_dates for r in range(top, bottom + 1)
                               for c in range(left, right + 1)) if left == right else False
        return found

    def value(self, node, sheet):
        self.spend()
        kind = node[0]
        if kind == "value":
            return node[1]
        if kind == "ref":
            return self.reference(node[1], sheet)
        if kind == "neg":
            return -operand(self.value(node[1], sheet))
        if kind == "call":
            return self.call(node[1], node[2], sheet)
        op, a, b = node[1], self.value(node[2], sheet), self.value(node[3], sheet)
        if isinstance(a, Range) or isinstance(b, Range):
            raise Unavailable("array arithmetic")
        if op == "&":
            if a is None or b is None:
                raise Unavailable("blank cell joined")
            return "".join(format(v, "f") if isinstance(v, Decimal) else str(v) for v in (a, b))
        if op in ("=", "<>"):
            if a is None and b == "" or b is None and a == "":  # a blank cell equals empty text
                return op == "="
            if a is None or b is None:
                raise Unavailable("blank cell compared")
            return same(a, b) == (op == "=")
        if op in ("<", ">", "<=", ">="):
            if self.stack and any(isinstance(x, str) and ISO_DATE.fullmatch(x) and not isinstance(y, str)
                                  for x, y in ((a, b), (b, a))):
                self.text_dates.add(self.stack[-1])
            return ordered(a, b, op)
        a, b = operand(a), operand(b)
        with localcontext() as context:
            context.prec = 28
            if op == "/":
                if b == 0:
                    raise SheetError("#DIV/0!")
                return a / b
            if op == "^":
                if abs(b) > 100:
                    raise Unavailable("exponent too large")
                return a ** b
            return a + b if op == "+" else a - b if op == "-" else a * b

    def call(self, name, args, sheet):
        def get(i):
            return self.value(args[i], sheet)

        def numbers():
            out = []
            for i in range(len(args)):
                found = get(i)
                if isinstance(found, Range):  # ranges skip text and blanks, as spreadsheets do
                    out += [v for v in found.flat() if isinstance(v, Decimal)]
                else:
                    out.append(number(found))
            return out

        def column(i):
            found = get(i)
            if not isinstance(found, Range):
                raise Unavailable("a range is required")
            return found.flat()

        def matching(pairs, size):
            keep = [True] * size
            for cells, spec in pairs:
                found = get(cells)
                if getattr(found, "text_dated", False) and self.stack:  # a count over such results inherits the note
                    self.text_dates.add(self.stack[-1])
                if not isinstance(found, Range):
                    raise Unavailable("a range is required")
                values, test = found.flat(), criterion(get(spec))
                if len(values) != size:
                    raise Unavailable("ranges differ in size")
                keep = [k and test(v) for k, v in zip(keep, values)]
                self.spend(size)
            return keep

        def total(values, keep):
            if len(values) != len(keep):
                raise Unavailable("ranges differ in size")
            return [v for v, k in zip(values, keep) if k and isinstance(v, Decimal)]

        def mean(values):
            if not values:
                raise SheetError("#DIV/0!")
            return sum(values, Decimal(0)) / len(values)

        count = len(args)
        if name == "SUM":
            return sum(numbers(), Decimal(0))
        if name == "AVERAGE":
            return mean(numbers())
        if name in ("MIN", "MAX"):
            found = numbers()
            if not found:
                raise Unavailable("nothing to compare")
            return (min if name == "MIN" else max)(found)
        if name in ("LARGE", "SMALL") and count == 2:
            found = get(0)
            values = [v for v in (found.flat() if isinstance(found, Range) else [found]) if isinstance(v, Decimal)]
            self.spend(len(values))
            k = number(get(1))
            if k != k.to_integral_value() or not 1 <= k <= len(values):
                raise SheetError("#NUM!")
            return sorted(values, reverse=name == "LARGE")[int(k) - 1]
        if name == "COUNT":
            return Decimal(len(numbers()))
        if name == "COUNTA":
            return Decimal(sum(v is not None for i in range(count) for v in column(i)))
        if name == "ABS" and count == 1:
            return abs(number(get(0)))
        if name in ("ROUND", "ROUNDUP", "ROUNDDOWN") and count == 2:
            places = int(number(get(1)))
            if abs(places) > 10:
                raise Unavailable("precision")
            mode = {"ROUND": ROUND_HALF_UP, "ROUNDUP": ROUND_UP, "ROUNDDOWN": ROUND_DOWN}[name]
            return number(get(0)).quantize(Decimal(1).scaleb(-places), rounding=mode)
        if name == "IF" and count in (2, 3):
            condition = get(0)
            if condition is None:
                raise Unavailable("blank condition")
            if number(condition):
                return get(1)
            return get(2) if count == 3 else False
        if name == "IFERROR" and count == 2:
            try:
                return get(0)
            except SheetError:
                return get(1)
        if name in ("AND", "OR") and count:
            found = [bool(number(get(i))) for i in range(count)]
            return all(found) if name == "AND" else any(found)
        if name == "NOT" and count == 1:
            return not number(get(0))
        if name in ("SUMIF", "AVERAGEIF") and count in (2, 3):
            keep = matching([(0, 1)], len(column(0)))
            found = total(column(2 if count == 3 else 0), keep)
            return sum(found, Decimal(0)) if name == "SUMIF" else mean(found)
        if name == "COUNTIF" and count == 2:
            return Decimal(sum(matching([(0, 1)], len(column(0)))))
        if name in ("SUMIFS", "AVERAGEIFS", "MINIFS", "MAXIFS") and count >= 3 and count % 2:
            values = column(0)
            found = total(values, matching([(i, i + 1) for i in range(1, count, 2)], len(values)))
            if name == "SUMIFS":
                return sum(found, Decimal(0))
            if name == "AVERAGEIFS":
                return mean(found)
            if not found:
                raise Unavailable("nothing matched")
            return (min if name == "MINIFS" else max)(found)
        if name == "COUNTIFS" and count >= 2 and not count % 2:
            return Decimal(sum(matching([(i, i + 1) for i in range(0, count, 2)], len(column(0)))))
        if name == "SUMPRODUCT" and count:
            columns = [column(i) for i in range(count)]
            if len({len(c) for c in columns}) != 1:
                raise Unavailable("ranges differ in size")
            sum_ = Decimal(0)
            for row in zip(*columns):
                product = Decimal(1)
                for v in row:  # SUMPRODUCT counts non-numeric entries (a header, a blank) as zero
                    product *= v if isinstance(v, Decimal) else Decimal(0)
                sum_ += product
            return sum_
        if name == "VLOOKUP" and count == 4 and not number(get(3)):  # exact match only
            wanted, table, index = get(0), get(1), int(number(get(2)))
            if not isinstance(table, Range) or not 1 <= index <= len(table[0]):
                raise Unavailable("bad lookup table")
            for row in table:
                self.spend()
                if row[0] is not None and same(row[0], wanted):
                    return row[index - 1]
            raise SheetError("#N/A")
        if name == "XLOOKUP" and count in (3, 4):
            wanted, keys, values = get(0), column(1), column(2)
            if len(keys) != len(values):
                raise Unavailable("ranges differ in size")
            for key, value in zip(keys, values):
                self.spend()
                if key is not None and same(key, wanted):
                    return value
            if count == 4:
                return get(3)
            raise SheetError("#N/A")
        if name == "MATCH" and count == 3 and not number(get(2)):
            wanted = get(0)
            for position, value in enumerate(column(1), 1):
                self.spend()
                if value is not None and same(value, wanted):
                    return Decimal(position)
            raise SheetError("#N/A")
        if name == "INDEX" and count in (2, 3):
            table, row = get(0), int(number(get(1)))
            col = int(number(get(2))) if count == 3 else 1
            if not isinstance(table, Range):
                raise Unavailable("a range is required")
            if count == 2 and len(table) == 1:
                row, col = 1, row
            if not (1 <= row <= len(table) and 1 <= col <= len(table[0])):
                raise SheetError("#REF!")
            return table[row - 1][col - 1]
        if name in {"TODAY", "NOW"} and count == 0:
            if self.evaluation_datetime is None:
                raise Unavailable("volatile formula needs an explicit evaluation datetime")
            moment = self.evaluation_datetime
            if isinstance(moment, date) and not isinstance(moment, datetime):
                moment = datetime.combine(moment, time())
            day = (moment.date() - EPOCH).days
            fraction = (Decimal(moment.hour * 3600 + moment.minute * 60 + moment.second)
                        + Decimal(moment.microsecond) / Decimal(1_000_000)) / Decimal(86400)
            return Decimal(day) + (fraction if name == "NOW" else Decimal(0))
        if name == "DATE" and count == 3:
            year, month, day = (int(number(get(i))) for i in range(3))
            year, month = year + (month - 1) // 12, (month - 1) % 12 + 1
            return Decimal((date(year, month, 1) + timedelta(days=day - 1) - EPOCH).days)
        if name == "DATEVALUE" and count == 1:
            value = get(0)
            if not isinstance(value, str):
                raise SheetError("#VALUE!")
            try:
                return Decimal((date.fromisoformat(value.strip()) - EPOCH).days)
            except ValueError:
                raise SheetError("#VALUE!") from None
        if name == "VALUE" and count == 1:
            value = get(0)
            if isinstance(value, Decimal):
                return value
            if not isinstance(value, str):
                raise SheetError("#VALUE!")
            text = value.strip()
            if re.fullmatch(r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?", text):
                percent = text.endswith("%")
                parsed = Decimal(text.removesuffix("%").replace(",", ""))
                return parsed / 100 if percent else parsed
            raise SheetError("#VALUE!")
        if name == "TEXT" and count == 2:
            value, pattern = get(0), get(1)
            if not isinstance(pattern, str) or not isinstance(value, Decimal):
                raise Unavailable("TEXT needs a numeric value and text format")
            fmt = pattern.casefold()
            if fmt in {"yyyy-mm-dd", "mm/dd/yyyy", "m/d/yyyy"}:
                if value < 61:
                    raise Unavailable("date before March 1900")
                day = EPOCH + timedelta(days=int(value))
                return day.strftime("%Y-%m-%d" if fmt == "yyyy-mm-dd" else
                                    "%m/%d/%Y" if fmt == "mm/dd/yyyy" else "%-m/%-d/%Y")
            match = re.fullmatch(r"(#,##0|0)(?:\.(0+))?(%)?", pattern)
            if not match:
                raise Unavailable("unsupported TEXT format")
            places, percent = len(match[2] or ""), bool(match[3])
            shown = value * (100 if percent else 1)
            rounded = shown.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
            result = f"{rounded:,.{places}f}" if match[1].startswith("#,") else f"{rounded:.{places}f}"
            return result + ("%" if percent else "")
        if name in {"RANK", "RANK.EQ"} and count in (2, 3):
            value, values = number(get(0)), column(1)
            order = int(number(get(2))) if count == 3 else 0
            if order not in (0, 1):
                raise Unavailable("RANK order must be zero or one")
            numeric = [v for v in values if isinstance(v, Decimal)]
            if not any(v == value for v in numeric):
                raise SheetError("#N/A")
            return Decimal(1 + sum(v > value if order == 0 else v < value for v in numeric))
        if name in ("YEAR", "MONTH", "DAY") and count == 1:
            serial = number(get(0))
            if serial < 61:
                raise Unavailable("date before March 1900")
            return Decimal(getattr(EPOCH + timedelta(days=int(serial)), name.lower()))
        raise Unavailable(f"unsupported function {name}")
