"""Experimental incumbent-harness evidence reads followed by one JSON-Schema synthesis call."""

from functools import cache
import json
from time import perf_counter

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict

from me4_voice import agent, research
from me4_voice.llm import chat_model


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str
    text: str
    quote: str


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    abstain: bool
    claims: list[Claim]


PROMPT = """Answer every requested part using only the supplied evidence. Each claim must cite an exact supplied
evidence_id and an exact contiguous quote from that record. Resolve entities precisely: a regional population is
not a city population. For a requested publisher, use only its supplied evidence. For a summary, cover each
distinct current event supported by the records. Leave unsupported parts unanswered and set abstain true if any
requested part lacks support. Keep each claim concise and factual."""


def turn(question, read_local, read_public, tool_request, synthesis_request, *,
         today, domains=(), public_clause=None, trace=None, history=(), allowed_kinds=("documents", "web"),
         document_query=None, web_query=None):
    """The caller supplies the authorized public clause and domains for an already scoped mixed request."""
    started = perf_counter()
    allowed_kinds = set(allowed_kinds)
    if not allowed_kinds or not allowed_kinds <= {"documents", "web"}:
        return {"status": "abstained", "claims": [], "latency_ms": (perf_counter()-started)*1000, "trace": trace}
    records = {}
    checks = []
    available = set()

    def save(kind, rows):
        kept = []
        for row in rows:
            record = dict(row)
            if kind == "web" and domains and not research.domain_match(record.get("source", ""), domains,
                                                                         secure=True):
                checks.append({"id": record.get("id"), "accepted": False, "reason": "domain"})
                continue
            identity = str(record["id"])
            if identity in records and records[identity] != record:
                checks.append({"id": identity, "accepted": False, "reason": "duplicate_id"})
                continue
            records[identity] = record
            available.add(kind)
            kept.append({"id": identity, "source": record.get("source"), "locator": record.get("locator"),
                         "text": record["text"]})
        return json.dumps(kept, ensure_ascii=False)

    @tool(return_direct=True)
    @cache
    def documents() -> str:
        """Retrieve local original evidence records for this request."""
        return save("documents", read_local(document_query or question))

    @tool(return_direct=True)
    @cache
    def web() -> str:
        """Retrieve public evidence, enforcing the request's original source restriction."""
        query = web_query or public_clause or question
        return save("web", read_public(query, domains))

    @tool(return_direct=True)
    def mixed_evidence() -> str:
        """Retrieve both local records and records from the authorized public source."""
        values = {}
        if "documents" in allowed_kinds:
            values["documents"] = json.loads(documents.invoke({}))
        if "web" in allowed_kinds:
            values["web"] = json.loads(web.invoke({}))
        return json.dumps(values, ensure_ascii=False)

    if public_clause is not None and (not domains or public_clause == question
                                     or public_clause not in agent.web_clauses(question).values()):
        return {"status": "abstained", "claims": [], "latency_ms": (perf_counter()-started)*1000, "trace": trace}

    def recorder(messages, tools):
        name = ",".join(tool["function"]["name"] for tool in tools) or "agent"
        if trace is not None:
            trace.setdefault("calls", []).append(name)
        return tool_request(messages, tools)

    if allowed_kinds == {"documents", "web"} and public_clause is not None:
        read_tools = [mixed_evidence]
    elif allowed_kinds == {"documents", "web"}:
        read_tools = [documents, web]
    else:
        read_tools = [documents if "documents" in allowed_kinds else web]
    native = create_agent(chat_model(recorder), read_tools,
                          middleware=[ModelCallLimitMiddleware(run_limit=1, exit_behavior="end")],
                          system_prompt=f"Today is {today.isoformat()}. Call the appropriate evidence read tool. "
                                        "It uses the current request and the caller's source restrictions. "
                                        "A separate step will synthesize the answer.")
    context = agent.recent_context(history) if history else []
    native.invoke({"messages": [("user", json.dumps({"question": question, "recent_turns": context},
                                                        ensure_ascii=False))]}, {"max_concurrency": 1})
    if not records:
        return {"status": "abstained", "claims": [], "latency_ms": (perf_counter()-started)*1000,
                "trace": trace}
    missing = sorted(allowed_kinds - available) if len(allowed_kinds) > 1 and public_clause is not None else []
    data, elapsed = synthesis_request(PROMPT, json.dumps({"question": question, "as_of": today.isoformat(),
                                                         "recent_turns": context,
                                                         "missing_source_kinds": missing,
                                                         "evidence": list(records.values())},
                                                         ensure_ascii=False), "native_grounded_answer",
                                     Answer.model_json_schema(), max_tokens=1200, effort="minimal")
    if trace is not None:
        trace.setdefault("calls", []).append("native_grounded_answer")
        trace["evidence_ids"] = list(records)
        trace["rejections"] = checks
    try:
        choice = data["choices"][0]
        if choice["finish_reason"] != "stop":
            raise ValueError("incomplete synthesis")
        parsed = Answer.model_validate_json(choice["message"]["content"])
    except (KeyError, IndexError, TypeError, ValueError):
        return {"status": "abstained", "claims": [], "latency_ms": (perf_counter()-started)*1000,
                "trace": trace}
    accepted = []
    for claim in parsed.claims:
        row = records.get(claim.evidence_id)
        if row and research.page_span(claim.quote, row["text"]) is not None:
            accepted.append({"text": claim.text, "evidence_id": claim.evidence_id,
                             "source": row["source"], "locator": row["locator"], "quote": claim.quote})
        elif trace is not None:
            checks.append({"id": claim.evidence_id, "accepted": False, "reason": "id_or_quote"})
    complete = len(accepted) == len(parsed.claims) and not parsed.abstain and not missing
    status = "answered" if accepted and complete else "abstained"
    return {"status": status, "claims": accepted, "latency_ms": (perf_counter()-started)*1000,
            "provider_ms": elapsed, "trace": trace}
