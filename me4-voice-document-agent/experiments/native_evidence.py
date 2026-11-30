"""Experimental incumbent-harness evidence reads followed by one JSON-Schema synthesis call."""

from dataclasses import dataclass
import json
from time import perf_counter

from langchain.agents import create_agent
from pydantic import BaseModel, ConfigDict

from me4_voice import openrouter, research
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


def turn(question, read_local, read_public, tool_request, synthesis_request, *, domains=(), trace=None):
    started = perf_counter()
    records = {}
    checks = []

    def save(kind, query, rows):
        kept = []
        for row in rows:
            record = dict(row)
            if kind == "web" and domains and not research.domain_match(record.get("source", ""), domains,
                                                                         secure=True):
                checks.append({"id": record.get("id"), "accepted": False, "reason": "domain"})
                continue
            identity = str(record["id"])
            records[identity] = record
            kept.append({"id": identity, "source": record.get("source"), "locator": record.get("locator"),
                         "text": record["text"]})
        return json.dumps(kept, ensure_ascii=False)

    def documents(query: str) -> str:
        """Retrieve local original evidence records for this request."""
        return save("documents", query, read_local(query))

    def web(query: str) -> str:
        """Retrieve public evidence, enforcing the request's original source restriction."""
        return save("web", query, read_public(query, domains))

    def recorder(messages, tools):
        name = ",".join(tool["function"]["name"] for tool in tools) or "agent"
        if trace is not None:
            trace.setdefault("calls", []).append(name)
        return tool_request(messages, tools)

    native = create_agent(chat_model(recorder), [documents, web],
                          system_prompt="Use only current-turn intent. Call only the read tools needed. Keep each query "
                                        "limited to its source. Do not use prior conversation context.")
    native.invoke({"messages": [("user", question)]}, {"max_concurrency": 2})
    if not records:
        return {"status": "abstained", "claims": [], "latency_ms": (perf_counter()-started)*1000,
                "trace": trace}
    data, elapsed = synthesis_request(PROMPT, json.dumps({"question": question, "evidence": list(records.values())},
                                                         ensure_ascii=False), "native_grounded_answer",
                                     Answer.model_json_schema(), max_tokens=1200, effort="minimal")
    if trace is not None:
        trace.setdefault("calls", []).append("native_grounded_answer")
        trace["evidence_ids"] = list(records)
        trace["rejections"] = checks
    try:
        parsed = Answer.model_validate_json(data["choices"][0]["message"]["content"])
    except Exception:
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
    status = "answered" if accepted and not parsed.abstain else "abstained"
    return {"status": status, "claims": accepted, "latency_ms": (perf_counter()-started)*1000,
            "provider_ms": elapsed, "trace": trace}
