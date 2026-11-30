"""Offline workflow candidate. Import explicitly from experiments/; no production entry point."""

from dataclasses import dataclass
import re
from time import perf_counter
from typing import Callable
from urllib.parse import urlsplit

from langchain_core.runnables import RunnableLambda, RunnableParallel
from pydantic import TypeAdapter, ValidationError

from me4_voice import agent, research
from me4_voice.agent_loop import figures
from me4_voice.__main__ import retrieve_evidence
from me4_voice.index import source_current


def verified_passages(db_path, question, bge_model=None):
    """Reuse Swift's evidence retrieval and source digest verification."""
    with agent.open_index(db_path) as db:
        rows, _, _ = retrieve_evidence(db, question, bge_model)
    return [row for row in rows if source_current(row)]


def exact_table_fact(db_path, question, requirement):
    """Use the validated table planner/executor and attribute its receipt to the original rows."""
    result = agent.data_answer(db_path, question)
    sources = result.get("sources", ())
    if result["status"] != "answered" or len(sources) != 1:
        return ()
    source = sources[0]
    receipt = f"{result['answer']} {source['quote']}"
    return (Claim("table-receipt", requirement, result["answer"], source["path"], source["locator"], receipt,
                  receipt),)


@dataclass(frozen=True)
class Reference:
    """A trusted, previously resolved public subject. A caller selects at most one."""

    subject: str


@dataclass(frozen=True)
class Requirement:
    kind: str
    subject: str
    aspect: str
    # Multiple independent results have separate requirements, including each side of a comparison.
    rank: int | None = None


@dataclass(frozen=True)
class Plan:
    needs: tuple[Requirement, ...] = ()
    public_clause: str = ""
    authority: str = ""  # Issuer copied from the current turn. Domains come from the caller's registry.
    use_reference: bool = False
    local_build: bool = False


def structured_planner(model):
    """Use a caller-supplied LangChain model with native structured output.

    No provider is bound here. The same schema is usable with frozen Runnable replies.
    """
    adapter = TypeAdapter(Plan)
    schema = {"title": "swift_turn_plan", "description": "Current-turn intent and source scope.",
              **adapter.json_schema()}
    structured = model.with_structured_output(schema)

    def plan(question, reference):
        messages = [
            ("system", "Plan only the current request. List its required source kind, subject and aspect per answer "
                       "part, or a local_build when the current turn asks for one. A source kind is documents, web, "
                       "data or github. Copy public_clause verbatim from the current request and exclude local "
                       "details. For a named publisher's site copy its issuer into authority. Never infer permission "
                       "to write, publish or edit. Use the public reference only to resolve a genuine follow-up."),
            ("human", f"Current request: {question}\nPublic reference: {reference.subject if reference else ''}"),
        ]
        try:
            return adapter.validate_python(structured.invoke(messages))
        except ValidationError:
            return Plan()  # no tools authorized from a malformed plan

    return plan


@dataclass(frozen=True)
class Claim:
    """Evidence adapter output. Its semantic labels must be audited separately from exact provenance."""

    id: str
    requirement: Requirement
    text: str
    source: str
    locator: str
    quote: str
    original: str

    def supports(self, need, domains):
        return (self.requirement == need and bool(self.text and self.source and self.locator and self.quote)
                and research.page_span(self.quote, self.original) is not None
                and figures(self.text) <= figures(self.quote)
                and (need.kind != "web" or research.domain_match(
                    self.source, domains or (_host(self.source),), secure=True) and bool(_host(self.source))))


def _host(url):
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def speak(claims):
    sentences, ranked = [], {}
    for claim in claims:
        value = claim.text.rstrip(".")
        if claim.requirement.rank is None:
            sentences.append(value)
        else:
            ranked.setdefault((claim.requirement.subject, claim.requirement.aspect), []).append(
                (claim.requirement.rank, value))
    for (subject, _), entries in ranked.items():
        names = [name for _, name in sorted(entries)]
        listing = names[0] if len(names) == 1 else ", ".join(names[:-1]) + (
            ", and " if len(names) > 2 else " and ") + names[-1]
        sentences.append(f"{subject}: {listing}")
    return " ".join(sentence + "." for sentence in sentences)


@dataclass(frozen=True)
class Reply:
    status: str
    speech: str
    citations: tuple[Claim, ...] = ()
    stages: tuple[str, ...] = ()
    elapsed_ms: float = 0


def run(question: str, plan: Plan | Callable, readers: dict[str, Callable], *,
        reference: Reference | None = None, domains_by_issuer=None, choose: Callable | None = None,
        submit=None, allow_local_build=False, stopped=lambda: False, normalize=None):
    """One plan at most, one optional selection over checked facts, and one read per source kind.

    Reader signatures are (query, requirements, permitted_domains) -> Claims. Only the dedicated
    local queue adapter can cause an effect. This experiment never offers a remote write tool.
    """
    start, stages = perf_counter(), []

    def reply(status, speech, claims=()):
        return Reply(status, speech, tuple(claims), tuple(stages), (perf_counter() - start) * 1000)

    def abstain():
        return reply("abstained", "I couldn't verify all parts of that request from the required sources.")

    if stopped():
        return reply("interrupted", "")
    if (answer := agent.local_answer(question)) is not None:
        return reply("answered", answer)
    reference = reference if agent.continues(question) else None
    if callable(plan):
        stages.append("plan_model")
        plan = plan(question, reference)
    if stopped():
        return reply("interrupted", "")
    if plan.local_build:
        if (not allow_local_build or plan.needs or plan.public_clause or plan.authority or plan.use_reference
                or submit is None):
            return abstain()
        stages.append("local_queue")
        # Current user words are the goal. There is no destination or publish flag in the plan.
        result = agent.start_task({"goal": question, "instruction": question, "edit": False, "publish": False}, submit)
        return reply(result["status"], result["answer"])

    kinds = sorted({need.kind for need in plan.needs})
    if (not kinds or len(set(plan.needs)) != len(plan.needs)
            or any(kind not in readers or kind not in {"documents", "web", "data", "github"} for kind in kinds)):
        return abstain()
    domains = ()
    public_query = plan.public_clause.strip()
    if "web" in kinds:
        clauses = agent.web_clauses(question)
        if public_query not in clauses.values() or not public_query or len(kinds) > 1 and public_query == question:
            return abstain()
        if len(kinds) > 1:
            subjects = {need.subject.casefold() for need in plan.needs if need.kind == "web"}
            private = {need.subject.casefold() for need in plan.needs if need.kind != "web"} - subjects
            contains = lambda subject: re.search(rf"(?<!\w){re.escape(subject)}(?!\w)", public_query, re.I)
            if not all(map(contains, subjects)) or any(map(contains, private)):
                return abstain()
        explicit = tuple(host.casefold() for host in research.EXPLICIT_HOST.findall(question))
        if explicit:
            domains = explicit
        elif plan.authority:
            registry = domains_by_issuer or {}
            selected = tuple((key.casefold(), tuple(value)) for key, value in registry.items())
            authority_domains = next((values for key, values in selected if key == plan.authority.casefold()), ())
            mentioned_domains = {domain for key, values in selected
                                 if re.search(rf"(?<!\w){re.escape(key)}(?!\w)", question, re.I)
                                 for domain in values}
            # The model may expand an acronym, but the user's actual source constraint must resolve
            # through a configured alias to the same approved domain.
            if not authority_domains or not set(authority_domains) & mentioned_domains:
                return abstain()
            domains = authority_domains
            if not domains:
                return abstain()
        elif research.requires_authority(question) or re.search(r"\bwebsite\b", question, re.I):
            return abstain()
        if plan.use_reference:
            if not reference or not agent.continues(public_query):
                return abstain()
            public_query = f"{reference.subject}: {public_query}"
    elif plan.authority or public_query or plan.use_reference:
        return abstain()

    def read(kind):
        def invoke(_):
            if stopped():
                return ()
            requirements = tuple(need for need in plan.needs if need.kind == kind)
            return readers[kind](public_query if kind == "web" else question,
                                 requirements, domains if kind == "web" else ())
        return RunnableLambda(invoke)

    stages.extend("read_" + kind for kind in kinds)
    operations = {kind: read(kind) for kind in kinds}
    if len(operations) == 1:
        kind = kinds[0]
        results = {kind: operations[kind].invoke(None)}
    else:
        results = RunnableParallel(operations).invoke(None, config={"max_concurrency": len(operations)})
    if stopped():
        return reply("interrupted", "")
    if normalize is not None:
        if any(not rows for rows in results.values()):
            return abstain()
        stages.append("ground_model")
        results = normalize(question, plan.needs, results)
    if stopped():
        return reply("interrupted", "")
    eligible = {}
    for need in plan.needs:
        eligible[need] = [claim for claim in results[need.kind] if claim.supports(need, domains)]
    if any(not claims for claims in eligible.values()):
        return abstain()
    by_id = {claim.id: claim for claims in eligible.values() for claim in claims}
    if len(by_id) != sum(map(len, eligible.values())):
        return abstain()
    if any(len(claims) > 1 for claims in eligible.values()):
        if choose is None:
            return abstain()
        stages.append("synthesis_model")
        ids = tuple(choose(question, plan.needs, tuple(by_id.values())))
        if len(ids) != len(plan.needs) or any(id not in by_id for id in ids):
            return abstain()
        chosen = {by_id[id].requirement: by_id[id] for id in ids}
        if chosen.keys() != eligible.keys():
            return abstain()
    else:
        chosen = {need: claims[0] for need, claims in eligible.items()}
    if stopped():
        return reply("interrupted", "")
    claims = tuple(chosen[need] for need in plan.needs)
    return reply("answered", speak(claims), claims)
