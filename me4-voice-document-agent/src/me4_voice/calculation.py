"""Bounded calculation plans over cited values, with no Python code execution."""
import ast
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
import operator
import os
import re

from .agent_loop import figures

QUESTION = re.compile(
    r"\b(?:arithmetic|average|mean|median|difference|percentage points|total|sum|calculate|compute|"
    r"how many|how much|aggregate|higher|lower|larger|smaller|fewer|more than|less than|"
    r"growth rate|increase|decrease|binary search)\b", re.I)
PROMPT = (
    "For a calculation requested by the question, put {result} where the result belongs and supply its "
    "expression after the citation bar, e.g. [1.3, 1.4 | round(mean(7.21, 6.40), 2)]. "
    "Cite the value rows and the headers or sentences establishing measure, period and units. "
    "Use the same measure, period, units and requested population for every operand unless the question "
    "explicitly asks to compare them. Exclude subtotal rows from aggregates of their components. A printed "
    "total is a direct lookup. Do not relabel it as an average. Do not calculate from detached series. "
    "Supported expressions include + - * /, mean, median, sum, min, max, count, ceil, floor, log2, round, "
    "and one numeric comparison (<, <=, >, >=, ==, !=), which returns Yes or No. "
    "Use count on distinct stated entries represented by their numeric labels, and cite each entry."
)
GROWTH_PROMPT = (
    " Growth expressions: root(x, n), power(x, n), and cagr(start, end, periods) for compound annual growth in percent; "
    "write periods from the cited or asked years, e.g. cagr(9.8, 20, 2030 - 2023)."
)


def growth_prompt():
    """Opt-in (ME4_GROWTH_CALC=1): tell the generator about the bounded growth operations, which the executor always
    accepts with sourced arguments. hr-120 released a scoped 10.73% only with this clause (2026-12-03)."""
    return GROWTH_PROMPT if os.getenv("ME4_GROWTH_CALC") == "1" else ""


EQUALS = re.compile(r"(?<![<>=!])=(?!=)")
FRACTION = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)")
DECIMAL = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)")
GROUPED = re.compile(r"(?<!\d)\d{1,3}(?:[ ,\u00a0\u202f]\d{3})+(?!\d)")
SCALED = re.compile(r"(?<!\w)(\d+(?:\.\d+)?)\s+(thousand|million|billion|trillion)\b", re.I)
SCALE = {name: Decimal(1000) ** n for n, name in enumerate(("thousand", "million", "billion", "trillion"), 1)}
WORDS = re.compile(r"\b(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b", re.I)
SMALL = dict(zip("zero one two three four five six seven eight nine ten eleven twelve".split(), range(13)))
BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
COMPARE = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
           ast.Eq: operator.eq, ast.NotEq: operator.ne}


def enabled():
    return os.getenv("ME4_EVIDENCE_REASONING") == "1"


def numeric_text(text):
    text = GROUPED.sub(lambda m: re.sub(r"\D", "", m[0]), text)
    return WORDS.sub(lambda m: str(SMALL[m[0].lower()]), text)


def allowed_values(text):
    normalized = numeric_text(text)
    return {Decimal(value) for value in figures(normalized)} | {
        Decimal(m[1]) * SCALE[m[2].lower()] for m in SCALED.finditer(normalized)
    }


def evaluate(expression, evidence):
    """Calculate a scalar or Yes/No using only sourced literals and a fixed operator set."""
    if not expression or len(expression) > 320:
        raise ValueError("missing or oversized calculation")
    expr, *reported = EQUALS.split(expression.replace("×", "*").replace("÷", "/"), maxsplit=1)
    expr = expr.strip()
    if not re.search(r"\b[a-z][a-z0-9]*\s*\(", expr, re.I):
        expr = GROUPED.sub(lambda m: re.sub(r"\D", "", m[0]), expr)
    tree = ast.parse(expr, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 100:
        raise ValueError("calculation is too complex")
    allowed = allowed_values(evidence)

    def literal(node):
        token = ast.get_source_segment(expr, node) or ""
        if not isinstance(node, ast.Constant) or not DECIMAL.fullmatch(token):
            raise ValueError("expected a decimal literal")
        return Decimal(token)

    def number(node):
        if isinstance(node, ast.Constant) or (isinstance(node, ast.UnaryOp)
                                              and type(node.op) in (ast.UAdd, ast.USub)
                                              and isinstance(node.operand, ast.Constant)):
            value = literal(node if isinstance(node, ast.Constant) else node.operand)
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
                value = -value
            if value not in allowed:
                raise ValueError("calculation operand absent from evidence")
            return value
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
            return number(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
        if isinstance(node, ast.BinOp) and type(node.op) in BINARY:
            return BINARY[type(node.op)](number(node.left), number(node.right))
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.keywords or not node.args:
            raise ValueError("unsupported calculation")
        name = node.func.id
        if name == "round" and len(node.args) == 2:
            places = literal(node.args[1])
            if places == int(places) and 0 <= places <= 8:
                return number(node.args[0]).quantize(Decimal(1).scaleb(-int(places)))
            raise ValueError("unsupported precision")
        values = [number(arg) for arg in node.args]
        if name == "mean":
            return sum(values, Decimal(0)) / len(values)
        if name == "median":
            middle = len(values) // 2
            values.sort()
            return values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
        if name == "count" and len(values) == len(set(values)):
            return Decimal(len(values))
        if name in ("min", "max", "sum"):
            return {"min": min, "max": max, "sum": sum}[name](values)
        if name in ("root", "power", "cagr") and len(values) == (3 if name == "cagr" else 2):
            # bounded growth arithmetic (hr-120): every argument is a sourced literal or derived from them
            if name == "cagr":
                start, end, periods = values
                if start <= 0 or end <= 0 or periods != int(periods) or not 1 <= periods <= 100:
                    raise ValueError("growth rate outside its domain")
                return ((end / start) ** (Decimal(1) / periods) - 1) * 100
            base, degree = values
            if name == "root":
                if base < 0 or degree != int(degree) or not 2 <= degree <= 100:
                    raise ValueError("root outside its domain")
                return base ** (Decimal(1) / degree)
            if abs(degree) > 100 or (base < 0 and degree != int(degree)) or (base == 0 and degree <= 0):
                raise ValueError("power outside its domain")
            return base ** degree
        if len(values) == 1:
            value = values[0]
            if name in ("ceil", "floor"):
                return value.to_integral_value(rounding={"ceil": ROUND_CEILING, "floor": ROUND_FLOOR}[name])
            if name == "log2" and value > 0:
                log = value.ln() / Decimal(2).ln()
                # Decimal.ln introduces rounding even for some exact powers of two.
                return log.quantize(Decimal("0.000000000001"))
        raise ValueError("unsupported calculation")

    with localcontext() as context:
        context.prec = 40
        node = tree.body
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE:
            return "Yes" if COMPARE[type(node.ops[0])](number(node.left), number(node.comparators[0])) else "No"
        result = number(node)
        if not result.is_finite() or abs(result) >= Decimal("1e24"):
            raise ValueError("calculation result out of range")
        if reported:
            stated = reported[0].strip().removesuffix("%").strip().replace(",", "")
            if fraction := FRACTION.fullmatch(stated):
                # hr-189 "mean(...) = 33/5": an exact stated ratio is checked against the executed operands, never used
                # as an operand itself (2026-12-03)
                numerator, denominator = Decimal(fraction[1]), Decimal(fraction[2])
                if not denominator or result != numerator / denominator:
                    raise ValueError("stated calculation result differs from execution")
            else:
                expected = Decimal(stated)
                precision = min(8, max(0, -expected.as_tuple().exponent))
                if result.quantize(Decimal(1).scaleb(-precision)) != expected:
                    raise ValueError("stated calculation result differs from execution")
        return format(result.quantize(Decimal("0.0000000001")).normalize(), "f")
