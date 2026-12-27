"""Answers questions about GitHub repos, through the GitHub command line tool (gh).

It reads people, pull requests and commits. The only thing it can do is approve a
pull request, after app.py has asked the user. It cannot comment, merge, close or
change anything else. It uses the account gh is signed in to, and only the
repos named in "github_repos" in config.json.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from collections import Counter
from typing import Any, Callable, Mapping

from my_buddy import settings
from my_buddy.outgoing import Outgoing, SendError, best_match, fit

_ME = {"me", "my", "mine", "myself", "i"}
_PEOPLE_FROM = 300  # How many recent pull requests are used to learn who is who.
_KEEP_SECONDS = 600
# For each pull request: its version, its code in parts, and which parts were read.
_code: dict[tuple[str, int], tuple[str, list[str], set[int]]] = {}
_people: dict[str, tuple[float, list[tuple[str, str, int]]]] = {}


class GitHubError(Exception):
    pass


def _run(*arguments: str, data: str | None = None) -> str:
    program = shutil.which("gh")
    if not program:
        raise GitHubError("The GitHub command line tool (gh) is not installed.")
    try:
        result = subprocess.run(
            [program, *arguments], capture_output=True, timeout=45,
            input=(data or "").encode("utf-8"),
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        raise GitHubError("GitHub took too long to answer.") from None
    if result.returncode:
        lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise GitHubError(f"GitHub said: {lines[0][:200] if lines else 'unknown error'}")
    return result.stdout.decode("utf-8", "replace")


def _gh(*arguments: str) -> Any:
    return json.loads(_run(*arguments) or "null")


def _repo(name: str) -> str:
    repos = [r for r in settings.load().github_repos
             if re.fullmatch(r"[\w.-]+/[\w.-]+", r)]
    if not repos:
        raise GitHubError('No repos are set up. Add them to "github_repos" in the settings.')
    wanted = re.sub(r"[\W_]+", "", name.lower())
    for repo in repos:
        short = re.sub(r"[\W_]+", "", repo.split("/")[1].lower())
        if wanted in (short, re.sub(r"[\W_]+", "", repo.lower())):
            return repo
    raise GitHubError(f'"{name}" is not one of the set-up repos: {", ".join(repos)}.')


def _team(repo: str) -> list[tuple[str, str, int]]:
    """(entry, login, number of recent pull requests), most active first."""
    kept = _people.get(repo)
    if kept and time.monotonic() - kept[0] < _KEEP_SECONDS:
        return kept[1]
    pulls = _gh("pr", "list", "-R", repo, "--state", "all",
                "--limit", str(_PEOPLE_FROM), "--json", "author")
    authors = [p["author"] for p in pulls if p.get("author") and not p["author"].get("is_bot")]
    counts = Counter(a["login"] for a in authors)
    names = {a["login"]: a.get("name") or a["login"] for a in authors}
    team = [(f"{names[login]} ({login})", login, n) for login, n in counts.most_common()]
    _people[repo] = (time.monotonic(), team)
    return team


def _login(repo: str, person: str) -> tuple[str, str]:
    """The login that fits a spoken name best, with the entry shown to the user."""
    if person.lower() in _ME:
        login = _gh("api", "user")["login"]
        return login, f"the user ({login})"
    team = _team(repo)
    for entry, login, _ in team:
        if person.lower() == login.lower():
            return login, entry
    label = best_match([entry for entry, _, _ in team], person)
    if not label:
        known = "; ".join(entry for entry, _, _ in team[:30])
        raise GitHubError(f'Nobody in {repo} fits "{person}". Recent authors: {known}')
    return next(login for entry, login, _ in team if entry == label), label


def _pull_line(pull: Mapping[str, Any]) -> str:
    author = pull.get("author") or {}
    state = "DRAFT" if pull.get("isDraft") and pull["state"] == "OPEN" else pull["state"]
    return (f"#{pull['number']} {pull['title']} | {state} | "
            f"{author.get('name') or author.get('login') or 'unknown'} | "
            f"opened {pull['createdAt']} | updated {pull['updatedAt']} | {pull['url']}")


def _pulls(repo: str, person: str, state: str, limit: int) -> str:
    # gh lists the newest pull requests first.
    arguments = ["pr", "list", "-R", repo, "--state", state, "--limit", str(limit), "--json",
                 "number,title,state,isDraft,author,createdAt,updatedAt,url"]
    heading = f"{state} pull requests in {repo}, newest first"
    if person:
        login, entry = _login(repo, person)
        arguments += ["--author", login]
        heading += f", by {entry}"
    pulls = _gh(*arguments)
    more = f"\n(Stopped at {limit}. There may be more.)" if len(pulls) == limit else ""
    return f"{heading}:\n" + ("\n".join(map(_pull_line, pulls)) or "None.") + more


def _commits(repo: str, person: str, limit: int) -> str:
    path, heading = f"repos/{repo}/commits?per_page={limit}", f"Latest commits in {repo}"
    if person:
        login, entry = _login(repo, person)
        path += f"&author={login}"
        heading += f" by {entry}"
    lines = [
        f"{c['sha'][:8]} {c['commit']['message'].splitlines()[0] if c['commit']['message'] else ''}"
        f" | {c['commit']['author']['name']} | {c['commit']['author']['date']}"
        for c in _gh("api", path)
    ]
    return (f"{heading}, main branch only (work in open pull requests is not included):\n"
            + ("\n".join(lines) or "None."))


def _pull(repo: str, number: int) -> str:
    pull = _gh("pr", "view", str(number), "-R", repo, "--json",
               "number,title,state,isDraft,author,createdAt,updatedAt,url,body,files,"
               "reviewDecision,mergeable,statusCheckRollup")
    files = [f"{f['path']} (+{f['additions']} -{f['deletions']})" for f in pull["files"]]
    return (f"{_pull_line(pull)}\nReview: {pull['reviewDecision'] or 'none yet'} | "
            f"Mergeable: {pull['mergeable']} | {_checks(pull)}\n\n{(pull['body'] or '')[:6000]}\n\nFiles:\n"
            + "\n".join(files[:80]))


def _checks(pull: Mapping[str, Any]) -> str:
    results = [(c.get("conclusion") or c.get("state") or c.get("status") or "").upper()
               for c in pull.get("statusCheckRollup") or []]
    if not results:
        return "Checks: none"
    failed = sum(r in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED",
                       "STARTUP_FAILURE") for r in results)
    passed = sum(r in ("SUCCESS", "NEUTRAL", "SKIPPED") for r in results)
    return f"Checks: {passed} passed, {failed} failed, {len(results) - passed - failed} not finished"


def _head(repo: str, number: int) -> str:
    return _gh("pr", "view", str(number), "-R", repo, "--json", "headRefOid")["headRefOid"]


def _split(text: str) -> list[str]:
    parts = []
    while text:
        part = fit(text)
        line_end = part.rfind("\n") + 1
        if len(part) < len(text) and line_end:
            part = part[:line_end]  # Do not cut a line in two.
        parts.append(part)
        text = text[len(part):]
    return parts or ["No code changes."]


def _diff(repo: str, number: int, part: int) -> str:
    head, kept = _head(repo, number), _code.get((repo, number))
    if not kept or kept[0] != head:
        kept = (head, _split(_run("pr", "diff", str(number), "-R", repo)), set())
        _code[(repo, number)] = kept
    _, parts, done = kept
    if not 1 <= part <= len(parts):
        raise GitHubError(f"There are only {len(parts)} parts.")
    done.add(part)
    more = " Ask for all other parts at once, in parallel." if part == 1 and len(parts) > 1 else ""
    return f"[Part {part} of {len(parts)}.{more}]\n{parts[part - 1]}"


def _was_read(repo: str, number: int, head: str) -> bool:
    kept = _code.get((repo, number))
    return bool(kept) and kept[0] == head and len(kept[2]) == len(kept[1])


def _approve(repo: str, number: int, head: str) -> None:
    """Approve what the user has confirmed. Raises SendError unless GitHub confirms it."""
    try:
        now = _gh("pr", "view", str(number), "-R", repo, "--json", "headRefOid,state")
    except GitHubError as error:
        raise SendError(str(error)) from error
    if now["state"] != "OPEN":
        raise SendError(f"#{number} is not open any more, so I did not approve it.")
    if now["headRefOid"] != head:
        raise SendError(f"New code was pushed to #{number} after you looked, so I did not approve "
                        "it. Ask me to review it again.")
    approval = json.dumps({"commit_id": head, "event": "APPROVE"})  # Never with a comment.
    try:
        answer = json.loads(_run("api", "--method", "POST", f"repos/{repo}/pulls/{number}/reviews",
                                 "--input", "-", data=approval))
    except (GitHubError, ValueError) as error:
        raise SendError(f"{error} Please check #{number} on GitHub.") from error
    if answer.get("state") != "APPROVED":
        raise SendError(f"GitHub did not confirm the approval. Please check #{number}.")


def prepare_approval(args: Mapping[str, Any], my_name: str, prepare: Callable) -> str:
    """Prepare an approval for the user to confirm. Nothing is approved here."""
    repo, number = _repo(str(args["repo"])), int(args["number"])
    pull = _gh("pr", "view", str(number), "-R", repo, "--json",
               "title,state,isDraft,author,headRefOid,additions,deletions,changedFiles,"
               "statusCheckRollup")
    if pull["state"] != "OPEN":
        raise GitHubError(f"#{number} is not open.")
    author = pull.get("author") or {}
    if author.get("login") == _gh("api", "user")["login"]:
        raise GitHubError("GitHub does not let people approve their own pull request.")
    head = pull["headRefOid"]
    lines = [
        pull["title"],
        f"By {author.get('name') or author.get('login')}, {pull['changedFiles']} files, "
        f"+{pull['additions']} -{pull['deletions']}",
        _checks(pull),
    ]
    if pull.get("isDraft"):
        lines.append("This is still a draft.")
    if not _was_read(repo, number, head):
        lines.append("Buddy has NOT read all of this code.")
    if args.get("concerns"):
        lines.append(f"\nBefore you decide: {args['concerns']}")
    place = f"{repo.split('/')[1]} #{number}"
    prepare(Outgoing(
        "GitHub", place, "\n".join(lines), lambda: _approve(repo, number, head),
        if_not_sent="Not approved", question=f"Approve {place} as you?", verb="Approve",
        doing=f"Approving {place}...", done=f"Approved {place}",
    ))
    return ("Prepared, NOT approved yet. The user is now asked to confirm. "
            "Reply only: Please confirm.")


def github(args: Mapping[str, Any]) -> str:
    repo, what = _repo(str(args["repo"])), args["what"]
    person = str(args.get("person") or "").strip()
    limit = max(1, min(int(args.get("limit") or 15), 50))
    if what == "people":
        lines = [f"{entry}: {count}" for entry, _, count in _team(repo)]
        return (f"Authors of the last {_PEOPLE_FROM} pull requests in {repo}, with how many each. "
                "This shows who works on the repo, not an official team list:\n" + "\n".join(lines))
    if what == "pull_requests":
        state = args.get("state") or "open"
        if state not in ("open", "closed", "merged", "all"):
            raise GitHubError("Unknown state.")
        return _pulls(repo, person, state, limit)
    if what == "commits":
        return _commits(repo, person, limit)
    if what == "pull_request":
        if not args.get("number"):
            raise GitHubError("Give the number of the pull request.")
        return _pull(repo, int(args["number"]))
    if what == "diff":
        if not args.get("number"):
            raise GitHubError("Give the number of the pull request.")
        return _diff(repo, int(args["number"]), int(args.get("part") or 1))
    raise GitHubError("Unknown request.")
