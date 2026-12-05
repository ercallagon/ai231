"""Conservative normalisation and follow-ups for indexed basket and classified CSV requests."""

import re

from . import analysis, tables

DIGITS = dict(zip("zero one two three four five six seven eight nine".split(), "0123456789"))
UNITS = {"gram": "g", "grams": "g", "kilogram": "kg", "kilograms": "kg",
         "milliliter": "ml", "milliliters": "ml", "millilitre": "ml", "millilitres": "ml",
         "liter": "l", "liters": "l", "litre": "l", "litres": "l"}
UNIT = "|".join([*UNITS, "kg", "ml", "g", "l"])
DIGIT = "|".join(DIGITS)
SPEC = re.compile(rf"(?<!\w)(\d+(?:\.\d+)?)\s*({UNIT})\b")
ORDINALS = {"first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4}
QUANTITY = "|".join([r"\d{1,4}", *analysis.QUANTITY])


def product_text(text):
    """Equivalent spellings only. Never change a number or a unit."""
    text = re.sub(r"(?<=\w)[‐‑–-](?=\w)", " ", text.casefold())
    text = re.sub(rf"\b(?:{DIGIT})(?:\s+(?:{DIGIT}))+(?=\s+(?:{UNIT})\b)",
                  lambda match: "".join(DIGITS[word] for word in match[0].split()), text)
    text = re.sub(r"\b(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?=\s+(?:"
                  + UNIT + r")\b)",
                  lambda match: str(20 + 10 * "twenty thirty forty fifty sixty seventy eighty ninety".split().index(
                      match[0])), text)
    text = SPEC.sub(lambda m: m[1] + UNITS.get(m[2], m[2]), text)
    text = re.sub(r"\b(\d+)s(?=\s+pack\b)", r"\1", text)
    return re.sub(r"\b(?:" + "|".join(analysis.NUMBER_WORDS) + r")\b",
                  lambda m: analysis.NUMBER_WORDS[m[0]], " ".join(text.split()))


def revise_basket(previous, correction):
    """Edit only an explicit ordinal quantity and/or a uniquely referenced numeric specification."""
    if not re.search(r"\bbasket\b", previous, re.I):
        return None
    quantity = re.match(rf"(?:actually[ ,]+)?(?:change|make) the ({'|'.join(ORDINALS)}) item to ({QUANTITY})\b",
                        correction, re.I)
    spec = re.search(r"\b(?:is|to|should be)\s+(\d+(?:\.\d+)?)(kg|ml|g|l)[ ,.]*(?:not|instead of)\s+"
                     r"(\d+(?:\.\d+)?)(kg|ml|g|l)?\b", product_text(correction))
    if not quantity and not spec:
        return None
    if quantity:
        start = re.search(rf"[.!?:]\s*(?={QUANTITY}\s+)|\b(?:basket of|buying)\s+(?={QUANTITY}\s+)",
                          previous, re.I)
        if not start:
            return ""
        tail = previous[start.end():]
        # Only count explicit item starts separated by list punctuation or conjunctions.
        starts = list(re.finditer(rf"(?:^|[,;]\s*(?:and\s+)?|\band\s+)(?P<count>{QUANTITY})(?=\s|\s*[×x])",
                                  tail, re.I))
        ordinal = ORDINALS[quantity[1].lower()]
        if ordinal >= len(starts):
            return ""
        a, b = starts[ordinal].span("count")
        item_end = starts[ordinal + 1].start() if ordinal + 1 < len(starts) else len(tail)
        descriptor = re.split(r"[.!?,;]|\band\b", correction[quantity.end():], maxsplit=1, flags=re.I)[0]
        if descriptor.strip():
            described = set(analysis.source_tokens(product_text(descriptor))) - {"of", "the", "x"}
            original = set(analysis.source_tokens(product_text(tail[b:item_end])))
            if described - original:
                return ""
        a, b = start.end() + a, start.end() + b
        previous = previous[:a] + quantity[2] + previous[b:]
    if spec:
        previous = product_text(previous)
        old = re.compile(rf"(?<![\w.]){re.escape(spec[3] + (spec[4] or spec[2]))}(?!\w)")
        if len(old.findall(previous)) != 1:
            return ""
        previous = old.sub(spec[1] + spec[2], previous)
    return previous


def classified_export(db, question):
    """Ask for a subcategory when a vague additional label could broaden a CSV export."""
    if not analysis.wants_local_csv(question):
        return None
    catalog = tables.catalog(db)
    named = analysis.named_paths(catalog, question)
    if len(named) != 1:
        return None
    text = " ".join(analysis.source_tokens(question))
    for table in catalog:
        columns = {analysis.field_words(c["name"]): c["name"] for c in table["columns"]}
        sub = columns.get("sub category") or columns.get("subcategory")
        if table["path"] not in named or "category" not in columns or not sub:
            continue
        labels = {}
        for _, row in analysis.load(db, table):
            if row[columns["category"]] and row[sub]:
                labels.setdefault(row[columns["category"]], set()).add(row[sub])
        matched = [(category, children) for category, children in labels.items()
                   if f" {' '.join(analysis.source_tokens(category))} " in f" {text} "]
        if len(matched) != 1:
            continue
        category, children = matched[0]
        category_words = " ".join(analysis.source_tokens(category))
        selected = [child for child in children if f" {' '.join(analysis.source_tokens(child))} " in f" {text} "]
        if (len(children) > 1
                and not selected
                and re.search(rf"\b\w+\s+and\s+{re.escape(category_words)}\b", text)):
            options = ", ".join(sorted(children, key=lambda name: (-len(set(analysis.source_tokens(name)) & set(text.split())), name))[:5])
            return tables.outcome("abstained", f"Do you mean all {category}, or a subcategory such as {options}?",
                                  "subcategory_unclear")
        # A narrow path for one named table, explicit category, optional known subcategory, one price
        # threshold and a complete column list. Everything outside this shape uses the existing planner.
        match = re.fullmatch(
            r"(?:export|make|generate) [^.!?]+? of (?P<subject>[^.!?]+?)(?:priced|(?:unit )?price(?: in pesos)?) "
            r"(above|below|at least|at most) (\d+(?:\.\d+)?)(?: pesos)?[.,]? "
            r"include only ([^.!?]+)[.!]?(?: keep it local[.!]?)?"
            r"(?: restrict the category or subcategory to [\w -]+[.!]?)?",
            question, re.I)
        if not match or len(selected) > 1 or table["truncated"]:
            continue
        subject_words = set(analysis.source_tokens(match["subject"]))
        permitted = set(analysis.source_tokens(table["path"].rsplit("/", 1)[-1])) | {
            "rows", "in", "from", "the", "and", "inventory", "of", "with"}
        permitted.update(analysis.source_tokens(category))
        for child in selected:
            permitted.update(analysis.source_tokens(child))
        if subject_words - permitted:
            continue
        projected = [re.sub(r"\s+in pesos$", "", s.strip(), flags=re.I)
                     for s in re.split(r",\s*(?:and\s+)?|\s+and\s+", match[4], flags=re.I)]
        if any(analysis.field_words(name) not in columns for name in projected):
            continue
        prices = [name for field, name in columns.items() if re.fullmatch(r"(?:unit )?price", field)]
        if len(prices) != 1:
            continue
        filters = [{"column": columns["category"], "op": "eq", "value": category}]
        if selected:
            filters.append({"column": sub, "op": "eq", "value": selected[0]})
        filters.append({"column": prices[0], "op": {"above": "gt", "below": "lt", "at least": "ge",
                        "at most": "le"}[match[2].casefold()], "value": match[3]})
        plan = {"abstain": False, "table": table["id"],
                "join": {"table": "", "column": "", "other_column": "", "type": "inner"},
                "derived": [], "filters": filters, "group_by": [], "measures": [], "sort": [], "limit": 0,
                "columns": [columns[analysis.field_words(name)] for name in projected]}
        if sum(t["path"] == table["path"] and any(analysis.field_words(c["name"]) in {"sub category", "subcategory"}
                                                 for c in t["columns"]) for t in catalog) != 1:
            return None
        result = analysis.run(db, catalog, plan)
        analysis.check_sources([table])
        return analysis.render_answer(plan, result, question)
    return None


def revise_export(previous, correction):
    """A clarification adds one category while retaining the original export fields and conditions."""
    if not analysis.wants_local_csv(previous):
        return None
    limit = re.fullmatch(r"(?:actually[ ,]+)?(?:(?:make it|use) )?"
                         r"(above|below|at least|at most) (\d+(?:\.\d+)?)(?: pesos)?[.!]?", correction, re.I)
    if limit:
        threshold = re.compile(r"(\b(?:priced|(?:unit )?price(?: in pesos)?) )"
                               r"(?:above|below|at least|at most) \d+(?:\.\d+)?", re.I)
        if len(threshold.findall(previous)) != 1:
            return None
        return threshold.sub(lambda match: f"{match[1]}{limit[1]} {limit[2]}", previous)
    match = re.fullmatch(r"(?:actually[ ,]+)?(?:only|just|use(?: only)?) ([\w][\w -]{1,60})[.!]?", correction, re.I)
    if not match:
        return None
    return previous + f" Restrict the category or subcategory to {match[1].strip()}."
