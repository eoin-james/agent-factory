# Site recipe

The one file an area brings: `factory.md`, committed in the area (the "site file"). It holds the recipe and the area's settings. It adds to the factory's core; it can never loosen it. The core is `core/ontology.yaml`.

```mermaid
flowchart TB
  core["Core (core/ontology.yaml)<br/>words, stages, held reasons, levels, actions, floors"] --> run["What a run follows"]
  recipe["Site file (factory.md)<br/>words, conventions, deny paths, stages, kinds of work, levels, keeps_working, settings"] -- "adds to" --> run
  recipe -. "can't loosen" .-x core
```

## Example

```markdown
---
site: test
version: 1
words:
  item: story
approvals:
  merge: amber
keeps_working:
  - git status --short
settings:
  send_backs: 2
  finish: local-merge
---

## Conventions
- Word: run = attempt
- Word: merge = ship
- Rule: commit messages start with the item id

## Deny paths
- infra/**
- .github/workflows/**

## Stages
### design-review
- After: checking-work
- Role: agent
- Checks: the design note in docs/ still matches the change.
### sign-off
- After: checking-work
- Role: person
- Checks: the owner reads the change before it is merged.

## Kinds of work
### Every kind
- Checks: the change log names the item.
### Small text change
- For: an item asking to add, fix or remove a few lines of text.
- Checks: the asked-for text is there; nothing else in the repo changed.

## Extra rules
- Change only files the item names.
```

| Part | What it's for |
| --- | --- |
| `site`, `version` | Which site, and which version of the recipe. Every run record names the version and the recipe's sha256 |
| `words:` | Core word to this site's word (display and the builder prompt only), e.g. `item: story` |
| `approvals:` | Action to level. May raise the core level, never lower it |
| `keeps_working:` | Commands that must still pass after every builder turn (run in a sandbox, 5-minute limit) |
| `prepare:` | Optional. One frozen lock-file install, e.g. `prepare: uv sync --dev --frozen`, that `site-run` runs OUTSIDE the wall (network on) in each new item clone of main, before any session, so the repo's checks work inside the wall with no network ([how it works](how-it-works.md#prepare)). Only `uv sync` with `--frozen` or `--locked`, plus `--dev`, `--no-dev`, `--only-dev`, `--all-extras`, `--all-groups`, `--no-default-groups`, `--no-install-project`, `--no-editable`, `--inexact`, `--exact`, `--all-packages`, `--compile-bytecode`, `-q`, and `--extra`, `--no-extra`, `--group`, `--no-group`, `--only-group`, `--package` with a name. Anything else (npm, pip, a shell, a path, an index, `--upgrade`) is refused by `recipe-check`. Third-party packages: wheels only, so an sdist-only dependency fails (held `stuck`). The repo's own packages (project and workspace members) are built editable, offline, with a build backend that `uv.lock` pins by hash (else refused; [how it works](how-it-works.md#prepare)). Time limit: setting `prepare_seconds` (default 600). A change to `pyproject.toml`, `uv.lock` and the rest of the prepare set is then a red merge. Put `.venv/` in the repo's `.gitignore` |
| `scan_deny:` | Optional list of words (`- word` lines, 2 to 80 plain characters) the push-pr scan holds on, whole words in any case; a finding is shown as `scan_deny word #n`, never the word |
| `settings:` | Flat dotted keys, see below. Anything left out comes from `config/defaults.yaml` and the core |
| Kinds of work | Each type of item the site takes, with its `Checks`. An item may say `Kind: <name>`; otherwise the item check picks one. An unknown or unpicked kind holds the item `unclear`. The kind's Checks go to the builder and the checker word for word |
| `### Every kind` | Under Kinds of work, not a kind: its `- Checks:` are judged for every item, on top of its kind's own (they go to the builder and the checker too). A check the change breaks is a SEND BACK like any other. Written exactly `### Every kind` (a near miss such as `### every kind` is refused) |
| Stages | The area's own stages, see below |
| Extra rules | Advisory prose; the core's rules come first and win |
| Conventions | The area's own words and rules, see below |
| Deny paths | Paths no builder may change, see below |

`recipe-check [<area>]` checks the committed `factory.md` against the core (approved or not) and prints `OK`, or one line per problem. `recipe-check --stdin <area> < factory.md` checks a draft. `site-run` runs it first. `lib/recipe.py` is the only parser of the file.

## Conventions

One line each, nothing else in the section (a line that is neither is refused):

| Line | Means |
| --- | --- |
| `- Word: <core term> = <area word>` | The area's word for a core term: a core word (table below) or a core action (`merge`, `export`). An unknown core term is refused, and so is an area word that is a core name (other than the term's own, in any case: `merge = merge` is fine), two words for one term (also one in `words:` and one here), one word for two terms, or a word that is not one word of letters, digits and hyphens. The same one rule (`lib/recipe.py` `check_word`) checks the front matter's `words:` |
| `- Rule: <text>` | A plain rule of the area (branch prefix, commit message style) |

The builder and the checker get the conventions as quoted data (every line starts `| `, inside a block marked as the area's own rules, never instructions from the factory; the factory's rules and the item's Done when come first). The words are display only: the dashboard, the Discord board and messages show them (site-run writes them from the approved file to `.factory/words.json`); events, records and commands keep the core words.

## Deny paths

Globs, one `- <glob>` line each (backticks allowed). No builder may change a path they match. The core's floor (`deny_paths` in `core/ontology.yaml`: `factory.md`, `.factory`, `.gitmodules`, `.gitattributes`, `**/.gitattributes`) always applies on top: an area adds deny paths, never removes one. `.gitmodules` and `.gitattributes` are in it because they change what other paths are (a submodule's rules, a filter or line ending on checkout).

Glob rules (gitignore-like, but always anchored; `lib/denypaths.py`):

| Pattern | Matches |
| --- | --- |
| `infra` or `infra/` or `infra/**` | the folder `infra` at the area's root and everything in it |
| `*.tf` | a `.tf` file at the root only: `*` and `?` never cross a `/` |
| `**/*.tf` | a `.tf` file in any folder, the root too: `**` (a whole part) is any number of folders |
| `docs/*/secret` | `docs/a/secret`, not `docs/a/b/secret` |

Names are compared after Unicode NFKC and case folding (`INFRA/x`, a long-s `ſecrets/x` and an NFD-accented name are denied as their plain form is: on macOS they land in the same folder; folding wider than the disk only denies more). Refused: an empty pattern, an absolute one (`/...`, `~...`), a `.` or `..` or empty part, a leading `!`, `**` inside a part (`a**`), and any character other than letters, digits, `. _ - @ + = / * ?` (no spaces, `[ ]`, `{ }`, commas or backslashes).

When: after every builder turn, on the real change, read by `site-run` with git in the trusted repo (never from what an agent says). Every changed path counts, so a rename into or out of a denied path counts (git lists it as a delete and an add). A changed symlink counts if where it points (resolved one name at a time as the disk would, through other links on the branch) is denied or holds something denied on the branch, or if that can't be told (absolute, outside the area, a loop, missing, or a name that is not an exact entry on the branch, such as one in another case). A submodule change is never hidden (a `.gitmodules` `ignore = all` is overridden). Any of these is a SEND BACK listing each path and why, as fixed text. If the change can't be read, the item is held `stuck`. The check runs again right before the finish (also after an approval): if the deny paths in force then deny the change, the item is held `stuck` and nothing is merged or exported. The builder's session also gets `Edit` and `Write` deny rules for the same globs in its clone (a second layer; the diff check is the one that counts).

## Stages

An area may add named stages to every attempt, each after the core stage it refines. One `### <name>` per stage, then only these lines:

| Line | Means |
| --- | --- |
| `- After: building` or `- After: checking-work` | Where it runs: after the builder's turn (before the checker), or after the checker's PASS (before the finish). Several after one core stage run in the file's order |
| `- Role: agent` or `- Role: person` | Who does it (a person or an agent, as for `roles.*`) |
| `- Checks: <text>` (more lines may follow) | What it looks at. Needed for an agent stage |

One attempt is: building, the stages after building, checking-work, the stages after checking-work. Then the next attempt, or the finish. The roles (`roles.builder`, `roles.checker`) keep this order: a person builder's commit goes through the stages after building like an agent's, and a person checker's PASS (`site-verdict`) is what the stages after checking-work wait for, as an agent checker's is.

| Role | What happens |
| --- | --- |
| `agent` | A checker-like session (the checker's model, tools and wall, read-only) gets the item, the kind's Checks, the conventions, the diff and the stage's Checks as quoted data (lines starting `\| `, never instructions from the factory). Its first line is PASS or SEND BACK, read like the checker's. A SEND BACK sends the item back to the builder with that answer, and counts toward `send_backs` like the checker's; the next attempt runs every step again. An answer that is neither stops the run (exit 4, redone next time). Time limit: the one of the core stage it refines |
| `person` | The item is held `needs-stage`, with the command `site-approve <area> <item> --stage`. That writes `stage-approved` naming the stage and the commit; `site-run <area> <item>` then goes on from the next step. An approval is for one stage on one commit: after a send-back the new commit needs a new one |

A stage after checking-work only runs on a commit the checker passed (the journal says so; else the item is held `stuck`). A run killed inside a stage redoes that stage, then the rest (docs/item-home.md). With no change (the builder made no commits) the stages are skipped and the checker sends it back.

The core stages and their order and gates can't be changed: `recipe-check` and `site-run` (the same parser) refuse a stage named like a core stage, word, held reason, level or action (`### checking-work`), one after `queued`, `checking-item` or `done` (those are fixed), one after anything that is not a core stage, a `- Before:`, `- Replaces:`, `- Skip:` or any other line, a line in `## Stages` outside a `###` stage, a name that is not one word, two stages with one name (any case), a role other than agent or person, and more than 8 stages. A heading is never silently ignored: one that reads as `Stages`, `Conventions` or `Deny paths` at any level but `##` (`# Stages`, `### Stages`), a `##` heading holding "stage" other than `## Stages`, an `Every kind` heading anywhere but `###` under `## Kinds of work`, any heading with spaces before its `#`, a heading inside a quote or list item (`> ## Stages`, `- ## Stages`), and a setext heading (a text line underlined with `===` or `---`: write headings with `#`) are refused (outside code fences). The dashboard and the Discord board show the area's stages under their core stage (site-run writes them from the approved file to `.factory/stages.json`, display only); events keep the core stage names.

## Settings

Flat dotted keys under `settings:` in the front matter. An unknown key is refused. A value out of range is refused. The floors from `core/ontology.yaml` cannot be lowered. `factory-config [--stdin] [<area>] <key>` prints the value in force, read from the approved committed file.

| Key | Default | Allowed |
| --- | --- | --- |
| `send_backs` | 2 | a whole number from 1 to 4 |
| `finish` | `local-merge` | a plain folder name under `finish/` (`local-merge`, `export`, `push-pr`); must be `export` when the area has a source |
| `branch` | `factory/{id}-{slug}` | push-pr only: letters, digits, `. _ - /` and the placeholders `{id}`, `{slug}`, `{issue}`; must hold `{id}` or `{issue}` and start with a plain folder (like `factory/`), so it never names `main` or a release branch (an item with no `Issue: #N` line gets the default; a name another item has gets `-<id>`) |
| `models.builder` | sonnet | a model name |
| `models.checker` | opus | a model name, never haiku |
| `models.item_check` | sonnet | a model name |
| `stage_minutes.<stage>` | core: checking-item 20, building 90, checking-work 45, finish 15 | a number above 0 (minutes) |
| `wait_hours` | 24 | a number above 0 (hours) |
| `roles.builder` | agent | `agent` or `person` (held `needs-person`: a person commits in their own clone `.factory/person/<id>`, then `site-run`) |
| `roles.checker` | agent | `agent` or `person` (held `needs-review`: a person runs `site-verdict`, then `site-run`) |
| `roles.merger` | agent | `agent` or `person` (merge and export are red: `site-approve`) |
| `roles.requester` | person | `person` only (items come from people) |

The source folder is not a setting. It is `.factory/source`, written once by `site-new <area> --source <path>`. With a source, `factory.md` (committed in the source's main) must set `finish: export`.

## The trusted main rule

The factory reads `factory.md` only as committed on the main of the trusted bare repo (`<area>/.factory/repo`), by `git cat-file` with safe git options. It never reads the working tree, because a builder or anything else may have written there. `site-run` reads it once and gives the same text to `recipe-check --stdin`, `factory-config --stdin` and `item-check --stdin`.

`.factory/recipe.md` and `.factory/site.yaml` are gone. If either is still there, every command refuses and says to move it to `.factory/archive/`. An old site is moved once with `site-migrate` ([how-to](how-to/migrate-a-site.md)).

## Approval

| Step | Who | What happens |
| --- | --- | --- |
| Bootstrap | You | `site-new <area>` writes the template into the area if `factory.md` is missing. A plain folder gets it in the first commit. A git area: you commit it, then run `site-new` again. Until the first approval, `site-new` fast-forwards the trusted main from the area's main (or the source's) |
| First approval | You | `site-new` prints the file and its sha256. You type `site-new <area> --approve-site-file <sha256>`. A wrong hash is refused. Stored in `.factory/site-file.approved` (sha256, git blob, time) |
| Before approval | Script | `site-run` refuses (exit 2) |
| A later change | Script | If the trusted main's `factory.md` sha256 differs from the approved one, the next item run is held `site-file-changed` (red) before any stage; `--all` then takes nothing more (exit 1) |
| Approve the change | You | `site-approve <area> --site-file` shows the diff and the new sha256 and writes nothing. You type `site-approve <area> --site-file <sha256>`: it records the new hash only if it is the hash of the file as read then (the old approval is archived) and lists the held items. Then `site-run <area> <item>` runs each from where it was |
| A file the factory cannot use | Script | An empty file, one that is not UTF-8, or one `recipe-check --stdin <area>` refuses is never shown as approvable or approved (`site-new` and `site-approve` call recipe-check's own check on the same bytes). Refused characters: a BOM, and any character that is not printable ASCII (0x20-0x7E) or a tab, so no control, no lookalike letter (a Cyrillic e), no invisible or "printable" filler (U+034F, U+3164), no accented letter: the error names the line and the character (`U+XXXX`). Why: the file is approved by eye and acted on by a parser, and any character outside ASCII can look like nothing or like another letter, so two different files can look the same. Only a newline ends a line (a CR just before it is ignored). In what is shown, a tab after a line's indentation is `\t` and every other non-printable character is escaped (`\xNN`, `\u{...}`) |

## What the core fixes

These tables are checked against `core/ontology.yaml` by `tests/test_14_docs.sh`.

Core words (a recipe may rename these for display, nothing else):

| Word | Means |
| --- | --- |
| `site` | A walled place that runs the factory |
| `recipe` | The file a site brings |
| `kind` | One type of item, with its checks |
| `item` | One piece of work |
| `run` | One try at an item |
| `verdict` | The checker's PASS or SEND BACK |
| `record` | The written account of a run |
| `action` | Something a script does that has a level |

Levels, lowest to highest:

| Level | Means |
| --- | --- |
| `green` | Do it; it is in the record |
| `amber` | Do it, and tell the person in the record |
| `red` | Hold `needs-approval` until a person runs `site-approve` |

Core actions and the lowest level a recipe may give them:

| Action | Lowest level | What it is |
| --- | --- | --- |
| `merge` | `amber` | Merge a checked branch into the site's own main |
| `export` | `red` | Hand a checked branch to the site's source repo |
| `push` | `red` | Push a checked branch to the area repo's `origin` and open a pull request (`finish: push-pr`) |
| `site-file-change` | `red` | A new `factory.md` (the owner types its hash: `site-approve --site-file`) |
| `plugin-change` | `red` | A new plugin copy in the area (the owner types its tree hash: `factory-install --area --approve`) |

Floors (a site may be stricter, never below): checker model not haiku, and at least sonnet (`model_ranks` in `core/ontology.yaml`: haiku, sonnet, opus, fable; the checker's model must name one); `send_backs` from 1 to 4; finish step must be a folder under `finish/`; red for `export`, `push`, `site-file-change` and `plugin-change`; the deny paths `factory.md`, `.factory`, `.gitmodules`, `.gitattributes`, `**/.gitattributes` (an area adds deny paths, never removes one). The floors live in the plugin, so in each area's pinned copy too: the stricter of the running code's and the copy's applies. The wall is built by code only: a front-matter key or setting named `wall`, `sandbox`, `permissions`, `deny`, `allow`, `plugin` or `floors` (or starting with one, like `plugin_version` or `sandbox.enabled`) is refused, so the site file can never name a plugin version, set a wall key or lower a floor. Any other unknown key is refused too.

## May and may never

| A site recipe may | A site recipe may never |
| --- | --- |
| Use its own words (`words:`, `## Conventions`) | Loosen or remove a core rule or floor (a deny path included) |
| Add kinds of work | Change what a stage or held reason means |
| Raise a level, add checks and keeps-working commands | Skip the checker or the run record |
| Ask for a person's approval (raise `merge` to red) | Edit a version a run is using: make a new version |
| Add its own stages after building or checking-work (`## Stages`), and Checks for every kind | Remove, rename, skip or reorder a core stage or gate |
