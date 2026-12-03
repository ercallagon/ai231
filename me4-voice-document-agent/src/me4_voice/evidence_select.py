"""Trigger for multi-part and list questions, which get wider hybrid evidence in E2E (bench_adapter).

On the audited ten held-out questions, packing the hybrid ranking to 48k reached 18/24 required facts, the same as V2
listwise selection, and GLM released the same facts on the six triggered questions with one call instead of two
(2026-12-03 ledger: "Wider GLM evidence instead of V2 selection"). V2 stays at ba6b826.
"""

import re

MULTI = re.compile(r"\b(?:summari[sz]e|compare|contrast|steps|strategies|priorities|measures|approaches|incentives|"
                   r"relationship|relate[sd]?)\b|\band\s+(?:identify|explain|describe|list|what|how|give|when|why|name)\b",
                   re.I)
ENUM = re.compile(r"\b(?:list(?:\s+down)?|enumerate|name\s+(?:the|all)|what\s+are\s+(?:the|all)|which\s+"
                  r"(?:[A-Za-z-]+\s+){0,5}?[a-z-]{3,}(?:s|ies)\b)", re.I)


def triggered(question):
    return bool(MULTI.search(question) or ENUM.search(question))


# The simple path is still used for direct lookups. Explanations, paired entities and requested examples can
# need several source pages even without the original explicit list/comparison triggers.
FACETS = re.compile(
    r"\b(?:explain|describe|examples|differences?|impact|differ|distinguish|causes?|consequences|"
    r"implications|pros and cons|advantages|disadvantages|what factors|how do|how does)\b"
    r"|\bwhat\b.{0,100}\ballow(?:s)?\b.{0,40}\bto do\b", re.I)
INVENTORY = re.compile(r"\b(?:countries|members|categories|requirements|options)\b", re.I)
QUESTION_START = re.compile(r"^(?:what|which|when|where|who|why|how|is|are|does|do|did|can|was|were)\b", re.I)


def needs_context(question):
    return bool(FACETS.search(question) or (
        not QUESTION_START.match(question.lstrip()) and len(question.split()) >= 4 and INVENTORY.search(question)
    ))
