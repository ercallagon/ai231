"""A public web research and Markdown publication workflow on the GitHub task engine."""

from datetime import date
from html import escape
import re
from urllib.parse import quote

from . import jobs, research
from .github import GitHubError

WRITE = re.compile(r"\b(?:publish|push|commit|upload)\b", re.I)
DESTINATION = re.compile(
    r"\b(?:(?:new|public|private|github)\s+)*(?:repo|repository)\s+"
    r"(?:(?:called|named)\s+)?[\"'`“‘]?(?:https://github\.com/)?"
    r"([\w.-]+(?:/[\w.-]+)?)", re.I)
RESEARCH = re.compile(r"^(?:(?:please|first|could you|can you)\s+)*(?:research|look up|investigate|find)\s+"
                      r"(.+?)\s*(?:[.;]\s+|,?\s+(?:and|then)\s+(?:then\s+)?)"
                      r"(?=(?:publish|push|commit|upload)\b)", re.I | re.S)
PRIVATE_SCOPE = re.compile(r"\b(?:uploaded|indexed|local|confidential|private|professor|my|our)\b", re.I)
MD_FILE = re.compile(r"(?<![\w./-])([\w.-]+(?:/[\w.-]+)*\.md)(?![\w/-]|\.[\w])", re.I)


def candidate(instruction):
    return bool(RESEARCH.match(instruction) and WRITE.search(instruction)
                and re.search(r"\b(?:github|repo|repository)\b", instruction, re.I))


def scope(instruction):
    from . import github_task as gh

    topic = RESEARCH.match(instruction)
    if not topic or PRIVATE_SCOPE.search(topic[1]):
        raise ValueError("Specify a standalone public research topic for publication.")
    target = instruction[topic.end():]
    if re.search(r"\b(?:not|never|don't|without|either|or|instead)\b", target, re.I):
        raise ValueError("Specify one repository, branch and Markdown path to publish to.")
    matches = list(DESTINATION.finditer(target))
    targets = {m[1].rstrip(".").removesuffix(".git") for m in matches}
    if len(targets) != 1 or not matches or len(matches) != 1 or not (
            gh.OWN_NAME.fullmatch(name := next(iter(targets))) or gh.FULL_NAME.fullmatch(name)):
        raise ValueError("Which exact GitHub repository should receive the report?")
    if name.lower() in gh.NOT_A_NAME:
        raise ValueError("Which exact GitHub repository should receive the report?")
    prefix = matches[0][0][:matches[0].start(1) - matches[0].start()]
    modifiers = set(prefix.lower().split())
    visibility = modifiers & {"public", "private"}
    if len(visibility) > 1:
        raise ValueError("Should the repository be public or private?")
    create = "new" in modifiers
    branches = {m[1].rstrip(".") for pattern in (gh.STATED_BRANCH, gh.BRANCH_BEFORE)
                for m in pattern.finditer(target) if m[1].lower() not in gh.NOT_A_NAME}
    file_spec = re.search(r"\b(?:as|file|path)\s+[\x22\x27\x60]?([\w./-]+\.[A-Za-z0-9]+)", target, re.I)
    if file_spec and not file_spec[1].lower().endswith(".md"):
        raise ValueError("Give a Markdown (.md) path for this research report.")
    paths = MD_FILE.findall(target[:matches[0].start(1)] + " " + target[matches[0].end(1):])
    if (len(branches) > 1 or len(paths) > 1 or
            re.search(r"\b(?:branch|repo|repository)\b[^,.;]*\band\b", target, re.I)):
        raise ValueError("Which branch and Markdown path should receive the report?")
    branch = next(iter(branches), "")
    if branch and not gh.BRANCH_RE.fullmatch(branch):
        raise ValueError("Give the exact branch to publish to.")
    if re.search(r"\bbranch\b", target, re.I) and not branch and not re.search(r"\bdefault branch\b", target, re.I):
        raise ValueError("Give the exact branch to publish to.")
    path = paths[0] if paths else "report.md"
    gh.checked_files([{"path": path, "content": ""}], target)
    return {"question": topic[1].strip(), "repository": name, "branch": branch, "path": path,
            "new": create, "private": ("private" in visibility if visibility else True if create else None)}


def prepare(github, request):
    from .github_task import full_name

    me = github.me()
    owner, name = full_name(request["repository"], me)
    repo = github.repository(owner, name)
    if request["new"]:
        if owner.casefold() != me.casefold() or repo is not None:
            raise ValueError("A new repository must be available on the connected account.")
    else:
        if repo is None:
            raise ValueError("The named repository is unavailable. Say explicitly if it should be created.")
        if owner.casefold() != me.casefold() and (repo.get("permissions") or {}).get("push") is not True:
            raise ValueError("GitHub does not report write access to the named repository.")
        if request["private"] is not None and repo["private"] != request["private"]:
            raise ValueError("The named repository's visibility differs from the requested visibility.")
    branch = request["branch"] or (repo["default_branch"] if repo else "")
    if repo and not github.branch(owner, name, branch):
        raise ValueError("The named branch does not exist.")
    return request | {"account": me, "repository": f"{owner}/{name}", "branch": branch,
                      "repository_id": repo["id"] if repo else None,
                      "private": repo["private"] if repo else request["private"]}


def markdown(result, need, today):
    if result["status"] != "answered" or not result.get("sources") or result.get("partial"):
        raise ValueError("The research did not verify enough public sources to publish the requested report.")
    dates = (f"Coverage: {need['start']} through {need['end']}." if need.get("start")
             else f"Research date: {today.isoformat()}.")
    lines = ["# Public research report", "", dates, ""]
    for source in result["sources"]:
        if not source["url"].startswith(("http://", "https://")):
            raise ValueError("A report source has no verified public URL.")
        stamp = (f"Published {source['published_date']}" if source.get("published_date") else
                 f"Evidence date {source['date']}" if source.get("date") else "Publication date unavailable")
        url = quote(source["url"], safe=":/?&=%#@+,;~")
        excerpt = re.sub(r"([\\`*_\[\]~])", r"\\\1", escape(source["quote"], quote=False))
        lines += [f"- {stamp} · [Source](<{url}>)", f"  > {excerpt}", ""]
    return "\n".join(lines)


def run(steps, request, github, poll_s):
    from . import github_task as gh

    scope_at_submit = scope(request["instruction"])
    target = steps.run("destination", lambda: prepare(github, scope_at_submit))
    today = date.fromisoformat(request["research_date"])
    question = target["question"]
    domains = research.explicit_domains(question)
    if research.requires_authority(question) and not domains:
        domains, _ = steps.run("authority", lambda: research.authority_domains(question))
        if not domains:
            raise ValueError("Name the public source domain to research.")
    query, plan = research.initial_search(question, today, domains)
    gathered = steps.run("public_search", lambda: research.gather(query, domains, **plan),
                         done_event="search_stored", detail=lambda v: {"sources": len(v["evidence"])})
    evidence = gathered["evidence"]
    if domains:
        evidence = [row for row in evidence if research.domain_match(row["url"], domains, secure=True)]
    result, _, usage = steps.run("public_select", lambda: list(research.select(question, evidence, today)))
    content = markdown(result, research.period(question, today), today)
    owner, name = target["repository"].split("/")
    full, branch = target["repository"], target["branch"]
    files = gh.checked_files([{"path": target["path"], "content": content}], "")
    description = "Public research report"
    if request.get("reconcile_creation"):
        description = f"Swift research publication ({steps.job_id})"
    actions = ([{"op": "create_repository", "repository": full,
                 "arguments": {"name": name, "private": target["private"], "description": description}}]
               if target["new"] else [])
    branch_label = branch or "the new repository default branch"
    visibility = "private" if target["private"] else "public"
    action_labels = [f"Create {visibility} repository {full}"] if actions else []
    if actions and branch:
        action_labels.append(f"Create branch {branch} if it is not the new repository's default")
    action_labels.append(f"Publish {target['path']} on {branch_label} in {full}")
    view = {"summary": f"Publish the cited research report to {full}",
            "actions": action_labels,
            "destination": {k: target[k] for k in ("account", "repository", "repository_id", "branch", "private")},
            "operations": [*actions, {"op": "write_files", "repository": full,
                                       "arguments": {"branch": branch, "files": files}}],
            "origin": request["origin"]}
    if request["origin"] == "voice":
        steps.approve(view | {"why_approval": ["spoken instruction"]})
    else:
        digest = jobs.plan_digest(view)
        receipt = steps.stored("authorization")
        if receipt and receipt["digest"] != digest:
            raise ValueError("The publication differs from the authorized plan.")
        if not receipt:
            steps.save("authorization", {"authorized_by": "typed instruction", "digest": digest},
                       "authorized_by_instruction", view["destination"])

    executor = gh.Executor(github, target["account"], poll_s)

    def create():
        if github.me() != target["account"]:
            raise ValueError("The connected account changed before repository creation.")
        repo = github.repository(owner, name)
        if repo is None:
            receipt = executor(actions[0])
            repo = executor.repo(full)[2]
        else:
            if not request.get("reconcile_creation"):
                raise ValueError("The repository already exists and its creation cannot be attributed to this task.")
            receipt = {"url": repo["html_url"], "created": False, "reconciled": True}
        if request.get("reconcile_creation") and (
                repo.get("description") != description or repo["private"] != target["private"]
                or repo["full_name"].casefold() != full.casefold()):
            raise ValueError("The repository exists with different provenance or visibility. Nothing was published.")
        return receipt | {"id": repo["id"]}

    identity = steps.run("create_target", create)["id"] if actions else target["repository_id"]

    def write():
        if github.me() != target["account"]:
            raise ValueError("The connected account has changed.")
        repo = executor.repo(full)[2]
        if repo["id"] != identity or repo["private"] != target["private"]:
            raise GitHubError("destination_changed", "The approved repository identity or visibility changed.",
                              permanent=True)
        ref = branch or repo["default_branch"]
        if target["new"] and ref != repo["default_branch"]:
            executor.create_branch(full, {"branch": ref, "from_branch": repo["default_branch"]})
        return executor.write_files(full, {"branch": ref, "files": files, "message": "Publish cited research"})

    receipt = steps.run("publish_report", write, done_event="operation_done",
                        detail=lambda v: {"repository": full, "branch": v["branch"], "commit": v["commit"]})
    verb = "Published and verified" if receipt["changed"] else "Verified the existing report"
    return {"status": "answered", "answer": f"{verb} {target['path']} on {full}, branch {receipt['branch']}.",
            "receipts": [receipt | {"op": "write_files", "repository": full}],
            "links": [item["url"] for item in receipt["files"]],
            "artifacts": [{"name": item["path"], "url": item["url"]} for item in receipt["files"]],
            "sources": result["sources"], "usage": {"tavily": gathered["usage"], "openrouter": usage}}
