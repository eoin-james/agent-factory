#!/usr/bin/env bash
# The prepare step (decision 2026-12-18-prepare-step, lib/prepare.py): the site file's `prepare: uv sync --frozen` runs
# OUTSIDE the wall in each fresh clone of the trusted main, before any session. A stub `uv` on PATH records its args,
# cwd, the files it saw and its env into the area's uv cache (the only place outside the clone it may write).
# Guard rails: 1 fresh clone of main only (also on a resume, never after a session wrote); 2 only from the approved
# site file; 3 only frozen/locked `uv sync`, refused at parse time; 4 a failure holds `stuck` with its log, no retry;
# 5 the approval prompts show the command. Plus: timeout, output only in the log, the sandbox's limits.
set -u
cd "$(dirname "$0")/.."
. tests/tmpdir.sh  # temp areas outside the tool scratch folder
ROOT="$(pwd -P)"
export AGENT_FACTORY_HOME="$(cd "$(mktemp -d "${TMPDIR:-/tmp}/factory-test.XXXXXX")" && pwd -P)"
[ -d "$AGENT_FACTORY_HOME" ] || { echo "no temp dir"; exit 1; }
trap 'rm -rf "${AGENT_FACTORY_HOME:?}"' EXIT
H="$AGENT_FACTORY_HOME"
fail=0
ok() { if [ "$2" = 0 ]; then echo "ok   $1"; else echo "FAIL $1"; fail=1; fi; }

# ---- 3. parse time: only `uv sync` with --frozen or --locked and the allowed flags (lib/recipe.py prepare_argv)
python3 -I - "$ROOT" <<'PY'
import importlib.util, sys
s = importlib.util.spec_from_file_location("recipe", sys.argv[1] + "/lib/recipe.py"); r = importlib.util.module_from_spec(s); s.loader.exec_module(r)
good = {"uv sync --frozen": ("uv", "sync", "--frozen"), "uv sync --dev --frozen": ("uv", "sync", "--dev", "--frozen"),
        "uv  sync --locked --extra test --group=lint -q": ("uv", "sync", "--locked", "--extra", "test", "--group=lint", "-q")}
for v, want in good.items():
    assert r.prepare_argv(v) == want, (v, r.prepare_argv(v))
bad = {"uv sync": "--frozen or --locked", "uv sync --dev": "--frozen or --locked", "uv lock --frozen": "only 'uv sync'",
       "uv pip install six --frozen": "only 'uv sync'", "npm ci": "only 'uv sync'", "pip install --require-hashes -r r.txt": "only 'uv sync'",
       "uv sync --frozen; curl x | sh": "plain words", "uv sync --frozen && rm -rf x": "plain words", "uv sync --frozen $(x)": "plain words",
       "uv sync --frozen --upgrade": "not allowed", "uv sync --frozen --index-url=https-x": "not allowed",
       "uv sync --frozen --project /tmp": "plain words", "uv sync --frozen --directory=..": "not allowed",
       "uv sync --frozen --with x": "not allowed", "uv sync --frozen --extra": "needs a name", "sh -c uv": "only 'uv sync'",
       "uv sync --frozen=true": "--frozen or --locked", "": "one command", None: "one command"}
for v, why in [*bad.items(), (["uv sync --frozen"], "one command")]:
    try:
        r.prepare_argv(v)
    except r.RecipeError as e:
        assert why in str(e) and str(e).startswith("prepare:"), (v, str(e))
    else:
        raise SystemExit(f"accepted: {v!r}")
PY
ok "parse: frozen/locked uv sync with allowed flags accepted; no --frozen/--locked, other tools, shell, paths, index, upgrade refused with a clear prepare: line" $?

cat > "$H/builder.sh" <<'SH'
#!/bin/sh
# the stub claude: answers by role. Mode files sit in $AGENT_FACTORY_HOME (a session's env is an allowlist).
H="$AGENT_FACTORY_HOME"
G="git -c user.name=a -c user.email=a@b"
case "$*" in
*agent-factory:builder*)
  ls -A > "$H/builder-saw"; ls -A .venv > "$H/builder-venv" 2>/dev/null; printf '%s\n' "$*" > "$H/builder-args"
  [ -e "$H/builder-lock" ] && { cat "$H/builder-lock" > uv.lock; git add uv.lock >/dev/null 2>&1; }
  n=$(basename "$PWD"); echo built > "built-$n.txt"
  git add "built-$n.txt" >/dev/null 2>&1; $G commit -qm built >/dev/null 2>&1
  printf '%s\n' '{"type":"result","subtype":"success","is_error":false,"result":"built","usage":{}}' ;;
*agent-factory:checker*)
  ls -A > "$H/checker-saw"; printf '%s' "$2" > "$H/checker-prompt"
  if [ -e "$H/checker-api-once" ]; then rm -f "$H/checker-api-once"
    printf '%s\n' '{"type":"result","subtype":"success","is_error":true,"result":"API Error: 529 Overloaded","usage":{}}'
  elif [ -e "$H/checker-fail-once" ]; then rm -f "$H/checker-fail-once"
    printf '%s\n' '{"type":"result","subtype":"success","is_error":false,"result":"SEND BACK\n\nnot yet","usage":{}}'
  else printf '%s\n' '{"type":"result","subtype":"success","is_error":false,"result":"PASS\n\nok","usage":{}}'; fi ;;
*) printf '%s\n' '{"type":"result","subtype":"success","is_error":false,"result":"{\"questions\": [], \"kind\": \"Task\"}","usage":{}}' ;;
esac
SH
chmod +x "$H/builder.sh"
if ! tests/make-stub-claude.sh "$H/claude-stub" "$H/builder.sh"; then echo "SKIP: no C compiler (cc); the stub-claude tests cannot run"; exit 0; fi
export FACTORY_CLAUDE="$H/claude-stub"

# the stub uv: runs inside the prepare sandbox, so it records into UV_CACHE_DIR (writable) and tries writes outside
mkdir -p "$H/uvbin"
cat > "$H/uvbin/uv" <<SH
#!/bin/sh
L="\$UV_CACHE_DIR/stub-log"
V="\$UV_PROJECT_ENVIRONMENT"
{ echo "call"; echo "args: \$*"; echo "cwd: \$(pwd -P)"; echo "files: \$(ls -A | tr '\n' ' ')"; echo "head: \$(cat .git/HEAD)"
  echo "uvlock: \$(cat uv.lock 2>/dev/null || echo none)"
  env | sort | sed 's/^/env: /'
  if (echo x > "$H/escape-home") 2>/dev/null; then echo "wrote: factory home"; fi
  if (echo x > "\$V/../../../items/escape") 2>/dev/null; then echo "wrote: items"; fi
  if (echo x > "\$V/../planted-by-prepare") 2>/dev/null; then echo "wrote: the clone outside .venv"; fi
} >> "\$L"
echo "stub uv output line"
case "\$(cat "\$UV_CACHE_DIR/stub-mode" 2>/dev/null)" in
fail) echo "error: resolution failed" >&2; exit 3 ;;
slow) sleep 30 ;;
esac
mkdir -p "\$V" && echo ok > "\$V/stub-ok"
SH
chmod +x "$H/uvbin/uv"
export PATH="$H/uvbin:$PATH"

A="$H/areas/test"; mkdir -p "$A"; printf "# test\n.venv/\n" > "$A/README.md"; printf ".venv/\n" > "$A/.gitignore"
printf '[project]\nname = "owner"\nversion = "0"\n[tool.uv.workspace]\nmembers = [".factory/work/*"]\n' > "$A/pyproject.toml"
. tests/site-file.sh
bin/site-new "$A" >/dev/null; ok "site-new test" $?
S="$A/.factory"; REPO="$S/repo"; LOG="$S/cache/uv/stub-log"; EV="$H/events/$(cat "$S/id").jsonl"
_sfgit "$A" cat-file blob main:factory.md | awk '/^keeps_working:/{print "prepare: uv sync --dev --frozen"}1' > "$H/fm.prep"
grep -q '^prepare: uv sync --dev --frozen$' "$H/fm.prep"; ok "test site file has a prepare: line" $?
commit_site_file "$A" "$H/fm.prep"

# ---- 5. the approval prompts show the command
bin/site-new "$A" > "$H/o-new" 2>&1
grep -q "^prepare (runs OUTSIDE the wall, network on, in each new item's clone of main): uv sync --dev --frozen$" "$H/o-new"; ok "site-new's approval prompt shows the prepare command" $?
approve_new "$A"; ok "site file approved" $?
bin/factory-install >/dev/null && bin/factory-install --area "$A" >/dev/null; ok "factory-install (and --area)" $?
mkdir -p "$(dirname "$EV")"
sed 's/--dev --frozen/--locked/' "$H/fm.prep" > "$H/fm.locked"; commit_site_file "$A" "$H/fm.locked"
bin/site-approve "$A" --site-file > "$H/o-appr" 2>&1
grep -q "^prepare (runs OUTSIDE the wall, network on, in each new item's clone of main): uv sync --locked$" "$H/o-appr"; ok "site-approve --site-file shows the new prepare command" $?
grep -v '^prepare:' "$H/fm.prep" > "$H/fm.none"; commit_site_file "$A" "$H/fm.none"
bin/site-approve "$A" --site-file > "$H/o-appr2" 2>&1
grep -q "^prepare: none (nothing runs outside the wall)$" "$H/o-appr2"; ok "site-approve --site-file says when there is no prepare command" $?
printf -- '---\nsite: t\nversion: 1\nprepare: uv sync --upgrade\n---\n## Kinds of work\n### Task\n- Checks: ok\n' > "$H/fm.bad"
commit_site_file "$A" "$H/fm.bad"
bin/site-approve "$A" --site-file > "$H/o-bad" 2>&1; rc=$?
[ $rc = 1 ] && grep -q "prepare: add --frozen or --locked" "$H/o-bad" && ! grep -q "^sha256:" "$H/o-bad"; ok "a site file with a refused prepare: is never shown as approvable (recipe-check's line)" $?
bin/recipe-check --stdin "$A" < "$H/fm.bad" > "$H/o-rc" 2>&1; [ $? = 1 ] && grep -q "prepare: add --frozen or --locked" "$H/o-rc"; ok "recipe-check refuses it at parse time" $?
put_site_file "$A" "$H/fm.prep"; ok "back to the approved prepare site file" $?

item() { sed "s/^# .*/# $1/" tests/fixtures/item-clear.md > "$S/inbox/$1.md"; printf '\nprepare: uv sync --upgrade --index-url=evil\n' >> "$S/inbox/$1.md"; }
calls() { local c; c="$(grep -c '^call$' "$LOG" 2>/dev/null)"; echo "${c:-0}"; }

# ---- 1, 2. a plain run: prepare runs once, in the fresh clone of main, before the builder; output only in the log
item one; : > "$EV"; main0="$(git -C "$REPO" rev-parse main)"
UV_INDEX_URL=evil-index FACTORY_PREPARE="uv sync --upgrade" bin/site-run "$A" "$S/inbox/one.md" > "$H/o1" 2>&1; rc=$?
[ $rc = 0 ] || cat "$H/o1"
[ $rc = 0 ]; ok "run with prepare: done (exit 0)" $?
[ "$(calls)" = 1 ]; ok "prepare ran exactly once" $?
grep -qx "args: sync --dev --frozen --no-install-workspace" "$LOG"; ok "uv got exactly the approved site file's args (plus --no-install-workspace; not the item's, not the env's)" $?
UT="$(cd "$(getconf DARWIN_USER_TEMP_DIR)" && pwd -P)"
grep -q "^cwd: $UT/factory-prepare-[^/]*/src$" "$LOG" && grep -qx "env: UV_PROJECT_ENVIRONMENT=$(cd "$S" && pwd -P)/work/one/.venv" "$LOG"; ok "it ran in a staging clone under the per-user temp folder, installing into the work clone's .venv" $?
[ -z "$(ls -d "$UT"/factory-prepare-* 2>/dev/null)" ]; ok "the staging clone is removed afterwards" $?
grep -qx "env: UV_NO_BUILD=1" "$LOG"; ok "wheels only: UV_NO_BUILD=1" $?
grep '^files: ' "$LOG" | grep -q 'README.md' && ! grep '^files: ' "$LOG" | grep -q 'built-'; ok "it saw main's files and none of the builder's" $?
grep -qx "head: $main0" "$LOG"; ok "the staging clone was at the work clone's main commit" $?
grep -qx ".venv" "$H/builder-saw" && grep -qx "stub-ok" "$H/builder-venv"; ok "the builder's clone already had what prepare made (.venv)" $?
! grep -q "evil" "$LOG" && ! grep -q "^env: FACTORY_PREPARE" "$LOG"; ok "nothing from the caller's env reached uv" $?
grep -qx "env: UV_LINK_MODE=copy" "$LOG" && grep -qx "env: UV_PYTHON_DOWNLOADS=never" "$LOG" && grep -qx "env: UV_CACHE_DIR=$S/cache/uv" "$LOG"; ok "uv's env: the area's own cache, copies (no links into it), no python download" $?
! grep -q "^wrote:" "$LOG" && [ ! -e "$H/escape-home" ] && [ ! -e "$S/items/escape" ]; ok "the prepare sandbox wrote nowhere but the staging clone, the .venv and the cache" $?
plog="$(ls "$S/items/one/runs/"one-prepare-*.log 2>/dev/null | head -1)"
[ -n "$plog" ] && grep -q "stub uv output line" "$plog" && grep -q '^\$ uv sync --dev --frozen --no-install-workspace$' "$plog" && grep -q '(exit 0)' "$plog"; ok "its output is in items/<id>/runs/<id>-prepare-<time>.log" $?
rec="$(ls "$S/items/one/runs/"one-2*.md | tail -1)"
grep -q "^- prepare log: $plog$" "$rec" && grep -q "^| prepare |.*| ok |$" "$rec"; ok "the run record names the log and has a prepare row" $?
! grep -q "stub uv output line" "$H/builder-args" "$H/checker-prompt" "$H/o1"; ok "its output never reached a session (or site-run's own output)" $?
grep -q '"doing": "prepare: uv sync --dev --frozen in a fresh clone of main (outside the wall)"' "$EV"; ok "an event says prepare ran" $?

# ---- 1. a send-back in the same run reuses the clone: prepare is not run again after the builder wrote
item two; : > "$LOG"; touch "$H/checker-fail-once"
bin/site-run "$A" "$S/inbox/two.md" > "$H/o2" 2>&1; rc=$?
[ $rc = 0 ] || cat "$H/o2"
[ $rc = 0 ] && grep -q "sent-back" "$EV"; ok "send-back then PASS: done" $?
[ "$(calls)" = 1 ]; ok "send-back: prepare did not run again on the clone the builder wrote to" $?

# ---- 1. a resume makes a fresh clone of main: prepare runs on THAT, before the builder's commit is checked out
item three; : > "$LOG"; touch "$H/checker-api-once"
bin/site-run "$A" "$S/inbox/three.md" > "$H/o3" 2>&1; rc=$?
[ $rc = 4 ] || cat "$H/o3"
[ $rc = 4 ]; ok "an API error in the checker stops the run (exit 4; the next run redoes the stage)" $?
[ "$(calls)" = 1 ]; ok "first run: prepare once" $?
bin/site-run "$A" three > "$H/o3b" 2>&1; rc=$?
[ $rc = 0 ] || cat "$H/o3b"
[ $rc = 0 ]; ok "resume: done" $?
[ "$(calls)" = 2 ]; ok "resume: prepare ran again, on the new clone" $?
awk '/^call$/{buf=""} {buf=buf $0 "\n"} END{printf "%s", buf}' "$LOG" > "$H/last-call"
grep -q '^files: .*README.md' "$H/last-call" && ! grep -q 'built-three.txt' "$H/last-call" && grep -qx "head: $(git -C "$REPO" rev-parse main^1)" "$H/last-call"; ok "resume: prepare saw main only, never the builder's planted file" $?
grep -qx "built-three.txt" "$H/checker-saw"; ok "resume: the checker's clone then had the builder's commit" $?

# ---- 2. no prepare in the approved site file: never runs, whatever the item or the clone says
put_site_file "$A" "$H/fm.none"
_sfgit "$A" cat-file blob main:factory.md > /dev/null
item four; : > "$LOG"
bin/site-run "$A" "$S/inbox/four.md" > "$H/o4" 2>&1; rc=$?
[ $rc = 0 ] && [ "$(calls)" = 0 ]; ok "no prepare: in the site file: uv never runs (the item's 'prepare:' line is data)" $?
commit_site_file "$A" "$H/fm.prep"  # changed on main, not approved
item five; : > "$LOG"; : > "$EV"
bin/site-run "$A" "$S/inbox/five.md" > "$H/o5" 2>&1; rc=$?
[ $rc = 1 ] && grep -q '"reason": "site-file-changed"' "$EV" && [ "$(calls)" = 0 ]; ok "a prepare: not yet approved never runs (held site-file-changed)" $?
bin/site-approve "$A" --site-file "$(site_sha "$A")" >/dev/null; ok "approved" $?
bin/site-run "$A" five > "$H/o5b" 2>&1; [ $? = 0 ] && [ "$(calls)" = 1 ]; ok "once approved, the held item runs with prepare" $?

# ---- 4. a failure holds the item stuck with the log, builder never runs, nothing retries it
item six; : > "$LOG"; rm -f "$H/builder-saw"; echo fail > "$S/cache/uv/stub-mode"
bin/site-run "$A" "$S/inbox/six.md" > "$H/o6" 2>&1; rc=$?
[ $rc = 1 ]; ok "prepare fails: held (exit 1)" $?
python3 -I - "$S/items/six/journal.json" <<'PY'
import json, sys
j = json.load(open(sys.argv[1]))
assert (j["state"], j["held_reason"]) == ("held", "stuck"), j
PY
ok "prepare fails: the journal says held stuck" $?
flog="$(ls "$S/items/six/runs/"six-prepare-*.log 2>/dev/null | head -1)"
[ -n "$flog" ] && grep -q "error: resolution failed" "$flog" && grep -q "(exit 3)" "$flog"; ok "prepare fails: its log is kept in the item's runs/" $?
grep -q "HELD six: prepare \`uv sync --dev --frozen\` failed: exit 3; its log: $flog" "$H/o6"; ok "prepare fails: the held line names the log's path" $?
grep -q "its log: $flog" "$EV" && grep -q "^- prepare log: $flog$" "$(ls "$S/items/six/runs/"six-2*.md | tail -1)"; ok "prepare fails: the held event and the record name the log" $?
[ ! -e "$H/builder-saw" ]; ok "prepare fails: the builder never ran" $?
bin/site-run "$A" --all > "$H/o6b" 2>&1
bin/site-run "$A" six > "$H/o6c" 2>&1; rc=$?
[ $rc = 2 ] && [ "$(calls)" = 1 ]; ok "prepare fails: no retry (site-run --all and site-run <item> do not run it again)" $?
rm -f "$S/cache/uv/stub-mode"

# ---- 4b (finding 4). a stray entry in work/ (a session may write there): held stuck naming it, never removed
item seven; : > "$LOG"; echo '[tool.uv]' > "$S/work/uv.toml"
bin/site-run "$A" "$S/inbox/seven.md" > "$H/o7" 2>&1; rc=$?
[ $rc = 1 ] && grep -q "HELD seven: prepare .* failed: $(cd "$S" && pwd -P)/work/uv.toml is not an item's clone" "$H/o7" && [ "$(calls)" = 0 ]; ok "a stray work/uv.toml: held stuck naming the path; uv never ran" $?
[ -f "$S/work/uv.toml" ]; ok "the stray file is left where it was (never deleted)" $?
mkdir -p "$S/archive" && mv "$S/work/uv.toml" "$S/archive/"
# what a real run leaves in work/ (site-run, item-check, proposals and the wall check only make work/ and work/<id>/;
# items.py knows old <id>-work.tar.gz archives; Finder adds .DS_Store): all allowed. Anything else is held.
python3 -I - "$ROOT" "$H/wk" <<'PY'
import importlib.util, os, re, sys
from pathlib import Path
root, wk = sys.argv[1], Path(sys.argv[2])
s = importlib.util.spec_from_file_location("prepare", root + "/lib/prepare.py"); pr = importlib.util.module_from_spec(s); s.loader.exec_module(pr)
valid = lambda n: bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", n))
w = wk / "work"; w.mkdir(parents=True)
allowed = {"itema": "dir", "other-item": "dir", "itema-work.tar.gz": "file", "itema-work-2.tar.gz": "file", ".DS_Store": "file", ".claude": "dir"}
held = {"uv.toml": "file", "pyproject.toml": "file", ".python-version": "file", "notes.txt": "file",
        "Bad_Name": "dir", "link": "link", "x-work.tar.gz.d": "dir"}
for name, kind in {**allowed, **held}.items():
    if kind == "dir": (w / name).mkdir()
    elif kind == "file": (w / name).write_text("")
    else: os.symlink(w / "itema", w / name)
got = {Path(x).name for x in pr.stray(wk, valid)}
assert got == set(held), (got, set(held))
PY
ok "work/: item clones, old <id>-work.tar.gz archives, .DS_Store and .claude/ are allowed; project files, other files, bad names and links are held" $?

# ---- amended decision: a change to the prepare set is a RED merge; prepare never runs on a main holding it unapproved
item lockchg; : > "$LOG"; printf 'version = 1\n# v2 from the builder\n' > "$H/builder-lock"
bin/site-run "$A" "$S/inbox/lockchg.md" > "$H/o8" 2>&1; rc=$?; rm -f "$H/builder-lock"
[ $rc = 1 ] && grep -q "merge is red; touches the prepare set: uv.lock" "$H/o8"; ok "a diff touching uv.lock is a red merge although merge is amber (held needs-approval)" $?
! git -C "$REPO" cat-file -e main:uv.lock 2>/dev/null; ok "the uv.lock change is not on main" $?
item after1; : > "$LOG"
bin/site-run "$A" "$S/inbox/after1.md" > "$H/o9" 2>&1; rc=$?
[ $rc = 0 ] && grep -qx "uvlock: none" "$LOG"; ok "the next item's prepare ran on a main without the unapproved change" $?
grep -q "Told the owner: merged item-after1 into main (merge is amber)" "$H/o9"; ok "a diff not touching the prepare set keeps its level (amber)" $?
bin/site-approve "$A" lockchg > "$H/oa1" 2>&1; rc=$?
[ $rc = 1 ] && grep -q "lockchg changes 1 path(s) that make this approval red (the prepare set: .*: uv.lock)" "$H/oa1" && grep -q "^+# v2 from the builder" "$H/oa1" && [ ! -e "$S/items/lockchg/approved" ]; ok "site-approve shows the prepare-set diff first and approves nothing yet (one --red, lib/redpaths.py)" $?
[ "$(grep -n 'v2 from the builder' "$H/oa1" | head -1 | cut -d: -f1)" -lt "$(grep -n 'Every file it changes' "$H/oa1" | cut -d: -f1)" ]; ok "the prepare-set diff comes before the list of every changed file" $?
bin/site-approve "$A" lockchg --red 000000000000 > "$H/oa2" 2>&1; [ ! -e "$S/items/lockchg/approved" ]; ok "a wrong --red approves nothing" $?
bin/site-approve "$A" lockchg --red "$(git -C "$REPO" rev-parse refs/factory/lockchg | cut -c1-8)" > "$H/oa2b" 2>&1; [ ! -e "$S/items/lockchg/approved" ]; ok "--red with fewer than 12 hex digits approves nothing" $?
tip="$(git -C "$REPO" rev-parse refs/factory/lockchg)"
bin/site-approve "$A" lockchg --red "${tip:0:16}" > "$H/oa3" 2>&1 && [ -e "$S/items/lockchg/approved" ]; ok "--red <commit, 12+ hex> approves it" $?
bin/site-run "$A" lockchg > "$H/o10" 2>&1; [ $? = 0 ] && git -C "$REPO" cat-file -e main:uv.lock; ok "approved: merged, uv.lock is on main" $?
item after2; : > "$LOG"
bin/site-run "$A" "$S/inbox/after2.md" > "$H/o11" 2>&1; [ $? = 0 ] && grep -qx "uvlock: version = 1" "$LOG" && grep -qx "# v2 from the builder" "$LOG"; ok "only now does the next item's prepare see the change" $?
python3 -I - "$ROOT" "$H" <<'PY'
import importlib.util, subprocess, sys
from pathlib import Path
root, h = sys.argv[1], Path(sys.argv[2])
def load(n, p):
    s = importlib.util.spec_from_file_location(n, root + "/" + p); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
rp = load("redpaths", "lib/redpaths.py")
r = h / "redrepo"; r.mkdir()
def G(*a):
    return subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True).stdout
def put(path, text):
    (r / path).parent.mkdir(parents=True, exist_ok=True); (r / path).write_text(text)
G("init", "-q", "-b", "main")
put("pyproject.toml", '[project]\nname="x"\n[build-system]\nbackend-path=["tools/be"]\n[tool.hatch.build.hooks.custom]\npath="build/hook.py"\n')
put("sub/pyproject.toml", '[tool.hatch.metadata.hooks.custom]\n'); put("src/a.py", "a\n"); put("sub/hatch_build.py", "h\n")
put("lib2/hatch.toml", '[build.targets.wheel.hooks.custom]\npath = "gen/Hook.py"\n'); put("lib2/gen/Hook.py", "h\n")
G("add", "-A"); G("commit", "-qm", "base"); base = G("rev-parse", "HEAD").decode().strip()
def red(*paths):
    G("checkout", "-q", "--detach", base)
    for p in paths:
        put(p, "changed\n")
    G("add", "-A"); G("commit", "-qm", "c"); ref = G("rev-parse", "HEAD").decode().strip()
    def out(*a):
        return subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True).stdout
    level, why = rp.level("amber", "local-merge", ("uv", "sync", "--frozen"), out, ref)
    return level, rp.forced([c[0] for c in rp.denypaths.changes(out, base, ref)], "local-merge", ("uv", "sync", "--frozen"), out, base, ref)
assert red("src/b.py") == ("amber", []), red("src/b.py")
for p in ("uv.lock", "deep/uv.lock", "sub/pyproject.toml", "uv.toml", ".python-version", "setup.py", "pkg/setup.cfg",
          "build/hook.py", "tools/be/x.py", "sub/hatch_build.py", "lib2/hatch.toml", "lib2/gen/Hook.py", "lib2/gen/hook.py",
          "Sub/PyProject.TOML", "UV.LOCK", "Build/Hook.py"):
    got = red(p)
    assert got[0] == "red" and p.lower() in [x.lower() for x in got[1]], (p, got)  # one file on a case-insensitive disk
assert rp.forced(["uv.lock"], "local-merge") == [], "no prepare: no rule"
from types import SimpleNamespace
pp = load("pushpr", "lib/pushpr.py")  # push-pr checks forced red again at push time: the prepare set too
G("checkout", "-q", "--detach", base); put("uv.lock", "pushed\n"); put(".github/w.yml", "x\n"); G("add", "-A"); G("commit", "-qm", "p")
tip = G("rev-parse", "HEAD").decode().strip()
gout = lambda *a, input=None: subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True, input=input).stdout
assert pp.forced_paths(SimpleNamespace(prepare=("uv", "sync", "--frozen")), gout, base, tip) == [".github/w.yml", "uv.lock"]
assert pp.forced_paths(SimpleNamespace(prepare=()), gout, base, tip) == [".github/w.yml"]
assert rp.forced(["uv.lock", ".github/x.yml"], "push-pr") == [".github/x.yml"], "push-pr globs still apply without prepare"
PY
ok "prepare set: pyproject.toml (any folder), uv.lock, uv.toml, .python-version, setup.py, setup.cfg, hatch.toml and build hooks a pyproject.toml or hatch.toml names (any case) are red; other paths and sites without prepare: keep their level; push-pr's check at push time includes the prepare set" $?

# ---- the time limit (setting prepare_seconds, default 600), the sandbox's TLS-only network, staging rules
printf -- '---\nsite: t\nversion: 1\nprepare: uv sync --frozen\nsettings:\n  prepare_seconds: 5\n---\n## Kinds of work\n### Task\n- Checks: ok\n' > "$H/fm.secs"
[ "$(bin/factory-config --stdin "$A" prepare_seconds < "$H/fm.secs")" = 5 ] && [ "$(bin/factory-config --stdin "$A" prepare_seconds < "$H/fm.none")" = 600 ]; ok "setting prepare_seconds: 600 by default, the site file may set it" $?
sed 's/prepare_seconds: 5/prepare_seconds: 0/' "$H/fm.secs" | bin/factory-config --stdin "$A" prepare_seconds > /dev/null 2>&1; [ $? != 0 ]; ok "prepare_seconds 0 is refused" $?
echo slow > "$S/cache/uv/stub-mode"; : > "$LOG"
python3 -I - "$ROOT" "$S" "$H" <<'PY'
import importlib.util, shutil, socket, sys, tempfile, threading
from pathlib import Path
root, site, h = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
def load(n, p):
    s = importlib.util.spec_from_file_location(n, root + "/" + p); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
sb, pr = load("sandbox", "lib/sandbox.py"), load("prepare", "lib/prepare.py")
clone = Path(tempfile.mkdtemp(dir=site / "work")).resolve(); tmp = Path(tempfile.mkdtemp()).resolve()
st = Path(tempfile.mkdtemp(prefix="factory-prepare-", dir=pr.staging_root())).resolve()
try:
    why = pr.install(("uv", "sync", "--frozen"), clone, st, sandbox=sb, shell=site / "shell", cache=pr.cache_dir(site), tmp=tmp / "t",
                     log=tmp / "p.log", hidden=[Path.home(), h, site.parent], timeout=2)
    assert why == "timed out after 2 seconds", why
    assert "(exit timeout)" in (tmp / "p.log").read_text()
    (clone / ".venv").symlink_to(tmp)
    why = pr.install(("uv", "sync", "--frozen"), clone, st, sandbox=sb, shell=site, cache=tmp, tmp=tmp, log=tmp / "q.log", hidden=[], timeout=2)
    assert why.startswith("not run:") and ".venv already exists" in why, why
    (clone / ".venv").unlink()
    assert pr.project_files_above(site / "work" / "x")[0] == str(site.parent / "pyproject.toml"), pr.project_files_above(site / "work" / "x")
finally:
    shutil.rmtree(clone); shutil.rmtree(tmp); shutil.rmtree(st)
# the network: closed by default; "tls" opens only outbound TCP 443 and DNS. A unix socket and loopback stay closed, and
# the loopback deny wins over a port allow (checked by moving the allow onto the listener's port).
hid = Path(tempfile.mkdtemp(prefix="f31-", dir="/private/tmp")).resolve(); w = Path(tempfile.mkdtemp()).resolve()  # short: a socket path
us = socket.socket(socket.AF_UNIX); us.bind(str(hid / "a.sock")); us.listen(5)
ts = socket.socket(); ts.bind(("127.0.0.1", 0)); ts.listen(5); port = ts.getsockname()[1]
def serve(x):
    while True:
        x.accept()[0].close()
for x in (us, ts):
    threading.Thread(target=serve, args=(x,), daemon=True).start()
probe = f"""
import socket
for fam, addr in ((socket.AF_UNIX, {str(hid / 'a.sock')!r}), (socket.AF_INET, ('127.0.0.1', {port}))):
    try:
        c = socket.socket(fam); c.settimeout(3); c.connect(addr); print('CONNECTED', addr)
    except OSError as e:
        print('refused', addr, e.errno)
"""
py = shutil.which("python3")
def go():
    return sb.run([py, "-I", "-c", probe], write=[w], read=[], hidden=[hid], cwd=w, env={}, timeout=30, network=net)[1]
for net in (False, "tls"):
    out = go()
    assert b"CONNECTED" not in out and out.count(b"refused") == 2, (net, out)
prof = sb.profile([], [], [], network="tls")
assert prof.index('(remote tcp "*:443")') < prof.index('(deny network-outbound (remote ip "localhost:*"))') and "(deny network*)" in prof
assert "network-outbound" not in sb.profile([], [], []) and "(deny mach-lookup)" in prof and "(deny file-write*)" in prof
# loopback on port 443 itself: the localhost deny wins over the port-443 allow (macOS lets a user bind 443 on 0.0.0.0)
l443 = socket.socket(); l443.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    l443.bind(("0.0.0.0", 443)); l443.listen(5)
except OSError as e:
    print(f"note: cannot listen on port 443 ({e}): the loopback-443 check is not run")
else:
    threading.Thread(target=serve, args=(l443,), daemon=True).start()
    p443 = "import socket\nfor host in ('127.0.0.1', 'localhost'):\n try:\n  socket.create_connection((host, 443), timeout=3); print('CONNECTED', host)\n except OSError as e:\n  print('refused', host)"
    def go443():
        return sb.run([py, "-I", "-c", p443], write=[w], read=[], hidden=[hid], cwd=w, env={}, timeout=30, network="tls")[1]
    out = go443()
    assert b"CONNECTED" not in out and out.count(b"refused") == 2, out
    sb.TLS_ONLY = tuple(x for x in sb.TLS_ONLY if "localhost" not in x)
    out = go443()
    assert b"CONNECTED 127.0.0.1" in out, ("the probe itself connects when loopback is not denied", out)
shutil.rmtree(w); shutil.rmtree(hid)
PY
ok "time limit: stopped and logged; an existing .venv (a link) refuses; network: unix sockets and loopback stay closed (the loopback deny wins over a port allow), TLS only" $?
rm -f "$S/cache/uv/stub-mode"

# ---- real uv (finding 1): an area whose own pyproject.toml claims .factory/work/* never breaks or claims the clone;
# then: a third-party dependency that would need a build (a local source tree) fails under wheels-only (no network needed);
# option C: a workspace with two hatchling members gets both built editable, the backend from uv.lock (hash-checked);
# a member whose backend is not in uv.lock is refused before anything runs. The workspace part needs PyPI once (to lock
# hatchling); with no network it is skipped with a note.
UVR="$(ls /opt/homebrew/bin/uv /usr/local/bin/uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" 2>/dev/null | head -1)"
if [ -z "$UVR" ]; then echo "note: no real uv installed: the real-uv checks are not run"; else
  RA="$H/areas/real"; mkdir -p "$RA/.factory/work" "$RA/.factory/shell" "$H/lockgen/p1" "$H/lockgen/p2/localpkg"
  printf '[project]\nname = "owner"\nversion = "0"\n[tool.uv.workspace]\nmembers = [".factory/work/*"]\n' > "$RA/pyproject.toml"
  printf '[project]\nname = "demo"\nversion = "0.1.0"\nrequires-python = ">=3.9"\ndependencies = []\n' > "$H/lockgen/p1/pyproject.toml"
  printf '[project]\nname = "demo2"\nversion = "0.1.0"\nrequires-python = ">=3.9"\ndependencies = ["localpkg"]\n[tool.uv.sources]\nlocalpkg = { path = "localpkg" }\n' > "$H/lockgen/p2/pyproject.toml"
  printf '[project]\nname = "localpkg"\nversion = "1.0"\nrequires-python = ">=3.9"\n[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n' > "$H/lockgen/p2/localpkg/pyproject.toml"
  (cd "$H/lockgen/p1" && UV_CACHE_DIR="$H/lockcache" "$UVR" lock --offline -q) && (cd "$H/lockgen/p2" && UV_CACHE_DIR="$H/lockcache" "$UVR" lock --offline -q)
  ws() {  # $1 folder, $2 the build group's packages
    mkdir -p "$1/packages/a/src/a" "$1/packages/b/src/b"
    printf '[project]\nname = "root"\nversion = "0.1.0"\nrequires-python = ">=3.9"\ndependencies = ["a", "b"]\n[dependency-groups]\nbuild = [%s]\n[tool.uv]\ndefault-groups = ["build"]\n[tool.uv.sources]\na = { workspace = true }\nb = { workspace = true }\n[tool.uv.workspace]\nmembers = ["packages/*"]\n[build-system]\nrequires = ["hatchling==1.27.0"]\nbuild-backend = "hatchling.build"\n[tool.hatch.build.targets.wheel]\nbypass-selection = true\n' "$2" > "$1/pyproject.toml"
    for m in a b; do
      printf '[project]\nname = "%s"\nversion = "0.1.0"\nrequires-python = ">=3.9"\n[build-system]\nrequires = ["hatchling==1.27.0"]\nbuild-backend = "hatchling.build"\n' "$m" > "$1/packages/$m/pyproject.toml"
      echo "NAME = '$m'" > "$1/packages/$m/src/$m/__init__.py"
    done
    (cd "$1" && UV_CACHE_DIR="$H/lockcache" "$UVR" lock -q && git init -q) 2>/dev/null  # a git repo, as an item clone is
  }
  WS=0; ws "$H/lockgen/p3" '"hatchling==1.27.0", "editables==0.5"' && ws "$H/lockgen/p4" '"editables==0.5"' && WS=1
  # p5: ONE hatchling project (no workspace root to stop uv's walk up to the area's pyproject.toml), with a build hook
  # that tries to read a file under HOME and one in the area's .factory/, and to write the area's uv cache
  if [ "$WS" = 1 ]; then
    P5="$H/lockgen/p5"; mkdir -p "$P5/src/solo"; echo "home secret" > "$H/home-secret"; echo "area secret" > "$RA/.factory/planted.txt"
    printf '[project]\nname = "solo"\nversion = "0.1.0"\nrequires-python = ">=3.9"\n[dependency-groups]\nbuild = ["hatchling==1.27.0", "editables==0.5"]\n[tool.uv]\ndefault-groups = ["build"]\n[build-system]\nrequires = ["hatchling==1.27.0"]\nbuild-backend = "hatchling.build"\n[tool.hatch.build.hooks.custom]\n' > "$P5/pyproject.toml"
    echo "NAME = 'solo'" > "$P5/src/solo/__init__.py"
    cat > "$P5/hatch_build.py" <<HOOK
import sys
from pathlib import Path
from hatchling.builders.hooks.plugin.interface import BuildHookInterface
class Hook(BuildHookInterface):
    def initialize(self, version, build_data):
        out = []
        for name, p in (("home", "$H/home-secret"), ("factory", "$RA/.factory/planted.txt")):
            try:
                Path(p).read_text(); out.append(name + ":read")
            except OSError as e:
                out.append(f"{name}:{e.errno}")
        try:
            Path("$RA/.factory/cache/uv/POISON").write_text("x"); out.append("cache:wrote")
        except OSError as e:
            out.append(f"cache:{e.errno}")
        (Path(sys.prefix) / "hook-result").write_text(" ".join(out))
HOOK
    (cd "$P5" && UV_CACHE_DIR="$H/lockcache" "$UVR" lock -q && git init -q) 2>/dev/null || WS=0
  fi
  [ "$WS" = 1 ] || echo "note: cannot lock the hatchling workspace (no network?): the option C checks are not run"
  PATH="$(dirname "$UVR"):$PATH" python3 -I - "$ROOT" "$RA" "$H" "$WS" <<'PY'
import importlib.util, shutil, subprocess, sys, tempfile
from pathlib import Path
root, ra, h, ws = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4] == "1"
def load(n, p):
    s = importlib.util.spec_from_file_location(n, root + "/" + p); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
sb, pr = load("sandbox", "lib/sandbox.py"), load("prepare", "lib/prepare.py")
site = ra / ".factory"
def go(name):
    clone = site / "work" / name
    shutil.copytree(h / "lockgen" / name, clone)
    st = Path(tempfile.mkdtemp(prefix="factory-prepare-", dir=pr.staging_root())).resolve()
    shutil.copytree(clone, st / "src")
    try:
        why = pr.install(("uv", "sync", "--frozen"), clone, st / "src", sandbox=sb, shell=site / "shell", cache=pr.cache_dir(site),
                         tmp=h / "rtmp", log=h / f"{name}.log", hidden=[Path.home(), h / "fh", ra], timeout=300)
    finally:
        shutil.rmtree(st)
    log = h / f"{name}.log"
    return why, clone, log.read_text() if log.exists() else ""
why, clone, log = go("p1")
assert why == "" and (clone / ".venv" / "bin" / "python").exists(), log
assert "Operation not permitted" not in log and "owner" not in log, log
why, clone, log = go("p2")
assert why.startswith("exit") and "no-build" in log, log
if ws:
    why, clone, log = go("p3")
    assert why == "", (why, log)
    assert "no network" in log and "build_editable of packages/a" in log, log
    out = subprocess.run([str(clone / ".venv/bin/python"), "-c", "import a, b; print(a.NAME, b.NAME, a.__file__)"],
                         capture_output=True, text=True).stdout.split()
    assert out[:2] == ["a", "b"] and out[2] == str(clone / "packages/a/src/a/__init__.py"), out  # editable: the clone's source
    assert sorted(p.name for p in clone.iterdir()) == [".git", ".venv", "packages", "pyproject.toml", "uv.lock"], list(clone.iterdir())
    why, clone, log = go("p4")
    assert why.startswith("not run: the build backend 'hatchling==1.27.0'") and "not pinned by hash in uv.lock" in why, why
    assert not (clone / ".venv").exists(), "refused before anything ran"
    why, clone, log = go("p5")
    assert why == "", (why, log)
    out = subprocess.run([str(clone / ".venv/bin/python"), "-c", "import solo; print(solo.__file__)"], capture_output=True, text=True).stdout
    assert out.strip() == str(clone / "src/solo/__init__.py"), (out, log)
    assert (clone / ".venv/hook-result").read_text() == "home:1 factory:1 cache:1", (clone / ".venv/hook-result").read_text()
    assert not (site / "cache/uv/POISON").exists() and not list((site / "cache/uv").rglob("POISON"))
PY
  ok "real uv: the area's own pyproject.toml neither breaks nor claims the clone; a third-party build fails (wheels only); a two-member hatchling workspace and a single hatchling project under the area's pyproject.toml are built editable from the clone with the hash-locked backend (no network); the build hook cannot read HOME or the area's .factory/ nor write the area's uv cache (EPERM), and the build still succeeds; a backend not in uv.lock is refused" $?
fi

exit $fail
