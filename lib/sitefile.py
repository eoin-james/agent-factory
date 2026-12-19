"""The area's site file: factory.md, read ONLY from the trusted repo's main (item 27b). Loaded by path; stdlib only.

The working tree's factory.md is never read for a decision (an agent, or anything, may have written it). read()
gives the exact bytes of main:factory.md in <area>/.factory/repo, read with safe git (no hooks, no config from the
area: wall.git_env, GIT_CONFIG_GLOBAL = the area's own gitconfig). Their sha256 is what the owner approves: the first
time by typing it (site-new <area> --approve-site-file <sha>), later by typing it again (site-approve <area>
--site-file shows the diff and the hash; site-approve <area> --site-file <sha> records it). Only a file that
usable() accepts (UTF-8, and every check of recipe-check --stdin passes) is ever recorded, and what a
person sees of it goes through shown() (every non-printable character escaped). The approval is
<area>/.factory/site-file.approved; approved() is its one parser. lib/recipe.py parses the text (the one parser of
the site file); bin/factory-config reads its settings.
"""

import difflib
import hashlib
import importlib.util
import os
import secrets
import shlex
import stat
import subprocess
from datetime import UTC, datetime
from pathlib import Path

NAME = "factory.md"
APPROVED = "site-file.approved"
LEFTOVERS = ("site.yaml", "recipe.md")  # what areas had before item 27b: never read now, so their presence refuses
MAX_BYTES = 1 << 20
TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "factory.md"
_rspec = importlib.util.spec_from_file_location("recipe", Path(__file__).resolve().parent / "recipe.py")
recipe = importlib.util.module_from_spec(_rspec)
_rspec.loader.exec_module(recipe)


class SiteFileError(Exception):
    """The site file cannot be used: one line with the next command. Callers refuse (fail closed)."""


def _git(wall, site_dir, *args):
    repo = Path(site_dir) / "repo"
    try:
        return subprocess.run(["git", f"--git-dir={repo}", *wall.GIT_SAFE, *args], check=False, capture_output=True,
                              timeout=60, env=wall.git_env(site_dir), stdin=subprocess.DEVNULL)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(args, 127, b"", str(e).encode())


def read(wall, site_dir):
    """(bytes, git blob id) of factory.md on the trusted repo's main. SiteFileError if there is none, it is not a
    plain file, it is too big, git fails, or a pre-27b settings file is still in the state folder."""
    site_dir = Path(site_dir)
    area = shlex.quote(str(site_dir.parent))  # as the owner types it (a path may hold spaces)
    for name in LEFTOVERS:
        if os.path.lexists(site_dir / name):
            raise SiteFileError(
                f"{site_dir / name} is not read any more (item 27b: the area's settings and recipe are factory.md, committed in "
                f"the area): move what it says into factory.md, commit it, then move it into {site_dir / 'archive'}/"
            )
    if not (site_dir / "repo" / "HEAD").is_file():
        raise SiteFileError(f"the area has no trusted repo at {site_dir / 'repo'}: run  site-new {area}")
    r = _git(wall, site_dir, "ls-tree", "-z", "refs/heads/main", "--", NAME)
    if r.returncode != 0:
        raise SiteFileError(f"cannot read the trusted repo's main: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    entry = r.stdout.rstrip(b"\0")
    if not entry:
        raise SiteFileError(
            f"the trusted repo's main has no {NAME}: commit one to the area's main (a template: {TEMPLATE}), then run  site-new {area}"
        )
    meta = entry.partition(b"\t")[0].split()
    if len(meta) != 3 or meta[1] != b"blob" or meta[0] not in (b"100644", b"100755"):
        raise SiteFileError(f"{NAME} on the trusted main is not a plain file (a link, folder or submodule): commit a plain file")
    blob = meta[2].decode("ascii", "replace")
    r = _git(wall, site_dir, "cat-file", "-s", blob)  # the size first: a huge blob is never loaded
    if r.returncode != 0 or not r.stdout.strip().isdigit():
        raise SiteFileError(f"cannot read {NAME} from the trusted main: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    if int(r.stdout) > MAX_BYTES:
        raise SiteFileError(f"{NAME} on the trusted main is over {MAX_BYTES} bytes")
    r = _git(wall, site_dir, "cat-file", "blob", blob)  # the same bytes as `git show main:factory.md`, never a textconv
    if r.returncode != 0:
        raise SiteFileError(f"cannot read {NAME} from the trusted main: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    if len(r.stdout) > MAX_BYTES:
        raise SiteFileError(f"{NAME} on the trusted main is over {MAX_BYTES} bytes")
    return r.stdout, blob


def digest(data):
    return hashlib.sha256(data).hexdigest()


def text(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise SiteFileError(f"{NAME} on the trusted main is not UTF-8 text: {e}") from None


def _recipe_check():
    """bin/recipe-check as a module (loaded when first needed: it loads this file too)."""
    from importlib.machinery import SourceFileLoader

    spec = importlib.util.spec_from_loader(
        "recipe_check", SourceFileLoader("recipe_check", str(TEMPLATE.parent.parent / "bin" / "recipe-check"))
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def usable(data, site_dir):
    """The text of these bytes if the factory can use them as the site file of the area whose state folder is
    site_dir: not empty, UTF-8, and every check of  recipe-check --stdin <area>  passes on them (the same function,
    bin/recipe-check's check(): the one parser lib/recipe.py, the core ontology, the settings as factory-config reads
    them). Else SiteFileError, with recipe-check's lines. Nothing else is ever shown as approvable or approved."""
    if not data:
        raise SiteFileError(f"{NAME} on the trusted main is empty")
    out = text(data)
    found = _recipe_check().check(site_dir, out)
    if found:
        raise SiteFileError(f"{NAME} on the trusted main is not a usable site file (as recipe-check says): " + "\n  ".join(found))
    return out


def prepare_line(data):
    """The line every approval prompt shows (site-new, site-approve --site-file): the prepare command this file would
    have site-run run OUTSIDE the wall (lib/prepare.py), or that there is none. Call it on usable() bytes only."""
    argv = recipe.load(text(data)).prepare
    if not argv:
        return "prepare: none (nothing runs outside the wall)"
    return f"prepare (runs OUTSIDE the wall, network on, in each new item's clone of main): {' '.join(argv)}"


def _esc(c):
    return "\\t" if c == "\t" else f"\\x{ord(c):02x}" if ord(c) < 0x100 else f"\\u{{{ord(c):04x}}}"


def shown(s):
    """s as it is safe to print to a terminal: every non-printable character but newline is escaped as \\xNN or
    \\u{...} (so control bytes, escape sequences and bidi overrides cannot hide or move text), and a tab as \\t
    except in a line's leading indentation (a run of tabs cannot push the rest of a line out of sight)."""
    out = []
    for ln in s.split("\n"):
        lead = len(ln) - len(ln.lstrip(" \t"))
        out.append(ln[:lead] + "".join(c if c.isprintable() else _esc(c) for c in ln[lead:]))
    return "\n".join(out)


def approved(site_dir):
    """{'sha256', 'blob', 'approved at'} from .factory/site-file.approved; None if there is none. ValueError if it
    is not as the factory writes it."""
    p = Path(site_dir) / APPROVED
    if not os.path.lexists(p):
        return None
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # never through a link (it is refused)
    except OSError as e:
        raise ValueError(f"{p} cannot be read (a link, or not a plain file: the factory writes a plain file): {e}") from e
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"{p} is not a plain file (the factory writes a plain file)")
        with os.fdopen(fd, "rb") as f:
            fd = None
            raw = f.read(4097)
        if len(raw) > 4096:
            raise ValueError(f"{p} is too big for an approval")
        lines = raw.decode("utf-8").removesuffix("\n").split("\n")  # newline only, as everywhere in the site file
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"{p} cannot be read: {e}") from e
    finally:
        if fd is not None:
            os.close(fd)
    out = {}
    for ln in lines:
        key, sep, value = ln.partition(": ")
        if not sep or key in out or key not in ("sha256", "blob", "approved at"):
            raise ValueError(f"{p}: odd line {ln[:80]!r}")
        out[key] = value.strip()
    sha = out.get("sha256", "")
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise ValueError(f"{p}: no sha256 line with 64 hex digits")
    return out


def record(site_dir, data, blob):
    """Write the approval of these exact bytes. The old approval is kept in archive/ (never deleted); the new one
    replaces it in one rename (a reader sees the old or the new)."""
    site_dir = Path(site_dir)
    p, now = site_dir / APPROVED, datetime.now(UTC)
    tmp = site_dir / f".{APPROVED}.{secrets.token_hex(6)}.tmp"
    try:
        with tmp.open("x", encoding="utf-8") as f:
            f.write(f"sha256: {digest(data)}\nblob: {blob}\napproved at: {now.strftime('%Y-%m-%dT%H:%M:%SZ')}\n")
            f.flush()
            os.fsync(f.fileno())
        if os.path.lexists(p):
            if p.is_symlink() or not p.is_file():
                raise ValueError(f"{p} is a link or not a plain file: move it into {site_dir / 'archive'}/ first")
            (site_dir / "archive").mkdir(exist_ok=True)
            os.link(
                p,
                site_dir / "archive" / f"site-file-{now.strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(2)}.approved",
                follow_symlinks=False,
            )
        os.replace(tmp, p)
    finally:
        if os.path.lexists(tmp):  # our own temp file, never the approval: nothing half-written is left behind
            tmp.unlink()


def current(wall, site_dir):
    """(text, sha256, why) of the trusted main's factory.md: why is '' when it is the approved one, else the held
    line (the file changed since it was approved). SiteFileError if it was never approved or cannot be used."""
    site_dir = Path(site_dir)
    area = shlex.quote(str(site_dir.parent))  # as the owner types it (a path may hold spaces)
    data, _ = read(wall, site_dir)
    sha = digest(data)
    try:
        ok = approved(site_dir)
    except ValueError as e:
        raise SiteFileError(f"{e}: move it into {site_dir / 'archive'}/, then approve the site file again with  site-new {area}") from None
    if ok is None:
        raise SiteFileError(
            f"the site file is not approved yet: see it and its sha256 with  site-new {area}  then type the hash:  "
            f"site-new {area} --approve-site-file <sha256>"
        )
    why = "" if ok["sha256"] == sha else (
        f"{NAME} on the trusted main changed since it was approved ({ok['sha256'][:12]} -> {sha[:12]}): "
        f"a person looks at the change and its sha256 with  site-approve {area} --site-file  then types the hash:  "
        f"site-approve {area} --site-file <sha256>"
    )  # fmt: skip
    return text(data), sha, why


def approved_text(wall, site_dir):
    """The trusted main's factory.md text, only if it is the approved one; else SiteFileError (held line)."""
    out, _, why = current(wall, site_dir)
    if why:
        raise SiteFileError(why)
    return out


def _split(s):
    """Lines split at newline only (str.splitlines also splits at form feed, U+2028 and others), each keeping it."""
    parts = s.split("\n")
    return [ln + "\n" for ln in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def diff(wall, site_dir, old, data):
    """The change from the approved factory.md (old: the approval, as approved() gives it) to these exact bytes, made
    here with difflib (no git diff: nothing can turn it into "Binary files differ"), already escaped with shown().
    The approved bytes come from its blob, only if their sha256 is the approved one; else None (the caller shows the
    whole new file)."""
    blob = old.get("blob", "")
    if not blob or len(blob) not in (40, 64) or any(c not in "0123456789abcdef" for c in blob):
        return None
    r = _git(wall, site_dir, "cat-file", "blob", blob)
    if r.returncode != 0 or digest(r.stdout) != old["sha256"]:
        return None
    a, b = (
        [shown(ln[:-1]) + "\n" if ln.endswith("\n") else shown(ln) for ln in _split(x.decode("utf-8", "backslashreplace"))]
        for x in (r.stdout, data)
    )  # each line escaped on its own (its indentation is its own)
    out = "".join(ln if ln.endswith("\n") else ln + "\n\\ No newline at end of file\n"
                  for ln in difflib.unified_diff(a, b, "approved/factory.md", "main/factory.md"))  # fmt: skip
    return out
