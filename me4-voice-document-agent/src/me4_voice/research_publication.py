"""A public web research and Markdown publication workflow on the GitHub task engine."""

from datetime import date
from html import escape
import re
from urllib.parse import quote

from . import jobs, research
from .github import GitHubError

WRITE = re.compile(r"\b(?:publish|push|commit|upload|put|save|post)\b", re.I)
DESTINATION = re.compile(
    r"\b(?P<modifiers>(?:(?:new|public|private|github)\s+)*)"
    r"(?:repo|repository)\s+(?:(?P<named>called|named)\s+)?"
    r"(?P<name>.+?)(?=\s+(?:on|in|to|into)\s+(?:(?:the )?branch|the default branch)\b"
    r"|\s+(?:on|in|to|into)\s+(?:(?:a|the)\s+)?(?:new\s+)?branch\b"
    r"|\s+(?:in|into|under|inside)\s+(?:(?:a|an|the)\s+)?(?:[\w-]+\s+){0,4}?(?:folder|directory)\b"
    r"|\s+as\s+|\s+(?:at|to)\s+(?:the )?path\s+|\s+(?:at|under|to)\s+[^\s]+\.[a-z0-9]+(?:\s|[.!?]|$)"
    r"|\s+and\s+(?:verify|confirm|check|report|tell|ask|wait)\b"
    r"|[,;!?]|\.(?:\s|$)|$)", re.I)
APPROVAL_REQUEST = re.compile(r"\b(?:ask (?:me )?(?:for|before)|wait for|subject to) (?:my )?"
                              r"(?:approval|confirmation|permission|publishing|you publish)\b", re.I)

RESEARCH = re.compile(r"^(?:(?:hey swift|hey|okay|ok|please|first|now|could you|can you|would you|will you|"
                      r"i (?:want|need) you to|i(?:'d|’d| would) like you to)\b[\s,]*)*"
                      r"(?:research|look up|look into|investigate|find)\s+"
                      r"(.+?)\s*(?:[.;]\s+|,?\s+(?:and|then)\s+(?:then\s+)?)"
                      r"(?=(?:publish|push|commit|upload|put|save|post)\b)", re.I | re.S)
DELEGATED = re.compile(r"[,;]?\s*(?:and\s+)?(?:(?:you\s+)?(?:can\s+)?(?:pick|choose|select|decide(?: on)?)\b[^.;!?]{0,60}\bnames?\b"
                       r"(?:\s+(?:yourself|for me))?|(?:name|call) it (?:whatever|anything)\b|(?:with\s+)?(?:any|whatever) "
                       r"(?:sensible |suitable )?names?\b)(?:\s+(?:you (?:like|want|think(?: is best)?)|yourself))?", re.I)
FOLDER = re.compile(r"\b(?:in|into|under|inside)\s+(?:(?:a|an|the)\s+)?(?:new\s+)?(?:(?:folder|directory)\s+"
                    r"(?:(?:called|named)\s+)?(?P<after>[\w ./-]+?)(?=\s+(?:as|on|and|then)\b|[,;!?]|\.(?:\s|$)|$)"
                    r"|(?P<before>(?:[\w-]+\s+){0,3}?[\w-]+)\s+(?:folder|directory)\b)", re.I)
SEPARATORS = {"dash": "-", "hyphen": "-", "underscore": "_", "dot": ".", "slash": "/"}


def spoken(value):
    return re.sub(r" (dash|hyphen|underscore|dot|slash) ", lambda m: SEPARATORS[m[1].lower()], value, flags=re.I)


def slug(value):
    return "-".join(spoken(value.strip(" \"'`“”‘’")).casefold().split())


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
    if DELEGATED.search(target):
        # The user left the names to Swift: derive a stable repository name from the topic.
        target = DELEGATED.sub("", target)
        bare = re.search(r"\bnew\s+(?:(?:public|private|github)\s+)*(?:repo|repository)\b(?!\s+(?:called|named)\b)", target, re.I)
        if bare:
            words = [w for w in re.findall(r"[a-z0-9]+", topic[1].casefold())
                     if w not in {"the", "a", "an", "of", "on", "in", "and", "about", "this", "recent", "latest", "week", "s"}]
            chosen = "-".join(["swift", *words[:4], "brief"])[:90]
            target = target[:bare.end()] + f" named {chosen}" + target[bare.end():]
    match = DESTINATION.search(target)
    if not match or len(re.findall(r"\b(?:repo|repository)\b", target, re.I)) != 1:
        raise ValueError("Which exact GitHub repository should receive the report?")
    modifiers = set(match["modifiers"].casefold().split())
    name = match["name"].strip(" \"'`“”‘’").removeprefix("https://github.com/").removesuffix(".git")
    name = spoken(name)
    if match["named"] and re.fullmatch(r"[A-Za-z0-9_.-]+(?: [A-Za-z0-9_.-]+)+", name):
        if re.search(r"\b(?:and|branch|repository|folder|please|then|for)\b", name, re.I):
            raise ValueError("What exact repository name should I use? Say the name alone after ‘repository named’.")
        name = slug(name)
    if not (gh.OWN_NAME.fullmatch(name) or gh.FULL_NAME.fullmatch(name)) or name.lower() in gh.NOT_A_NAME:
        raise ValueError("What exact GitHub repository name should receive the report?")
    visibility = modifiers & {"public", "private"}
    if len(visibility) > 1:
        raise ValueError("Should the repository be public or private?")
    create = "new" in modifiers
    suffix = target[match.end("name"):]
    continuation = suffix.lstrip(" ,.;!?")
    if continuation and not re.match(
            r"(?:on|in|to|into|inside|as|at|under|and|then|ask|wait|verify|confirm|check|report|tell)\b",
            continuation, re.I):
        raise ValueError("Where does the repository name end? Give one exact name before the branch or path.")
    before = target[:match.start()].rstrip()
    # Destination qualifiers may precede the repository clause ("publish as notes.md to a new repo…").
    qualifiers = re.sub(r"\s+(?:to|in|into)\s*(?:a|an|the)?$", "", before, flags=re.I) + "; " + suffix
    branch_specs = re.findall(r"\b(?:on|in|to|into) (?:(?:a|the) )?(?:new )?branch\s+(.+?)"
                              r"(?=\s+(?:as|at|and|then|under|to)\b|[,;!?]|\.(?:\s|$)|$)", qualifiers, re.I)
    branches = {slug(re.sub(r"^(?:called|named)\s+", "", spec, flags=re.I))
                for spec in branch_specs}
    branches.update(m[1] for m in gh.BRANCH_BEFORE.finditer(qualifiers))
    paths = MD_FILE.findall(qualifiers)
    path_specs = re.findall(r"\b(?:as|(?:at|to) (?:the )?path)\s+(.+?)"
                            r"(?=\s+(?:on|in) (?:the )?branch\b|\s+and\b|[,;!?]|\.(?:\s|$)|$)", qualifiers, re.I)
    for spec in path_specs:
        spec = spec.strip(" \"'`")
        spec = re.split(r"\s+(?:in|into|under|inside|to)\s+", spec)[0]
        if MD_FILE.fullmatch(spec) or re.fullmatch(r"(?:an? )?(?:Markdown|MD)(?: (?:file|report|summary|document))?", spec, re.I):
            continue
        spec = re.sub(r"^(?:an?|the) |\s+(?:markdown|md)(?: (?:file|document))?$", "", spec, flags=re.I)
        if not re.fullmatch(r"[\w-]+(?: [\w-]+){0,7}", spec):
            raise ValueError("Give one Markdown (.md) file path for the report.")
        paths.append(slug(spec) + ".md")
    if len(branches) > 1 or len(paths) > 1:
        raise ValueError("Which branch and Markdown path should receive the report?")
    branch = next(iter(branches), "")
    if branch and (not gh.BRANCH_RE.fullmatch(branch) or branch.endswith(".")
                   or any(not part or part.startswith(".") or part.endswith(".lock")
                          for part in branch.split("/"))):
        raise ValueError("Give the exact branch to publish to.")
    if re.search(r"\bbranch\b", qualifiers, re.I) and not branch and not re.search(r"\bdefault branch\b", qualifiers, re.I):
        raise ValueError("Give the exact branch to publish to.")
    path = paths[0] if paths else "report.md"
    folders = {slug(m["after"] or m["before"]) for m in FOLDER.finditer(qualifiers)}
    if len(folders) > 1:
        raise ValueError("Which folder should receive the report?")
    delegated_path = not paths and not folders
    if folders and "/" not in path:
        path = f"{folders.pop().strip('/')}/{path}"
    gh.checked_files([{"path": path, "content": ""}], target)
    return {"question": topic[1].strip(), "repository": name, "branch": branch, "path": path,
            "new": create, "delegated_path": delegated_path, "confirm": bool(APPROVAL_REQUEST.search(target)), "private": ("private" in visibility if visibility else True if create else None)}



def report_path(target, today):
    if target["new"] or not target["delegated_path"] or not research.news_digest(target["question"]):
        return target["path"]
    period = research.period(target["question"], today)
    topic = research.digest_subject(target["question"])
    topic = re.sub(r"\b(?:developments|updates|news|headlines) (?:in|on|about)\b", "", topic, flags=re.I)
    words = re.findall(r"[a-z0-9]+", topic.lower())[:6]
    filename = "-".join(words or ["weekly-research"])
    return f"reports/{filename}-{period['start']}.md"

def corrected_destination(instruction, name):
    """Replace only the repository name. A correction cannot change branch, visibility or artifact."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_. /-]{0,99}", name, re.I):
        raise ValueError("Give one GitHub repository name, without other instructions.")
    topic = RESEARCH.match(instruction)
    target = instruction[topic.end():]
    match = DESTINATION.search(target)
    if not match:
        raise ValueError("Restate the research task with one named GitHub repository.")
    start, end = (topic.end() + i for i in match.span("name"))
    updated = instruction[:start] + name + instruction[end:]
    scope(updated)
    return updated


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
    return request | {"account": me, "repository": f"{owner}/{name}", "branch": branch,
                      "repository_id": repo["id"] if repo else None,
                      "private": repo["private"] if repo else request["private"]}


def markdown(result, need, today, *, digest=False):
    sources = result.get("sources") or []
    if result["status"] != "answered" or len(sources) < (2 if digest else 1):
        raise ValueError("The research did not verify enough public sources to publish the requested report.")
    dates = (f"Coverage: {need['start']} through {need['end']}." if need.get("start")
             else f"Research date: {today.isoformat()}.")
    lines = ["# Public research report", "", dates, ""]
    for source in sources:
        if not source["url"].startswith(("http://", "https://")):
            raise ValueError("A report source has no verified public URL.")
        stamp = (f"Published {source['published_date']}" if source.get("published_date") else
                 f"Article dated {source['date']}" if source.get("date_basis") == "url" else
                 f"Evidence date {source['date']}" if source.get("date") else "Publication date unavailable")
        url = quote(source["url"], safe=":/?&=%#@+,;~")
        excerpt = re.sub(r"([\\`*_\[\]~])", r"\\\1", escape(source["quote"], quote=False))
        lines += [f"- {stamp} · [Source](<{url}>)", f"  > {excerpt}", ""]
    return "\n".join(lines)


def run(steps, request, github, poll_s):
    from . import github_task as gh

    try:
        scope_at_submit = scope(request["instruction"])
    except ValueError as error:
        raise jobs.TaskError("destination_unclear", str(error), retryable=False) from error
    saved = request.get("publication_scope", scope_at_submit)
    if saved != {key: value for key, value in scope_at_submit.items()
                 if key != "delegated_path" or key in saved}:
        raise jobs.TaskError("destination_changed", "The publication scope changed. Submit the intended destination again.",
                             retryable=False)

    def destination():
        try:
            return prepare(github, scope_at_submit)
        except ValueError as error:
            raise jobs.TaskError("destination_unavailable", str(error), retryable=False) from error

    target = steps.run("destination", destination)
    today = date.fromisoformat(request["research_date"])
    question = target["question"]
    domains = research.explicit_domains(question)
    query, plan = research.initial_search(question, today, domains)
    need = research.period(question, today)
    digest = research.news_digest(question)
    plans = [plan, research.digest_followups(query, need, domains)[0]] if digest else [plan]
    pool, search_usage, selection_usage = {}, [], []
    for index, search_plan in enumerate(plans):
        suffix = f"_{index + 1}" if index else ""
        search_query = search_plan.get("query", query)
        options = {k: v for k, v in search_plan.items() if k != "query"}
        gathered = steps.run(f"public_search{suffix}", lambda: research.gather(search_query, domains, **options),
                             done_event="search_stored", detail=lambda v: {"sources": len(v["evidence"])})
        search_usage.append(gathered["usage"])
        evidence = [row for row in gathered["evidence"]
                    if not domains or research.domain_match(row["url"], domains, secure=True)]
        new = {row["url"]: row for row in evidence if row["url"] not in pool}
        if index and not new:
            continue
        pool.update(new)
        evidence = [row | {"id": f"W{i}"} for i, row in enumerate(pool.values(), 1)]
        def select():
            dated = research.preprint_dates(evidence, today) if digest else evidence
            return list(research.select(question, dated, today))

        result, _, usage = steps.run(f"public_select{suffix}", select)
        if usage is not None:
            selection_usage.append(usage)
        if result["status"] == "answered" and not result.get("partial"):
            break
        if result.get("reason") in research.MODEL_FAILURES:
            break
    try:
        if research.needs_newer(result | {"as_of": result.get("as_of")}, need, today):
            raise ValueError("The research did not establish a recent dated update.")
        content = markdown(result, need, today, digest=digest)
    except ValueError as error:
        raise jobs.TaskError("research_unverified", str(error), retryable=False) from error
    target = target | {"path": report_path(target, today) if "delegated_path" in saved else target["path"]}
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
    if branch:
        action_labels.append(f"Create branch {branch} from the default branch if it is missing")
    action_labels.append(f"Publish {target['path']} on {branch_label} in {full}")
    view = {"summary": f"Publish the cited research report to {full}",
            "actions": action_labels,
            "destination": {k: target[k] for k in ("account", "repository", "repository_id", "branch", "private")},
            "operations": [*actions, {"op": "write_files", "repository": full,
                                       "arguments": {"branch": branch, "files": files}}],
            "origin": request["origin"]}
    spoken = request["origin"] == "voice"
    public_existing = not target["new"] and not target["private"]
    explicit_public = scope_at_submit["private"] is False
    if target["confirm"] or spoken and (not request.get("scoped_publication")
                                        or public_existing and not explicit_public):
        reason = "confirmation requested" if target["confirm"] else "confirm the public destination"
        steps.approve(view | {"why_approval": [reason]})
    else:
        digest = jobs.plan_digest(view)
        receipt = steps.stored("authorization")
        if receipt and receipt["digest"] != digest:
            raise ValueError("The publication differs from the authorized plan.")
        if not receipt:
            steps.save("authorization", {"authorized_by": f"{request['origin']} instruction", "digest": digest},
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
        if ref != repo["default_branch"]:
            executor.create_branch(full, {"branch": ref, "from_branch": repo["default_branch"]})
        existing = github.file_sha(owner, name, target["path"], ref)
        if existing is not None and existing != gh.blob_sha(content):
            raise GitHubError("report_path_in_use", "The report path already contains a different file. "
                              "Choose a different path or branch.", permanent=True)
        return executor.write_files(full, {"branch": ref, "files": files, "message": "docs: publish cited research"})

    receipt = steps.run("publish_report", write, done_event="operation_done",
                        detail=lambda v: {"repository": full, "branch": v["branch"], "commit": v["commit"]})
    verb = "Published and verified" if receipt["changed"] else "Verified the existing report"
    return {"status": "answered", "answer": f"{verb} {target['path']} on {full}, branch {receipt['branch']}, commit {receipt['commit']}.",
            "receipts": [receipt | {"op": "write_files", "repository": full}],
            "links": [item["url"] for item in receipt["files"]],
            "artifacts": [{"name": item["path"], "url": item["url"]} for item in receipt["files"]],
            "sources": result["sources"], "usage": {"tavily": research.merged(*search_usage), "openrouter": research.merged(*selection_usage)}}
