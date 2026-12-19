"""Finish step push-pr: push an approved item's branch to the area's own origin and open a pull request. Loaded by path;
stdlib only.

Runs only in site-run on the owner's machine, outside the wall, after the owner's site-approve: never inside a
session. git and gh run with the owner's own env (their credentials), minus GIT_* variables, never prompting.
- The branch goes to ONE place: the area repo's `origin`, a github.com repository (its push URL as configured,
  `git remote get-url --push origin`; a URL holding a user name or token is refused). Never another remote, never a
  force push (no + in the refspec). It is pushed from the trusted repo with the safe git options (no hooks).
- Before anything is pushed: gh is logged in and the repository resolves (its default branch is the PR's base);
  origin's default branch is fetched (objects only) so that exactly what the push sends (`tip --not` every origin ref
  the trusted repo has) is scanned, commit by commit (lib/scan.py); and the trusted main must hold nothing that origin
  lacks (an owner's unpushed commit or a local merge would go out with the branch): else held, nothing pushed.
- The PR: `gh pr create --repo <owner>/<name> --base <default> --head <branch>`. An open PR is reused only if it is
  from origin itself (not a fork) and its head is the pushed commit. The factory never merges it.
- Later runs read the PR with `gh pr view <url> --json state,headRefOid,isCrossRepository`: MERGED, CLOSED or OPEN,
  and its head must still be the pushed commit (else held stuck).
- The push is always red (site-approve), whatever the levels; a change to a forced-red path (lib/redpaths.py,
  `.github/**`, and the prepare set when the site file has `prepare:`) also needs the approval file's
  `red approved: <sha>` line (`site-approve --red`), checked here again.
`gh` is the first `gh` on PATH (tests put a stub there; there is no test switch in this file).
"""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

_rp = importlib.util.spec_from_file_location("redpaths", Path(__file__).resolve().parent / "redpaths.py")
redpaths = importlib.util.module_from_spec(_rp)
_rp.loader.exec_module(redpaths)

HOLDS = ("pr-open", "pr-closed")  # held while a PR waits on the owner (pr-open) or was closed unmerged (pr-closed)
STATES = ("OPEN", "MERGED", "CLOSED")
DEFAULT_BRANCH = "factory/{id}-{slug}"
PLACEHOLDER = re.compile(r"\{([a-z]*)\}")
TEMPLATE_CHARS = re.compile(r"[A-Za-z0-9._/{}-]+")
ISSUE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?Issue:[ \t]*#([0-9]{1,9})[ \t]*$", re.MULTILINE)
PREFIX = re.compile(r"[A-Za-z0-9._-]+/")  # a branch template starts with a literal folder: never gh-pages, develop, release
CREDENTIALS = re.compile(r"^https?://[^/@]*@", re.IGNORECASE)
BRANCH_NAME = re.compile(r"[A-Za-z0-9._/-]{1,200}")
CONVENTION = re.compile(r"^([a-z]+(?:\([A-Za-z0-9_./-]+\))?!?): ")  # a conventional-commit prefix: "docs: ", "fix(ui)!: "
GITHUB = re.compile(r"^(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
PR_URL = re.compile(r"https?://[^\s]+/pull/[0-9]+")
NEVER = ("main", "master", "HEAD")


class PushError(Exception):
    """A step could not be done; the message is one plain line (no credentials in it)."""


def redact(text):
    """Text with any user:password in a URL hidden (an origin URL may carry a token)."""
    return re.sub(r"(://)[^\s/@]+@", r"\1***@", str(text))


def check_template(t):
    """'' if `t` is a usable branch template, else why not: plain characters, only {id} {slug} {issue}, and {id} or
    {issue} in it (so two items never share a branch)."""
    if not TEMPLATE_CHARS.fullmatch(t or ""):
        return f"branch is {t!r}: only letters, digits, . _ - / and {{id}} {{slug}} {{issue}} are allowed"
    names, rest = PLACEHOLDER.findall(t), PLACEHOLDER.sub("", t)
    if any(n not in ("id", "slug", "issue") for n in names) or "{" in rest or "}" in rest:
        return f"branch is {t!r}: the only placeholders are {{id}}, {{slug}} and {{issue}}"
    if "id" not in names and "issue" not in names:
        return f"branch is {t!r}: it must hold {{id}} or {{issue}}"
    if not PREFIX.match(t):
        return f"branch is {t!r}: it must start with a plain folder such as factory/ or docs/ (so it can never name gh-pages, develop or release)"
    return ""


def issue(item_text):
    """The item's issue number from its `Issue: #N` line, or ''."""
    m = ISSUE.search(item_text)
    return str(int(m.group(1))) if m else ""


def slug(title):
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-")
    return s or "item"


def branch(template, item_id, title, num, taken=()):
    """The branch name for the item. A template with {issue} and an item with no issue: the default template. A name
    another item of the area already used (taken: a template with {issue} but no {id}) gets -<id> added."""
    if "{issue}" in template and not num:
        template = DEFAULT_BRANCH
    name = template.replace("{id}", item_id).replace("{slug}", slug(title)).replace("{issue}", num)
    name = re.sub(r"/+", "/", name).strip("/")
    name = f"{name}-{item_id}" if name in taken else name
    if name in NEVER or name.startswith(("-", ".")) or ".." in name or name.endswith((".lock", ".")):
        raise PushError(f"the branch name {name!r} is not allowed")
    return name


def pr_title(title, num, first_subject=""):
    """The item title in the repo's commit convention: the conventional prefix of the builder's first commit (if it has
    one and the title does not), then ' (#N)' when the item has an issue."""
    m = CONVENTION.match(first_subject or "")
    t = title if (not m or CONVENTION.match(title)) else f"{m.group(1)}: {title}"
    return f"{t} (#{num})" if num else t


def pr_body(item_id, sha, num):
    lines = [f"Closes #{num}", ""] if num else []
    return "\n".join([*lines, f"Built and checked by Agent Factory (item {item_id}, commit {sha[:10]})."])


def owner_env(extra=None):
    """The owner's env for git and gh: their credentials, no GIT_* from the caller, never a prompt or a pager."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1", GH_PAGER="cat", NO_COLOR="1", LC_ALL="C")
    env.update(extra or {})
    return env


def _run(cmd, cwd, timeout=120, input=None):
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, check=False, timeout=timeout, env=owner_env(),
                              input=input, stdin=None if input is not None else subprocess.DEVNULL)  # fmt: skip
    except subprocess.TimeoutExpired:
        raise PushError(f"{Path(cmd[0]).name} {cmd[1] if len(cmd) > 1 else ''} timed out") from None
    except OSError as e:
        raise PushError(f"cannot run {Path(cmd[0]).name}: {e}") from None


def _why(r):
    return redact((r.stderr or r.stdout).decode("utf-8", "replace").strip().replace("\n", " ")[:300])


def _out(r):
    return r.stdout.decode("utf-8", "replace").strip()


def remote(area, safe):
    """(push URL as git uses it, 'owner/name') of the area repo's origin. The configured push URL (pushurl, else url)
    must be a github.com repository with no user name or token in it; insteadOf/pushInsteadOf are applied as
    `git push origin` would. safe: lib/wall.py GIT_SAFE."""
    git = ["git", "-C", str(area), *safe]
    raw = _out(_run([*git, "config", "--get", "remote.origin.pushurl"], area)) or _out(
        _run([*git, "config", "--get", "remote.origin.url"], area)
    )
    if not raw:
        raise PushError("the area's repo has no origin remote: add one with  git remote add origin <url>")
    if CREDENTIALS.match(raw):
        raise PushError("the origin URL holds a user name or token: use a credential helper or ssh instead")
    name = github_repo(raw)
    if not name:
        raise PushError(f"origin ({redact(raw)}) is not a github.com repository: push-pr opens a GitHub pull request")
    r = _run([*git, "remote", "get-url", "--push", "origin"], area)
    url = _out(r)
    if r.returncode != 0 or not url or url.startswith("-") or "\n" in url or url.lower().startswith("ext::"):
        raise PushError(f"the origin push URL is not usable ({_why(r) or 'empty'})")
    return url, name


def github_repo(url):
    """'owner/name' for a github.com origin URL, else ''."""
    m = GITHUB.match(url)
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def gh_bin():
    found = shutil.which("gh")
    if not found:
        raise PushError("gh (the GitHub command) is not on PATH: install it and log in with  gh auth login")
    return found


def _gh(area, *args):
    r = _run([gh_bin(), *args], area)
    return r, r.stdout.decode("utf-8", "replace")


def _json(out, what):
    try:
        return json.loads(out)
    except ValueError:
        raise PushError(f"gh {what} gave an answer that is not JSON") from None


def gh_ready(area, repo_name):
    """Before anything is pushed: gh is logged in to github.com and the repository resolves. Returns its default branch."""
    r, _ = _gh(area, "auth", "status", "--hostname", "github.com")
    if r.returncode != 0:
        raise PushError("gh is not logged in to github.com: run  gh auth login")
    r, out = _gh(area, "repo", "view", repo_name, "--json", "nameWithOwner,defaultBranchRef")
    if r.returncode != 0:
        raise PushError(f"gh cannot see the repository {repo_name}: {_why(r)}")
    d = _json(out, "repo view")
    base = ((d.get("defaultBranchRef") or {}).get("name") or "") if isinstance(d, dict) else ""
    if str(d.get("nameWithOwner", "")).lower() != repo_name.lower() or not BRANCH_NAME.fullmatch(base) or base.startswith("-"):
        raise PushError(f"gh repo view gave no usable default branch for {repo_name}")
    return base


def on_origin(repo, url, base, safe):
    """Every origin ref's commit the trusted repo has, after fetching origin's default branch (objects only, no ref
    written): what `git push` will not send again."""
    r = _run(["git", "-C", str(repo), *safe, "ls-remote", "--heads", "--tags", url], repo)
    if r.returncode != 0:
        raise PushError(f"cannot list origin's branches: {_why(r)}")
    shas = sorted({ln.split("\t", 1)[0] for ln in _out(r).splitlines() if re.match(r"[0-9a-f]{40}\t", ln)})
    r = _run(["git", "-C", str(repo), *safe, "-c", "core.alternateRefsCommand=", "fetch", "-q", "--no-tags", "--no-write-fetch-head",
              "--no-recurse-submodules", url, f"refs/heads/{base}"], repo, timeout=600)  # fmt: skip
    if r.returncode != 0:
        raise PushError(f"cannot fetch origin's {base}: {_why(r)}")
    r = _run(["git", "-C", str(repo), *safe, "cat-file", "--batch-check"], repo, input="".join(f"{x}^{{commit}}\n" for x in shas).encode())
    have = {ln.split()[0] for ln in _out(r).splitlines() if ln.endswith(" commit") or " commit " in ln}
    return sorted(have)


def push(repo, url, sha, name, safe):
    """Push commit `sha` from the trusted repo to `url` as refs/heads/<name>. No force: an existing branch that is not
    an ancestor is refused by git."""
    ref = f"refs/heads/{name}"
    if _run(["git", "-C", str(repo), *safe, "check-ref-format", ref], repo).returncode != 0:
        raise PushError(f"{name!r} cannot be a branch name")
    r = _run(["git", "-C", str(repo), *safe, "push", "--quiet", "--no-verify", "--no-follow-tags", url, f"{sha}:{ref}"], repo, timeout=600)
    if r.returncode != 0:
        raise PushError(f"git push of {name} to origin failed: {_why(r)}")


def ours(pr, sha):
    """True if a PR (gh's JSON) is from origin itself (not a fork) and its head is the pushed commit."""
    return isinstance(pr, dict) and pr.get("isCrossRepository") is False and pr.get("headRefOid") == sha


def find_pr(area, name, repo_name, sha):
    """The URL of an open PR from origin's branch `name` at `sha`, or '' (a fork's PR with the same branch name is not it)."""
    r, out = _gh(area, "pr", "list", "--repo", repo_name, "--head", name, "--state", "open", "--json",
                 "url,headRefOid,isCrossRepository", "--limit", "20")  # fmt: skip
    if r.returncode != 0:
        raise PushError(f"gh pr list failed: {_why(r)}")
    rows = _json(out or "[]", "pr list")
    url = next((p.get("url", "") for p in (rows if isinstance(rows, list) else []) if ours(p, sha)), "")
    if url and not PR_URL.fullmatch(url):
        raise PushError("gh pr list gave an address that is not a PR")
    return url


def create_pr(area, name, title, body, repo_name, base):
    """Open the PR (head `name` into `base`); returns its URL."""
    r, out = _gh(area, "pr", "create", "--repo", repo_name, "--base", base, "--head", name, "--title", title, "--body", body)
    urls = PR_URL.findall(out)
    if r.returncode != 0 or not urls:
        raise PushError(f"gh pr create failed: {_why(r) or 'no PR address in its answer'}")
    return urls[-1]


def pr_state(area, url):
    """gh's view of the PR at `url`: a dict with state (OPEN, MERGED or CLOSED), headRefOid, isCrossRepository."""
    if not PR_URL.fullmatch(url or ""):
        raise PushError(f"no PR address recorded ({url!r})")
    r, out = _gh(area, "pr", "view", url, "--json", "state,headRefOid,isCrossRepository")
    if r.returncode != 0:
        raise PushError(f"gh pr view failed: {_why(r)}")
    d = _json(out, "pr view")
    if not isinstance(d, dict) or d.get("state") not in STATES:
        raise PushError("gh pr view gave an answer with no known state")
    return d


def taken(site_dir, item):
    """Branch names other items of the area already pushed (journal pr_branch)."""
    out = set()
    for f in Path(site_dir).glob("items/*/journal.json"):
        if f.parent.name != item:
            try:
                out.add(json.loads(f.read_text(encoding="utf-8")).get("pr_branch") or "")
            except (OSError, ValueError, AttributeError):
                continue
    return out - {""}


def no_origin(area, safe):
    """Why the area cannot use push-pr (no usable github.com origin), or ''."""
    try:
        remote(area, safe)
    except PushError as e:
        return str(e)
    return ""


def approvable(j):
    """j, or for an item held stuck or scan-finding at finish-pr: a stand-in whose journal reads held needs-approval, so
    an approval not yet used (still naming the checked commit: roles.approval_check) lets `site-run <area> <item>` try again."""
    d = j.d
    if d.get("state") == "held" and d.get("stage") == "finish-pr" and d.get("held_reason") in ("stuck", "scan-finding"):
        return SimpleNamespace(d={**d, "held_reason": "needs-approval"})
    return j


def held_state(d, area, item, die):
    """For a journal (dict) held pr-open or pr-closed: its PR's state now, else ''. A PR that cannot be read, or one still
    open for an item held pr-open, ends the run: die(why, 1) (nothing written)."""
    if d.get("state") != "held" or d.get("held_reason") not in HOLDS:
        return ""
    try:
        pr = pr_state(area, d.get("pr_url") or "")
    except PushError as e:
        die(f"cannot read the pull request of {item}: {e}", 1)
    if pr["state"] == "OPEN" and d.get("held_reason") == "pr-open" and ours(pr, d.get("passed_sha")):
        die(f"{item} waits for its pull request to be merged: {d.get('pr_url')}", 1)
    return pr["state"] if ours(pr, d.get("passed_sha")) else "MOVED"


def take_settled(site_dir, journal, lock):
    """(id, its lock) of the first item held pr-open whose PR merged, closed or moved and whose lock is free, else None."""
    for item in settled(site_dir, journal, lambda url: pr_state(Path(site_dir).parent, url)):
        try:
            return item, lock.acquire(site_dir, item)
        except lock.Locked:
            continue
    return None


def settled(site_dir, journal, state_of):
    """Ids of the items held pr-open whose PR merged, closed, or no longer has the pushed commit as its head
    (state_of(url) -> gh's view; a failure is skipped, the item stays as it is)."""
    out = []
    for h in sorted(Path(site_dir).glob("items/*/")):
        if os.path.lexists(h / "drop.json"):
            continue
        try:
            d = journal.read(h) or {}
        except ValueError:
            continue
        if d.get("state") == "held" and d.get("held_reason") == "pr-open":
            try:
                pr = state_of(d.get("pr_url") or "")
            except PushError:
                continue
            if pr["state"] != "OPEN" or not ours(pr, d.get("passed_sha")):
                out.append(h.name)
    return out


WAIVER = "scan-waived"


def forced_paths(run, git, base, tip):
    """lib/redpaths.py again at push time: `.github/**`, and the prepare set when the site file has `prepare:` (run.prepare)."""
    changed = git("diff", "--name-only", "-z", "--no-renames", base, tip).decode("utf-8", "replace").split("\0")
    return redpaths.forced([x for x in changed if x], "push-pr", getattr(run, "prepare", ()), git, base, tip)


def digest(found):
    """The hash of the FULL finding list (the journal keeps at most scan.CAP of them; the waiver names this hash)."""
    return hashlib.sha256("\n".join(found).encode()).hexdigest()


def red_ok(marker, tip):
    """The approval file has `red approved: <tip>` (site-approve --red after it showed the forced-red diff)."""
    try:
        return f"red approved: {tip}" in marker.read_text(encoding="utf-8").splitlines()
    except (OSError, AttributeError, ValueError):
        return False


def waiver(home, tip, found):
    """True if items/<id>/scan-waived (site-approve --scan) names exactly `tip` and the hash of exactly these findings. Any
    other waiver is kept as scan-waived-stale-<time> (so a new --scan can be written; the commit is scanned again)."""
    p = Path(home) / WAIVER
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if isinstance(d, dict) and d.get("sha") == tip and d.get("digest") == digest(found):
        return True
    os.rename(p, p.with_name(f"{WAIVER}-stale-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}"))
    return False


def _hold(run, t0, s, row, reason, why, result="nothing pushed"):
    row(t0, s, result)
    return run.hold(reason, why)


def finish(run, site, repo, item_id, marker, deny, *, template, git, row, used, scan, safe, event):
    """bin/site-run's finish step push-pr for `run` (its Run). red: the push action's level is red; git(*args, input=None)
    -> stdout bytes in the trusted repo; row(t0, start, result): a finish row in the record; used(marker): the approval
    used up; scan: lib/scan.py; event: site-run's event(). Returns site-run's exit status (always a hold). The push is
    red whatever the area's levels: no approval file, no push."""
    t0, s, tip, again = time.monotonic(), datetime.now(UTC), run.passed_sha, f"site-run {site} {item_id}"
    if run.j.get("pr_url"):  # a run killed after the PR was opened: nothing to do twice
        run.pr_url = run.j.get("pr_url")
        row(t0, s, "PR already open")
        used(marker)
        return run.hold("pr-open", f"pull request open: {run.pr_url}; the owner merges it")
    clear = f"site-approve {site} {item_id}"
    if not marker:
        run.waiting = f"push (red): run `{clear}`, then `site-run {site} {item_id}`"
        print(f"Clear it with:  {clear}\nthen run:  site-run {site} {item_id}")
        return run.hold("needs-approval", f"push is red; waiting for `{clear}`",
                        f"needs approval: push the branch to origin and open a pull request (red). Clear it with: {clear}")  # fmt: skip
    area = Path(site)
    try:  # everything that can fail before a push: nothing leaves the machine until all of it passed
        url, repo_name = remote(area, safe)
        base_branch = gh_ready(area, repo_name)
        text = (run.home / "item.md").read_text(encoding="utf-8")
        title = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.startswith("#")), item_id)
        num = issue(text)
        name = branch(template, item_id, title, num, taken(run.site_dir, item_id))
        have = on_origin(repo, url, base_branch, safe)
        nots = "".join(f"^{x}\n" for x in have).encode()
        base = git("merge-base", "refs/heads/main", tip).decode().strip()
        if extra := int(git("rev-list", "--count", "--stdin", base, input=nots).decode().strip() or 0):
            raise PushError(f"the trusted main has {extra} commit(s) that origin's {base_branch} lacks (an unpushed local commit or a "
                            f"local merge would go public with this branch): push or remove them, then {again}")  # fmt: skip
        first = git("log", "--reverse", "--format=%s", f"{base}..{tip}").decode("utf-8", "replace").split("\n", 1)[0]
        t, body = pr_title(title, num, first), pr_body(item_id, tip, num)
        forced = forced_paths(run, git, base, tip)
        found = scan.findings(git, tip, have, deny, extra=(("PR title", t), ("PR body", body)))
    except (PushError, scan.ScanError) as e:
        return _hold(run, t0, s, row, "stuck", f"push-pr: {e}; nothing pushed (the approval still holds: {again})")
    if forced and not red_ok(marker, tip):  # an approval written without --red (or before this rule): never pushes .github/**
        print(f"{item_id} changes {', '.join(forced[:5])}: run  {clear}  (it shows that diff), then  {again}")
        return _hold(run, t0, s, row, "needs-approval", f"push (red): the change touches {', '.join(forced[:5])}, so the approval must "
                     f"come from `{clear} --red <sha>` after that diff was shown; nothing pushed")  # fmt: skip
    run.scanned = f"{len(found)} finding(s)" if found else "clean"
    if found and not waiver(run.home, tip, found):
        run.j.set(scan_findings=found[: scan.CAP], scan_sha=tip, scan_digest=digest(found), scan_count=len(found))
        shown = found[: scan.CAP]
        run.told += [f"scan: {f}" for f in shown] + ([f"scan: ... and {len(found) - len(shown)} more"] if len(found) > len(shown) else [])
        print("Public-repo scan findings (nothing was pushed):\n  " + "\n  ".join(shown))
        return _hold(run, t0, s, row, "scan-finding", f"the public-repo scan found {len(found)} thing(s) that must not go public; nothing "
                     f"pushed (a false positive: site-approve {site} {item_id} --scan): " + "; ".join(found[:10]))  # fmt: skip
    if found:
        run.scanned = f"{len(found)} finding(s), waived by the owner for {tip[:10]}"
        run.told.append(f"scan: {len(found)} finding(s) waived by the owner (site-approve --scan) for {tip[:10]}")
        event(
            site, item_id, "checking-work", f"public-repo scan: {len(found)} finding(s) waived by a person for {tip[:10]}", actor="person"
        )
    try:
        push(repo, url, tip, name, safe)
    except PushError as e:
        return _hold(run, t0, s, row, "stuck", f"push-pr: {e} (the approval still holds: {again})", "push failed")
    run.j.set(pr_branch=name)
    try:
        run.pr_url = find_pr(area, name, repo_name, tip) or create_pr(area, name, t, body, repo_name, base_branch)
    except PushError as e:
        return _hold(run, t0, s, row, "stuck", f"push-pr: branch {name} is on origin with no pull request yet ({e}); {again} tries again",
                     "pushed, no PR")  # fmt: skip
    run.j.set(pr_url=run.pr_url)  # before the approval is used: a kill after this reuses the PR
    row(t0, s, "pushed, PR open")
    if os.path.lexists(run.home / WAIVER):
        os.rename(run.home / WAIVER, run.home / f"{WAIVER}-used-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}")
    print(f"Pushed {tip[:10]} to origin as {name} and opened {run.pr_url} (base {base_branch}). The factory never merges it.")
    used(marker)
    return run.hold("pr-open", f"pull request open: {run.pr_url}; the owner merges it")


def settle(run, site, item_id, state, row, event):
    """An item held pr-open or pr-closed whose PR is now `state`: MERGED done (0); CLOSED held pr-closed; OPEN held
    pr-open; MOVED (from a fork, or its head is no longer the pushed commit) held stuck. row: as in finish; event: event()."""
    run.pr_url, run.passed_sha, run.finish = run.j.get("pr_url") or "", run.j.get("passed_sha") or "", "push-pr"
    row(time.monotonic(), datetime.now(UTC), f"PR {state.lower()}")
    if state == "MOVED":
        return run.hold("stuck", f"the pull request {run.pr_url} no longer has the checked commit {run.passed_sha[:10]} as its head "
                        "(new commits, or not from origin): the factory does not vouch for it; merge or close it yourself, then site-drop")  # fmt: skip
    if state != "MERGED":
        why = "was closed without a merge" if state == "CLOSED" else "is open again; the owner merges it"
        return run.hold("pr-closed" if state == "CLOSED" else "pr-open", f"the pull request {why}: {run.pr_url}")
    run.outcome = f"done: pull request merged ({run.pr_url})"
    event(site, item_id, "done", f"pull request merged: {run.pr_url}", actor="finisher")
    print(f"DONE {item_id}: its pull request was merged ({run.pr_url}).")
    return 0
