"""Paths whose change makes an approval red whatever the level, with that part of the diff shown first (site-approve).
Loaded by path; stdlib only. The one place that answers "which changed paths force red"; site-run (the merge level),
site-approve (what it shows first, and --red) and lib/pushpr.py (again at push time) all ask here. Two providers:

- the finish step's globs (FORCED). push-pr: `.github/**` (pushing a branch runs the repo's CI with its secrets before
  anyone reviewed the change).
- the prepare set, when the approved site file has `prepare:` (decision 2026-12-18-prepare-step, amended): every
  pyproject.toml, uv.lock, uv.toml, .python-version, setup.py, setup.cfg, hatch.toml and the build hooks those name, per
  repo (lib/prepare.py red_paths), because prepare runs outside the wall with the network on at the next item.
"""

import importlib.util
import re
from pathlib import Path


def _load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


denypaths, prepare = _load("denypaths"), _load("prepare")

FORCED = {"push-pr": (".github/**",)}
WHY = {"finish": "push-pr: pushing runs the repo's CI with its secrets", "prepare": "the prepare set: what runs outside the wall, network on, at the next item's prepare"}  # fmt: skip


def globs(finish):
    """The forced-red globs for an area whose finish step is `finish` (None: not known, so every list applies)."""
    if finish is None:
        return tuple(g for gs in FORCED.values() for g in gs)
    return FORCED.get(finish, ())


def groups(paths, finish, prepare_argv=(), git_out=None, base="", ref=""):
    """[(provider, changed paths it forces red)], providers with none left out. The prepare set needs the site's prepare
    argv (none: no rule) and git_out(*args) -> bytes in the trusted repo, with the diff's two ends base and ref."""
    out = []
    gs = globs(finish)
    if mine := [p for p in paths if any(denypaths.matches(g, p) for g in gs)]:
        out.append(("finish", mine))
    if prepare_argv and (mine := prepare.red_paths(git_out, base, ref, [(p,) for p in paths])):
        out.append(("prepare", mine))
    return out


def forced(paths, finish, prepare_argv=(), git_out=None, base="", ref=""):
    """The changed paths that make the approval red and are shown first (every provider, in the diff's order)."""
    hit = {p for _, ps in groups(paths, finish, prepare_argv, git_out, base, ref) for p in ps}
    return [p for p in paths if p in hit]


def level(level_now, finish, prepare_argv, git_out, ref):
    """(the merge's level, why it is red: '' or '; touches ...') for the change from main's merge-base to ref (site-run)."""
    base = git_out("merge-base", "refs/heads/main", ref).decode().strip()
    g = groups([c[0] for c in denypaths.changes(git_out, base, ref)], finish, prepare_argv, git_out, base, ref)
    why = "".join(f"; touches {'the prepare set' if k == 'prepare' else 'forced-red paths'}: {', '.join(ps[:5])}" for k, ps in g)
    return ("red" if g else level_now), why


TRIGGERS = re.compile(r"(?<![A-Za-z0-9_-])(?:push|pull_request(?:_target)?)(?![A-Za-z0-9-])")
ON_KEY = re.compile(r"""^(?:on|"on"|'on')[ \t]*:(.*)$""")


def runs_on_push(text):
    """A GitHub workflow file whose top-level `on:` names push, pull_request or pull_request_target. A simple read, not a
    YAML parser: True when unsure (no `on:` found), so the owner is told too often rather than too rarely."""
    lines = text.splitlines()
    for k, line in enumerate(lines):
        m = ON_KEY.match(line)
        if not m:
            continue
        block = [m.group(1).split("#")[0]]
        for nxt in lines[k + 1 :]:
            if nxt.strip() and not nxt[0].isspace() and not nxt.lstrip().startswith("#"):
                break  # the next top-level key
            block.append(nxt.split("#")[0])
        return bool(TRIGGERS.search("\n".join(block)))
    return True
