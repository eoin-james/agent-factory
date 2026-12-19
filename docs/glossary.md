# Glossary

Each thing has one name. The core words come from `core/ontology.yaml`; a test checks that every one is below. Names are loosely based on ISA-88, the international standard for batch manufacturing.

```mermaid
flowchart TB
  plugin["Plugin<br/>(installed once)"] --> site["Site"]
  recipe["Site recipe"] --> site
  site --> item["Item"] --> run["Run"]
  run --> builder["Builder agent"]
  run --> checker["Checker agent"]
  run --> record["Run record"]
```

## Core words

| Word | Means |
| --- | --- |
| site | A walled place that runs the factory, with its own recipe, login, repo copy and rules. It can't see other sites. From ISA-88's Site |
| recipe | What a site brings (the body of `factory.md`): its words, kinds of work, levels. Added to the core without changing it. From ISA-88's Site recipe |
| kind | One type of item, such as "small text change", with the checks for it. Defined in the recipe |
| item | One piece of work: a markdown file in the site's `inbox/` |
| run | One try at an item, from start to done or held |
| verdict | The checker's answer: PASS or SEND BACK, with reasons |
| record | The written account of one run (a `.md` for people, a `.json` the factory trusts). It names the recipe version and its sha256 |
| action | Something that has a level: `merge`, `export` and `push` (site-run's finish steps), `site-file-change` and `plugin-change` (always red: a person types the hash) |

## Other words

| Word | Means |
| --- | --- |
| Claude Code | Anthropic's program that runs Claude agents |
| Plugin | An add-on for Claude Code. The factory is one plugin, installed once with `factory-install`, then pinned in each area with `factory-install --area` |
| Plugin copy | An area's own pinned copy of the plugin, `<area>/.factory/plugin/`, with `plugin.lock` (version, commit, tree hash). Its sessions load it; none can write it; it holds the floors |
| Core | The part every site shares: `core/ontology.yaml` plus the scripts |
| Area | A folder of yours (usually a git repo) a site lives in; commands take its path or run inside it. Nothing lists areas |
| Site home | `<area>/.factory/`: everything a site owns (excluded from git in `.git/info/exclude`) |
| Builder agent | The Claude session that does the work, in a throwaway clone |
| Checker agent | A separate fresh Claude session that judges the diff. It can't change anything |
| Trusted repo | The site's own bare copy of its repo (no working files). Only the factory writes to it |
| Prepare step | The site file's optional `prepare:` command (a frozen lock-file install, `uv sync --frozen`): `site-run` runs it outside the wall (TLS and DNS only; third-party wheels only, then the repo's own packages built offline with a backend uv.lock pins by hash) for each fresh item clone of main before any session. Its log is `items/<id>/runs/<id>-prepare-<time>.log`; a failure holds the item `stuck` (lib/prepare.py) |
| Prepare set | With `prepare:` set: every `pyproject.toml`, `uv.lock`, `uv.toml`, `.python-version`, `setup.py`, `setup.cfg`, `hatch.toml` and the build hooks a `pyproject.toml` or `hatch.toml` names (any case). An item that changes one is a red merge; `site-approve` shows that diff first |
| Throwaway clone | A fresh copy the builder works in, removed after the run |
| Source | Your own git repo a site works on (its path is in `.factory/source`). The factory only fetches from it and exports a branch into it |
| Site file | `factory.md`, committed in the area: the recipe plus a `settings:` block, in plain ASCII (printable ASCII and tab only, so what you approve is what the parser reads). The factory reads it only as committed on the trusted repo's main |
| Site-file approval | The owner types the file's sha256 (`site-new <area> --approve-site-file <sha256>` the first time). A later change holds every item `site-file-changed` until the owner sees it with `site-approve <area> --site-file` and types its hash: `site-approve <area> --site-file <sha256>`. A file `recipe-check --stdin <area>` refuses (any character that is not printable ASCII or a tab: so no invisible or lookalike characters, whatever the language; a BOM, a recipe that does not load, a value out of range) is never approved |
| Export | Handing a checked commit to the source as branch `factory/<item>`. Never main, never a push |
| Push-pr | `finish: push-pr`: after the owner's approval, the public-repo scan, then the item's branch pushed to the area repo's `origin` and a pull request opened (push-pr). Held `pr-open` until the owner merges it; never merged by the factory |
| Public-repo scan | `lib/scan.py`: the push-pr check of every commit to be pushed (patches, new file names, messages, author and committer) and the PR text for home paths, secret-shaped strings and `scan_deny:` words. A finding holds `scan-finding`; nothing is pushed |
| Scan waiver | push-pr: `site-approve <area> <item> --scan <sha>` (red): the owner saw every finding and waives them for that exact commit only (`items/<id>/scan-waived`); a new commit is scanned again. Recorded in the run record and as an event |
| Forced red | `lib/redpaths.py`, the one place that says which changed paths make an approval red whatever the level: push-pr's `.github/**`, and the prepare set when the site file has `prepare:` (lib/prepare.py supplies the per-repo list). `site-approve` shows that part of the diff first and needs `--red <sha>` (written as `red approved: <sha>` in the approval file; `site-run` checks it again before a push) |
| Stage | Where an item is: `queued`, `checking-item`, `building`, `checking-work`, `done`, or the side stages `sent-back`, `held`, `dropped` (terminal) |
| Held | A run stopped for a reason: `unclear`, `sent-back-limit`, `needs-approval`, `stuck`, `usage-limit`, `needs-login`, `site-file-changed`, `needs-review`, `needs-person`, `needs-stage`, `scan-finding`, `pr-open` or `pr-closed` |
| Role | Who does a job: `settings:` `roles.builder`, `roles.checker`, `roles.merger`, each `agent` (default) or `person`; `roles.requester` is always `person`. Any other value is refused by `recipe-check` and `site-run` alike |
| Needs review | Held `needs-review`: the checker is a person. The diff is in `items/<id>/review/`; the person runs `site-verdict <area> <id> pass` or `site-verdict <area> <id> send-back "<why>"`, then `site-run <area> <id>`. A send-back counts toward `send_backs`; its why goes to the builder as data |
| Needs person | Held `needs-person`: the builder is a person. They commit on branch `item-<id>` in their own clone `<area>/.factory/person/<id>` (made by the factory, outside every session's reach: never `work/`, which sessions can write), leave the folder, then run `site-run <area> <id>`; the commits come out through the same bundle check as an agent's |
| Verdict (person) | `site-verdict`: a person's command, never an agent's; writes `items/<id>/verdict.json` naming the commit and attempt it judges |
| Usage limit | The Claude plan's limit was hit: the item is held `usage-limit` until the reset (else 60 minutes) and `site-run --all` stops; the next `--all` after the reset resumes it |
| Needs login | The area's own Claude login (its `CLAUDE_CONFIG_DIR`, `.factory/config`) is missing: held `needs-login` with the login command (`factory-login <area>`); the next run resumes it |
| Queue runner | `site-run <area> --all`: runs the inbox one item at a time, oldest first, and exits 0 when nothing runnable is left. One at a time per area (an area lock) |
| Intake | `site-add <area> <file>`: copies an item file into the inbox; never overwrites |
| Level | How careful an action must be: `green` (just do it), `amber` (do it and tell), `red` (a person approves first) |
| Item home | `items/<id>/`: everything about one taken item (item.md, journal, records, approval). inbox/ only receives new files |
| Journal | `items/<id>/journal.json`: the factory's own state of an item, written before each stage, so a killed run is resumed by redoing its unfinished stage |
| Time limit | Minutes a stage may run (`stage_minutes`); over it, the stage is stopped and the item held `stuck` |
| Proposal | What blocked a run (a refused command, tool or path, from Claude Code's `permission_denials`) or an `unclear` hold, written to `<area>/.factory/proposals/` with a suggested factory.md change drafted by a session without tools. Quoted data, never applied; repeats add to its count; `site-proposals <id> done` or `no` archives it |
| Drop | A person's `site-drop`: the item's home (records, work clone, a bundle of its ref) is archived under `archive/dropped/`, never deleted. A file put back in `inbox/` is a new item |
| Approval | A person's `site-approve`, naming the exact commit the checker passed |
| Ref guard | The check that holds an item `stuck` if the builder changed any git ref but its own branch |
| Conventions | `## Conventions` in `factory.md`: the area's own words for core terms (`- Word: item = ticket`, `- Word: merge = ship`) and its plain rules (`- Rule: ...`). A core term the core does not have is refused. Builders and checkers get them as quoted data marked as the area's rules; the dashboard, the Discord board and messages show the area's words (from `.factory/words.json`, display only); events and records keep the core words |
| Area stage | `## Stages` in `factory.md`: a named stage the area adds after `building` or `checking-work` (the core stage it refines), with a role. `agent`: a checker-like session with the stage's `- Checks:` as quoted data; its SEND BACK sends back and counts toward `send_backs`. `person`: the item is held `needs-stage` until `site-approve <area> <item> --stage`, then `site-run <area> <item>` goes on from there. With roles the order stays: building (agent or person), its stages, checking-work (agent or person), its stages; a stage after checking-work runs only once the checker's PASS on that commit is in the journal. The core stages and their order can't be removed, renamed or reordered |
| Every kind | `### Every kind` under `## Kinds of work`: Checks judged for every item, on top of its kind's own. Not a kind itself |
| Deny paths | Paths in the area no builder may change: the core floor (`factory.md`, `.factory`, `.gitmodules`, `.gitattributes`, `**/.gitattributes`) plus the globs in `## Deny paths` (an area adds, never removes). Checked on the real diff after every builder turn; a touched one is a SEND BACK naming it |
| Keeps-working | Commands in the recipe that must still pass after every builder turn |
| Wall | What keeps a site apart: own config folder, throwaway clone, sandbox, allowlisted env, path-scoped tools |
| Sandbox | macOS `sandbox-exec`: limits what a command may read, write and reach |
| Event | One line in `events/<site>.jsonl` saying what happened (see [events](events.md)) |
| Dashboard | The read-only web page that shows events |
| Personal CLAUDE.md | Your own instruction file in `~/.claude`. It never loads inside a site |

## ISA-88 reference

| Model | Levels, top to bottom |
| --- | --- |
| Physical | Enterprise → Site → Area → Process cell → Unit → Equipment module → Control module |
| Recipe | General recipe → Site recipe → Master recipe → Control recipe |
| Procedural | Procedure → Unit procedure → Operation → Phase |
