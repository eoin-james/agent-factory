"""Run record names: <item>-<UTC time to the microsecond>Z[-run<N>].md. Loaded by path.

A name is never reused (records are created exclusively); the newest record is the one with the
latest time, then the highest run number, never the one that sorts last as text.
"""

import json
import os
import re
import secrets
from datetime import UTC, datetime

STAMP = "%Y%m%dT%H%M%S%fZ"
REPLY_CAP = 20000  # characters of one agent reply kept in the markdown record


def stamp(t=None):
    return (t or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")


def oneline(text):
    """Agent text or anything else on one line, so it can never start a line of its own."""
    return " ".join(str(text).split())


def fenced(items, empty):
    """Agent text for the human record: one code block (each reply whole, up to REPLY_CAP characters),
    any fence inside the text neutralised. Decisions never read this; they read the record's sidecar .json."""
    lines = [re.sub(r"`{3,}|~{3,}", "'" * 3, str(v))[:REPLY_CAP] for v in items] or [empty]
    return "```\n" + "\n".join(lines) + "\n```"


def pattern(item):
    return re.compile(re.escape(item) + r"-(\d{8}T\d{12}Z)(?:-run(\d+))?\.md")


def sidecar(path):
    """The machine-readable twin of a run record: <record>.json, written only by the factory.
    Every decision (approve, resume) reads this, never the markdown, which holds agent text."""
    return path.with_suffix(".json")


def read_state(path):
    """The sidecar's dict, or None if the record has no sidecar (older records: not approvable).
    Raises ValueError if the sidecar exists but is not a JSON object."""
    side = sidecar(path)
    if not side.is_file():
        return None
    data = json.loads(side.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{side.name} is not a JSON object")  # noqa: TRY004
    return data


def latest(runs, item):
    """(path, state) of the item's newest run record: state is its sidecar dict, or None if the record
    has no sidecar. (None, None) if the item has no record. Raises OSError or ValueError if the
    folder or a sidecar cannot be read."""
    pat = pattern(item)
    found = []
    for f in runs.iterdir():
        m = pat.fullmatch(f.name)
        if m:
            found.append((m.group(1), int(m.group(2) or 1), f))
    if not found:
        return None, None
    f = max(found)[2]
    return f, read_state(f)


def held_for_approval(state, tip):
    """True only if the sidecar says: held for approval on exactly this passed commit."""
    return bool(state) and state.get("held_reason") == "needs-approval" and state.get("passed_sha") == tip


def write_sidecar(side, state):
    """Atomic and never over an existing file: write a temp file beside it, then hard-link it into place
    (link fails if the name exists) and drop the temp. A reader sees no sidecar or the whole one."""
    tmp = side.with_name(f".{side.name}.{secrets.token_hex(8)}.tmp")
    try:
        with tmp.open("x", encoding="utf-8") as fh:
            json.dump(state, fh, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.link(tmp, side)
    finally:
        tmp.unlink(missing_ok=True)


def write_run(run, runs):
    """Write the run record <item>-<time>.md and its sidecar .json into `runs`, never over an existing one.
    `run` is site-run's Run. Returns the record's path. No record without its sidecar."""
    runs.mkdir(parents=True, exist_ok=True)
    base = f"{run.item}-{run.start.strftime(STAMP)}"
    path, n = runs / f"{base}.md", 1
    total_m = round(sum(s["minutes"] for s in run.stages), 2)
    total_t = sum(s["tokens"] for s in run.stages)
    opt = [("held reason", run.held_reason), ("passed sha", run.passed_sha), ("exported", run.exported),
           ("pull request", getattr(run, "pr_url", "")), ("public-repo scan", getattr(run, "scanned", "")),
           ("work clone archived", run.archive), ("waiting for approval", run.waiting), ("resumed", run.resumed and "yes"),
           ("resumed after a stop at", run.recovered), ("prepare log", getattr(run, "prepare_log", ""))]  # fmt: skip
    L = [
        f"# Run: {run.item}", "",
        f"- site: {run.site}", f"- item: {run.item}",
        f"- recipe version: {run.recipe_version}", f"- recipe sha256: {run.recipe_sha256}",
        f"- claude binary: {run.binary}", f"- plugin version: {run.plugin}",
        f"- started: {stamp(run.start)}", f"- ended: {stamp()}", f"- outcome: {oneline(run.outcome)}",
        f"- item check record: {run.item_check_record or '(none)'}", f"- kind of work: {run.kind or '(none)'}",
        *[f"- {k}: {v}" for k, v in opt if v],
        *([f"- processes under the run's folders, not ours, left alone: {'; '.join(run.left)}"[:1000]] if run.left else []),
        *([f"- processes left running and killed: {'; '.join(run.swept)}"[:1000]] if run.swept else []),
        "", "## Stages", "", "| stage | start | end | minutes | tokens | result |", "| --- | --- | --- | --- | --- | --- |",
    ]  # fmt: skip
    L += [f"| {s['stage']} | {s['start']} | {s['end']} | {s['minutes']} | {s['tokens']} | {s['result']} |" for s in run.stages]
    L += [f"| total | | | {total_m} | {total_t} | |", "", "## Checker verdicts", "", fenced(run.verdicts, "(none)")]
    L += ["", "## Builder said", "", fenced(run.builder_said, "(nothing; no attempt)")]
    L += ["", "## Told the owner", ""] + ([f"- {x}" for x in run.told] or ["- (nothing)"])
    L += ["", "## Outcome", "", oneline(run.outcome), ""]
    while True:
        try:
            with path.open("x", encoding="utf-8") as fh:
                fh.write("\n".join(L))
        except FileExistsError:
            n += 1
            path = runs / f"{base}-run{n}.md"
            continue
        try:  # no record without state: if the sidecar cannot be written, the markdown goes too
            state = {
                "site": run.site, "item": run.item, "record": path.name, "started": stamp(run.start), "ended": stamp(),
                "outcome": oneline(run.outcome), "outcome_kind": run.outcome.split(":", 1)[0], "held_reason": run.held_reason,
                "passed_sha": run.passed_sha, "exported": run.exported, "pr_url": getattr(run, "pr_url", ""), "finish": run.finish, "resumed": run.resumed,
                "recipe_sha256": run.recipe_sha256, "recipe_version": run.recipe_version, "kind": run.kind,
                "tokens": total_t, "minutes": total_m, "stages": run.stages,
            }  # fmt: skip
            write_sidecar(sidecar(path), state)
            return path
        except BaseException:
            path.unlink(missing_ok=True)
            raise
