# How it works

An animated version of this page is in [explainer/](explainer/) (open `index.html` through `python3 -m http.server`). It is built from `core/ontology.yaml`; after changing the ontology rebuild it with `python3 -I docs/explainer/build.py`.
One item (a markdown file) goes in. A merge into the site's main, or a branch in your own repo, plus a run record come out. The builder never decides it's done: a separate checker does, and only the `site-run` script finishes.

## One run

```mermaid
sequenceDiagram
  actor You
  participant Run as site-run script
  participant Builder as Builder agent
  participant Checker as Checker agent
  participant Repo as Trusted repo

  You->>Run: item file in inbox/, then site-run test
  Run->>Run: recipe-check and static wall rows
  Run->>Builder: item check, then the item + recipe (in a throwaway clone)
  Builder-->>Run: its commits, as a bundle file
  Run->>Repo: fetch them as refs/factory/item
  Run->>Run: deny paths on the real diff (a touched one is a SEND BACK)
  Run->>Checker: item + diff + the kind's Checks + the area's conventions (fresh session)
  Checker-->>Run: PASS or SEND BACK, with reasons
  alt PASS
    Run->>Run: keeps-working commands, approval level
    Run->>Repo: local merge, or export as branch factory/item
  else SEND BACK
    Run->>Builder: reasons, try again (at most send_backs times)
  end
  Run-->>You: run record (.md for you, .json for the factory)
```

Terms: a **throwaway clone** is a fresh copy of the repo the builder works in, deleted after. The **trusted repo** is the site's own bare copy (no working files) that only the factory writes to. A **bundle** is one file holding a set of git commits.

## Stages

An item's stage is the stage of its newest event. The full list, with held reasons, is in [events](events.md) (checked against `core/ontology.yaml` by a test).

```mermaid
flowchart LR
  queued --> checking-item --> building --> checking-work --> done
  checking-work -- "SEND BACK" --> sent-back --> building
  checking-item -- "questions" --> held
  checking-work -- "limit, approval, stuck, usage limit, login" --> held
  held -- "a person clears it" --> queued
```

An area may add its own stages after `building` or `checking-work` (`## Stages` in `factory.md`, [site recipe](site-recipe.md#stages)); they show under the core stage they refine. The core stages, their order and their gates stay: nothing can be removed, renamed, skipped or reordered.

## Finishing

| The site has | PASS leads to | Level | A person must |
| --- | --- | --- | --- |
| no `source:` | A local no-ff merge into the site's own main (compare-and-swap, in the bare repo) | `merge` amber: done, and told to the person in the record | nothing |
| `source:` (your own repo) | Held `needs-approval`; after approval, branch `factory/<item>` appears in your repo | `export` red | run `site-approve <area> <item>`, then `site-run <area> <item>`; you merge the branch yourself (see the note below) |
| `finish: push-pr` (a git area with an `origin`) | Held `needs-approval`; after approval: the public-repo scan, then the branch pushed to `origin` and a pull request opened; held `pr-open` | `push` red | run `site-approve <area> <item>`, then `site-run <area> <item>`; merge the pull request on GitHub (push-pr); any later `site-run` marks it done |

push-pr (`lib/pushpr.py`, `lib/scan.py`; [finish/push-pr](../finish/push-pr/README.md)) runs only in `site-run` on your machine, outside the wall, with your own git and `gh` login; no session ever pushes. Before anything is pushed: the push URL of `origin` (`git remote get-url --push origin`, so `pushurl` and `insteadOf` count) must be a github.com repository with no user name or token in it, `gh auth status` must pass and `gh repo view` must find the repository (its default branch is the pull request's base), and the trusted main must not hold commits that origin's default branch lacks (your own unpushed or local commits, which would go public with the branch). Any of these fails: held `stuck`, nothing pushed, and the approval still holds: fix it, then `site-run <area> <item>`. In order: (1) the public-repo scan of every commit that would be pushed (`git rev-list` of the tip not reachable from origin's branches and tags; each commit's metadata, file names and patch read by separate git calls, so no byte in a message or a file can hide what follows; anything it cannot read holds `stuck`): each added line and new file name (empty files too), each commit message, author and committer, and the pull request's title and body: absolute home paths (a name under `/Users` or `/home`, your own home as `~` expands), secret-shaped strings (tokens, keys, webhook URLs, private key blocks, a password in a URL) and the words under `scan_deny:` in `factory.md`. A secret added in one commit and removed in the next is still found. Any finding holds the item `scan-finding` with the `file:line` list (the matched text is never printed) and nothing is pushed. `site-approve <area> <item> --scan` shows the list; `--scan <sha>` (red) waives exactly those findings for that commit (the waiver names the hash of the full list; a list too long to show cannot be waived) (recorded in the run record and as an event); any other commit is scanned again and held. Or `site-drop`. (2) The checked commit is pushed from the trusted repo to that push URL only, as the branch from the `branch:` setting (default `factory/{id}-{slug}`; it must start with a plain folder like `factory/`; `{issue}` comes from the item's `Issue: #N` line, an item without one gets the default, and a name another item already has gets `-<id>` added). Never main, never another remote, never a force push, no hooks. (3) `gh pr create --repo <owner/name> --base <default branch>` (push-pr) opens the pull request: the item title (with the conventional prefix of the builder's first commit, like `docs:`, if it has one), `(#N)` added and `Closes #N` in the body when there is an issue. An open pull request for the branch is reused only if it is in the same repository (not a fork) and its head is the pushed commit. If the push worked but no pull request opens, the item is held `stuck` naming the branch; `site-run <area> <item>` tries again. The item is held `pr-open` and its journal keeps the address (`pr_url`). Every later `site-run` (and each `--all` pass) reads the state with `gh pr view <url>` for items held `pr-open`: merged is done (the person clone retired as after a merge), closed without a merge is held `pr-closed` (reopen it and `site-run <area> <item>` holds it `pr-open` again), and a head that is no longer the pushed commit (or a fork) is held `stuck`, never done. The push always waits for `site-approve`, whatever the levels (a recipe cannot set `push` below red, and the finish step does not read the levels). The approval says that pushing runs the repo's CI with the repo's secrets and lists the workflows on main whose `on:` names push or pull_request. A change to `.github/**` (and, when the site file has `prepare:`, to the prepare set) makes the approval red whatever the level (`lib/redpaths.py`): `site-approve` shows that part of the diff first and approves only with `--red <sha>`, which writes `red approved: <sha>` into the approval file; `site-run` checks that line again before the push, so an approval written any other way never pushes `.github/**` (`lib/redpaths.py`). Before each new item the trusted main is fast-forwarded from the area's own main (a warning if it cannot be). `site-run` refuses (exit 2) a push-pr area whose repo has no `origin`.

Export only adds branch `factory/<item>` to your repo: no push, and your main and working files are untouched. Read the branch before you merge it. If your repo runs hooks from its own files (husky, for example), merging runs code the builder wrote.

A role may be a person instead of an agent (`settings:` `roles.builder`, `roles.checker`, `roles.merger`): a person checker holds the item `needs-review` until `site-verdict <area> <item> pass|send-back "<why>"`; a person builder holds it `needs-person` until they commit in their own clone `.factory/person/<item>` (outside every session's reach, unlike `work/`) and run `site-run`; a person merger makes merge red. The person's commits pass the same bundle check as an agent's, and a person's send-back reaches the builder as data, like a checker's. With an area's own stages the order stays building, its stages, checking-work, its stages: a person builder's commit goes through the stages after building, and the stages after checking-work wait for the checker's PASS, an agent's or a person's. An agent stage is a session like the checker's (the same result reader, plugin check and proposals).

A recipe may raise a level (a green/amber/red action) but never lower the core's. Red holds the item until `site-approve`; the approval file names the exact commit the checker passed, and is refused if that commit moved.

## The guards

| Guard | What it does |
| --- | --- |
| Ref guard | `site-run` records every git ref before the builder runs and holds the item `stuck` if anything but its own branch changed |
| Session result | One reader (lib/claude_result.py), fail closed: a usage limit holds `usage-limit` until the reset, no login holds `needs-login`, any other failed turn (an API error, an outage) stops the run (exit 4; the next run redoes the stage, a third start holds `stuck`), an empty result holds `stuck`. Never a pass |
| Deny paths | After every builder turn, `site-run` reads the change itself (`git diff --raw --no-renames` in the trusted repo, from the merge base of main to `refs/factory/<item>`) and checks every path against the core floor (`factory.md`, `.factory`, `.gitmodules`, `.gitattributes`, `**/.gitattributes`) plus the area's `## Deny paths` (`lib/denypaths.py`). A touched path, a rename into or out of one, a submodule change (never hidden), or a changed symlink that points into one (or whose target can't be told, or is not an exact entry on the branch) is a SEND BACK listing the paths as fixed text. A change it can't read holds the item `stuck`, never passes. It runs again right before the finish (also after an approval): a change the deny paths now deny is held `stuck`, never merged. A second layer: the builder's session gets `Edit`/`Write` deny rules for the same globs in its clone |
| Keeps-working | `keeps_working:` commands run after every builder turn, in a fresh checkout, inside a sandbox, no network. Any failure is a SEND BACK |
| Prepare | The site file's `prepare:` (a frozen `uv sync`: wheels only for third-party packages; the repo's own packages built with a hash-pinned backend) runs only for a fresh clone of the trusted main, before any session; a change to what it reads is a red merge; see [Prepare](#prepare) |
| Send-backs | At most `send_backs` (1 to 4, default 2). Then held `sent-back-limit` |
| Agent text is data | Anything an agent writes is never state. The factory keeps state in a JSON file beside each run record; every decision reads that |
| One parser per file | `factory.md`, items and the JSON files each have one reader in `lib/`; no script reads the raw text for a decision |

## The wall around a site

```mermaid
flowchart LR
  subgraph test["Area: test, state in test/.factory"]
    cfg["Own Claude config folder<br/>login, settings, history"]
    clone["Work in a throwaway clone<br/>trusted repo never writable"]
    sb["Sandbox on every git command<br/>and keeps-working run"]
    env["Allowlisted env<br/>no tokens or keys"]
    deny["Path-scoped tools<br/>reads outside the work folder blocked"]
  end
  test -. "can't see" .-x other["Any other site, or your ~/.claude"]
```

The wall needs no list of areas: a session's sandbox denies every root an area can be under (`/Users`,
`/Volumes`, `/private`, `/opt`, `/home`, `/srv`, `/mnt`) and re-opens only its own area's `work/` and `shell/`, the
area's plugin copy, the Bash tool's scratch folder and the system folders tools read. A sibling area, an outer area
holding this one, and the area's own login, alert hook and trusted repo stay unreadable. A session writes only to
`work/`, `shell/tmp` (its temp folder) and the scratch folder: `shell/` is the area's zsh folder (ZDOTDIR), and its
`.zshrc` and `.zshenv` are read-only files written by `site-new`, so a builder cannot plant a start file that runs in
the checker's session. The per-user temp folder (`getconf DARWIN_USER_TEMP_DIR`) is shared by every area and the
sandbox lets every command write there by default, so `denyWrite` closes it (sessions use `shell/tmp`; `site-run`
itself runs outside the sandbox and keeps using it); every area's sessions may still read it. The Bash tool's scratch
folder `/private/tmp/claude-<uid>` is re-opened to every area, and the sandbox's default write folders `/tmp/claude`
and `~/.npm/_logs` are open to every area, so `site-new` and `site-run` refuse an area inside any of them or inside the
per-user temp folder or the folder above it (`T/`'s parent, which also holds the per-user cache), an area inside
another area's `.factory/`, and an area outside the denied roots.

Every write grant counts (one write model): `sandbox.filesystem.allowWrite`, `permissions.additionalDirectories`
(also a sandbox write grant) and the paths of `Edit(...)`/`Write(...)` allow rules, in the settings or in a role's
`--allowedTools`, minus `sandbox.filesystem.denyWrite`. `site-check-wall` judges the settings by all of them, and any
setting it cannot read counts as open. A grant matches however it is spelled (`/tmp` or `/private/tmp`, `/var` or
`/private/var`, `..`, upper or lower case). A deny counts only as the sandbox honours it: on the path's real path,
spelled as the entry is (a deny on `/tmp/x` or on a link does not block `/private/tmp/x` or the link's target; case is
folded only on a volume proven case-insensitive, else the path counts as open), so `site-new` writes each deny both
as given and as its real path. A role's `--allowedTools` is split only outside parentheses (a path may hold a comma
or a space), and an `Edit`/`Write`/`NotebookEdit` rule that does not parse whole is `OPEN`. A read grant
may re-open only what the wall reads; a write grant (`allowWrite`, `additionalDirectories`, an `Edit`/`Write` allow
rule) only what the wall writes, so a write grant on `/opt/homebrew` or the area's `gitconfig` is `OPEN`.

Each area has its own pinned plugin copy, `<area>/.factory/plugin/`: `factory-install --area <area>` copies
the machine-wide install there and writes `plugin.lock` (version, commit, tree hash). The area's sessions load that
copy (`--plugin-dir`) and read it; none can write it: it is in no grant, it is in `denyWrite` with the zsh start files,
and `Edit`/`Write` deny rules name it. The row "Installed plugin: write" checks this. Before every real run and every
session, `site-run` hashes the copy again: a missing copy, a missing lock or another tree (changed by hand, or an
update that did not finish) refuses with exit 2 and the command to fix it. Updating the copy is red: the command shows
the version change and changes nothing until the owner types the new tree hash
([how-to](how-to/update-the-plugin.md)). The floors live in the plugin (`core/ontology.yaml`), so in the copy: the
stricter of the running code's and the copy's applies, and `recipe-check`, `site-approve` and `site-run` all use them.
`site-new` takes the machine-wide install out of an older area's `allowRead` and `additionalDirectories`.

Known gaps, for a later live wall check (not built yet): Claude Code re-opens the real `~/.gitconfig` and the
session's temp folder under the read block, whatever `denyRead` says. The static rows cannot see this; the live
check must test both (a read of `~/.gitconfig`, and of another area's files placed in the per-user temp folder).
It must also try writes to `$(getconf DARWIN_USER_CACHE_DIR)` and to the parent of the per-user temp folder (the
folder above `T/`), which the static rows do not judge.

`site-check-wall <area>` tests it; each row says `blocked` or `OPEN`. The wall stops mistakes and was proven against a real builder that tried to get round it ([proof](proof-milestone-1.md)). Running each area as its own Mac user would be stronger; that is not built.

## The parts

| Part | Where | Does | Never does |
| --- | --- | --- | --- |
| `site-run` | `bin/` | Moves a run along, finishes it, writes the record | Change code |
| Builder agent | `agents/builder.md` | Builds and commits in the clone (its commit messages are kept as they are) | Merge, push, or judge its own work |
| Checker agent | `agents/checker.md` | Reads the item and the diff, says PASS or SEND BACK | Edit anything |
| Work-item skill | `skills/work-item/SKILL.md` | The steps every builder follows | Change per site |
| Core | `core/ontology.yaml` | Words, stages, held reasons, levels, actions, floors (in each area's plugin copy too) | Get loosened by a recipe |

## Environment

These are the only variables of its own the installed commands read (besides the usual `PATH`, `HOME`, `USER`,
`TMPDIR`). None is a test switch: there is no fake builder, checker or item
check inside them. The tests put a stand-in `claude` in front of them instead (`tests/stub_claude.py`,
compiled into a binary by `tests/make-stub-claude.sh` and named by `FACTORY_CLAUDE`), so a test run goes through the
same session code a real run does.

| Variable | Read by | Why |
| --- | --- | --- |
| `AGENT_FACTORY_HOME` | every command | Where the factory home is (default `~/.agent-factory`); the only factory variable a session gets |
| `FACTORY_CLAUDE` | `site-run`, `item-check`, `site-check-wall`, the friction drafts | The real `claude` binary, when the first `claude` on PATH is a wrapper script (a terminal's hook shim). Trusted like `PATH` (only you set it), never passed to a session; a script is refused by the wall check's "claude binary pinned" row |
| `FACTORY_PORT` | `factory-dashboard` | The dashboard's port (`--port` wins) |
| `CLAUDE_CONFIG_DIR` | `site-verdict` | Refuses to run inside the area's own sessions (a verdict is a person's) |
| `FACTORY_SITE` | the wall check's probes only | Set by `site-new` in the area's own `.zshrc` (the area's name); no command of yours reads it |

## Prepare
The wall has no network, so a repo whose checks need packages (`uv run pytest`) can't install them inside it. The
site file's optional `prepare:` (decision 2026-12-18, amended 2026-12-19) is one frozen lock-file install that
`site-run` runs outside the wall (lib/prepare.py) for each new item clone (`<area>/.factory/work/<id>`), right after
`git clone -b main` and before the item's commits are fetched or checked out and before any session.

| Guard rail | How |
| --- | --- |
| Fresh clone of main only | Called only from the clone step, on the sessions' clone. Right before it runs, the clone's HEAD must be a commit of the trusted main, `git status --ignored` must be empty and there must be no `.venv`, else the item is held `stuck`. A send-back in the same run reuses the clone (no second prepare); a resume makes a new clone of main, and prepare runs for that one, never for a clone a session wrote to |
| Only from the approved site file | The argv comes from `factory.md` on the trusted main, read once and hash-checked against the approval (lib/recipe.py `prepare_argv`). Never from the item, the clone's files or the environment. `uv` is the first one on the factory's own PATH (trusted like PATH and `FACTORY_CLAUDE`) |
| Frozen lock-file installs; only the repo's own packages are built | `uv sync` with `--frozen` or `--locked` and a fixed list of flags; plain words only (no shell, path, index or `--upgrade`); anything else is refused by `recipe-check`. `--no-install-workspace` is always added and `UV_NO_BUILD=1` is set: no third-party package is built. A dependency that has only an sdist, or is a local source tree that is not a workspace member, fails: held `stuck` with the log. The repo's own packages (every package `uv.lock` installs editable: the project and its workspace members) are then built editable by a second step with NO network: each package's own PEP 660 hook (`build_editable`) runs with the venv's python in its folder of the clone, so the build backend is the one already in `.venv`, installed from `uv.lock` with its sha256 checked, and nothing walks up to the area's own `pyproject.toml`; uv then installs the wheels and they are marked as editable installs of the clone (PEP 610). `uv sync`/`uv run` in the clone would rebuild them (no network inside the wall), so checks run `uv run --no-sync ...` or `.venv/bin/...`. So each member's `build-system.requires` (setuptools when it has none; hatchling also needs `editables`) must be in `uv.lock` from an index with a hash for every file, e.g. a `build` dependency group the prepare command installs; if not, prepare refuses before anything runs (held `stuck`). Third-party sdists stay refused (decision amended 2026-12-19, option C). npm and pip are not supported (uv only) |
| A failure holds `stuck` | Exit code or the time limit (setting `prepare_seconds`, default 600): held `stuck`, the log's path in the held line, event and record; the builder never starts. Nothing retries it: a person reads the log, fixes the repo or `factory.md`, and puts the item in again |
| Nothing above the project | uv looks for a workspace root in every folder above the project, and above `work/<id>` is the area, whose own `pyproject.toml` is your working tree: it must not claim or break the clone. So uv runs in a staging clone of the same commit, in a fresh folder under the per-user temp folder (no session can write there; removed after), and installs into the work clone's `.venv` (`UV_PROJECT_ENVIRONMENT`). A `pyproject.toml`, `uv.toml` or `.python-version` in a folder above the staging folder refuses the step. Any entry in `work/` that is not an item's clone, an old clone archive, `.DS_Store` or `.claude/` (a session may write there), or a project file in `.factory/`, holds the item `stuck` naming the path; nothing is removed (move it into `.factory/archive/`) |
| The owner sees it | `site-new`'s approval prompt and `site-approve --site-file` print the command (or `prepare: none`) above the sha256 |
| A change to what prepare reads is RED | With `prepare:` set, an item whose diff touches the prepare set is a red merge, whatever the merge level: every `pyproject.toml` (any folder), `uv.lock`, `uv.toml`, `.python-version`, `setup.py`, `setup.cfg`, `hatch.toml`, and the build hooks a `pyproject.toml` or `hatch.toml` names (`build-system.backend-path`, hatch hook `path`s, a custom hook's `hatch_build.py`); names compared ignoring case. These are not deny paths: items may change them. `lib/redpaths.py` decides it, the same place as push-pr's `.github/**`, for the merge level (site-run), the approval (one `--red`) and push-pr's check at push time. `site-approve <area> <item>` then shows the prepare-set diff on its own, then every changed file, and writes nothing; `site-approve <area> <item> --red <the commit, at least 12 hex digits>` approves it. Other diffs keep their level |

Why prepare never runs on a main holding an unapproved change to the prepare set: with `local-merge`, an item's work
reaches the trusted main only through `site-run`'s merge, and that merge is red (held `needs-approval`) whenever the
diff touches the set, so until the person approves it with `--red`, main does not hold the change and every later item's prepare
reads the old files. With `export`, the trusted main only follows your own repo's main (the factory never merges into
it), and export is red anyway.

The sandbox: `sandbox-exec` with the same profile as the factory's other sandboxed commands, plus outbound TCP to port
443 and the DNS socket (`/private/var/run/mDNSResponder`). Loopback (`localhost`, any port, denied after the port-443
allow), every other unix socket and every other port stay closed. It writes only the staging folder, the clone's `.venv`,
the area's own uv cache (`<area>/.factory/cache/uv`, never shared between areas, never reachable by a session) and a
temp folder; it reads only the system folders, python3's, the uv binary and those folders (your HOME, the factory home
and the rest of the area stay unreadable); no mach-lookup, no launchers; anything it leaves running is killed. The env
is fixed: HOME is the area's `shell/`, `UV_CACHE_DIR` the area's cache, `UV_PROJECT_ENVIRONMENT` the clone's `.venv`,
`UV_NO_BUILD=1` (the first step), `UV_PYTHON_DOWNLOADS=never` and `UV_PYTHON_PREFERENCE=only-system` (the venv uses the factory's own
python3, which sessions can read), `UV_LINK_MODE=copy` (no links into the cache, so a session writing in `.venv` cannot
change the cache the next item installs from). Its output goes to `items/<id>/runs/<id>-prepare-<time>.log` and the run
record's `prepare log:` line, never to a session; the record has a `prepare` stage row. `keeps_working:` checkouts get
no prepare. The second step (the repo's own packages) runs with no network at all; it reads only the system folders, python3's, uv, the work clone and the `.venv` (not HOME, the factory home, the rest of the area or its uv cache) and writes only the `.venv` and its own temp folder, with its own HOME and a throwaway uv cache there, so a build hook cannot poison what later items install.

## Friction proposals (`site-proposals`, lib/proposals.py)
When an item is held `unclear`, or a session's result (Claude Code's JSON, read only by `lib/claude_result.py`, whose
`denials` field carries the list) lists `permission_denials`, `site-run`
writes a proposal after the run record: `<area>/.factory/proposals/<time>-<item>.json` (the state, read by one module)
and `.md` (for people). A refused Bash command is `blocked-command`, a refused file tool's path `denied-path`, any
other tool `denied-tool`; the deny paths send-back calls `proposals.denied_path()` for each denied path (after the
decision, never raising). Only those
structured fields decide that a proposal exists. The command or path itself is agent text: it is kept as quoted
data, one JSON string per line inside a `~~~~` fence, so no line of it can look like a heading, a `---` line or an
"approved" line. The same kind and subject while a proposal is open adds 1 to its count (under
`locks/proposals.lock`, one atomic replace), so 3 repeats are one proposal with count 3. Each new proposal gets a
suggested factory.md change from a `claude -p` session with no tools, no MCP and no slash commands, given fixed
inputs only: the reason (a fixed sentence) and the current factory.md section as `lib/recipe.py` parsed it (the
kinds for `unclear`, keeps_working and Extra rules otherwise), never the blocked text. Its answer is quoted the
same way and never applied (a failed session is retried by the next run, 3 tries at most;
a usage limit, not logged in, an API error (as `lib/claude_result.py` reads the answer) or no approved factory.md
is not a try, an unreadable answer is; a draft is leased under the lock, so two runs in one area
never draft the same proposal). Caps: only the first 200 denials of a session are read, a call makes at most 20 new
proposals and an area holds at most 100 open ones; past a cap, the rest go to one proposal per kind with the fixed
subject "(denials over the cap: not recorded one by one)" and add to its count. The dashboard shows 20 proposal rows,
then "+N more".
The factory never edits factory.md: to accept a proposal the owner edits factory.md, commits it and approves it
(`site-approve --site-file`, red), then runs `site-proposals [<area>] <id> done` (or `no` to decline); both
archive it to `.factory/archive/proposals/`, never deleted. `site-proposals [<area>]` lists the open ones,
`site-proposals [<area>] <id>` shows one. The dashboard's "Waiting on you" has a row per open proposal (id, kind,
count; no agent text) and the Discord board counts them. A proposal never blocks or passes an item: any error is
printed on stderr (`site-run: proposal: ...`) and the run ends as it would have.

## Login (`factory-login`)
`factory-login [<area>]` logs an area into its own Claude account: `claude auth login` with `CLAUDE_CONFIG_DIR=<area>/.factory/config` and the real HOME, USER and LOGNAME (the same env as `site-run`), then `claude auth status`, then `site-check-wall <area>`. One line per step. Exit 0 logged in and no row `OPEN`; 1 login failed, not logged in, or a row `OPEN`; 2 bad use (not an area, no real `claude`).

## The bot channel (`factory-bot`, bot/, item 29)
One bot per account, one process (`factory-bot run`). Its home is the nearest `.factory-bot/` folder above an area, else `FACTORY_BOT_HOME`, else `~/.agent-factory/bot/`: `bot.json` (token, mode 600), `areas.json` (area paths), `asks/`. For each registered area it makes `#<folder name>` under the category "factory" (an existing channel with that name is reused), posts and pins a board message and keeps it up to date, posts `<area>/.factory/outbox/*.json` (what `BotNotifier` in lib/notify.py writes) and archives each in `outbox/sent/`. An ask is `asks/<id>.json`; a tap by the owner writes `asks/<id>.answer.json`. Approve, merge, drop, run and ship are never buttons. The webhook below is only the fallback for an area with no bot.

## Alerts (`factory-notify`, lib/notify.py)
Each area owns its alerts: `<area>/.factory/notify.json` (mode 600), and there is no shared or fallback config. One Discord server per area, a channel for alerts. Set up: create a server, make a channel, Channel settings, Integrations, Webhooks, New webhook, copy the address; then `factory-notify setup [<area>]` and paste it when asked (it is read without echo, never taken as an argument, never printed); `factory-notify test [<area>]` sends one generic message. `setup --ntfy [<area>]` still makes an ntfy topic config instead. Setup never overwrites or follows a symlink. An area with no `notify.json` writes its alerts to `<area>/.factory/notify.log` and prints a one-line warning; it never looks in the factory home. `site-run` sends one message, once per item and state, when an item is held, held `needs-approval`, merged at amber, or stopped by a time limit: `<area>: <item> <state> (<reason>). Next: in the area folder: <command>` (the no-area form of `site-approve`, `site-verdict`, `site-run`, `site-drop`; files as `.factory/items/<item>/...`; never a path). Fixed fields only, never a title or agent text; Discord messages carry empty `allowed_mentions`, so nothing pings. A push that fails never fails or delays a run (errors are logged by type, never the address); a wrong `notify.json` is reported on stderr. Sessions cannot read `notify.json` (the factory home is in denyRead) or reach discord.com or ntfy.sh; `site-check-wall` has a row for each.

## Discord board (lib/board.py)
An area whose hook is Discord also gets one board message, view only: Queued, Building, Checking, Held (reason and next command), Done (last 5). The area's own webhook posts it once into its channel (`?wait=true`) and every later refresh edits that message in place (`PATCH .../messages/<id>`); the id is kept in `<area>/.factory/board.json` (mode 600, no address in it). A deleted message (404) is posted again. It is refreshed after each stage event (`site-run`'s `event()`) and each alert (`area.tell`), from the dashboard's own reader (`lib/review_queue.py` `site_state`, one parser): item ids and fixed words only, never a title or agent text, `allowed_mentions` empty. At most one edit per 15 s per area, with or without a stored id (a skipped change leaves `<area>/.factory/board.dirty`; the end of every `site-run` refreshes once more, waiting out the rest of the window, at most 15 s, so the board matches the final state; the start of a run picks up a mark an earlier run left). Refreshes are serialised by `<area>/.factory/board.lock` (`flock`; a busy one is skipped and marked, so simultaneous refreshes post once). After 2 failed refreshes in a row a run stops trying. A POST that timed out may still have reached Discord, so a duplicate board message is possible after one; delete the extra by hand. An unchanged board is not sent, a failure is logged by error type only (never the address) and never fails a run; each call is bounded to about 6 s. Nothing is read back from Discord except the id of the message it just posted. A thread per item is not built: a webhook can start a thread only in a forum channel (or from an existing message), not in a plain text channel.

What it looks like, from the throwaway demo area in the README's screenshot:

```
Board: demo
Queued: -
Building: -
Checking: -
Held:
  tidy-page (unclear): in the area folder: edit .factory/items/tidy-page/item.md, then site-run tidy-page
Done: fix-typo, add-greeting
Proposals: 1 open (site-proposals)
```
