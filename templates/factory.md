---
site: {{site}}
version: 1
words:
  item: item
approvals:
  merge: amber
keeps_working:
  - git status --short
# prepare: one frozen lock-file install that site-run runs OUTSIDE the wall (network on) in each new item clone of
# main, before any session, so the repo's checks work inside the wall (no network there). Only `uv sync` with
# --frozen or --locked; third-party wheels only; the repo's own packages are built with a
# backend uv.lock pins by hash (e.g. a `build` dependency group). Approving this file shows it. Then a change to pyproject.toml,
# uv.lock and the like is a red merge. Uncomment to use (and put .venv/ in .gitignore):
# prepare: uv sync --dev --frozen
# Settings (anything left out comes from the plugin's config/defaults.yaml and core/ontology.yaml).
# finish: local-merge, export (an area with a source) or push-pr (after your approval: scan, push the item's branch to
# this repo's origin, open a pull request; you merge it). push-pr also reads branch: (default "factory/{id}-{slug}";
# {issue} comes from an item's "Issue: #N" line) and an optional front-matter list scan_deny: of words never to publish.
settings:
  send_backs: 2
  finish: local-merge
---

## Words
<!-- The front matter's "words:" gives this site's own names, e.g. "item: story". Only core words
(site, recipe, kind, item, run, verdict, record, action) can be renamed. Display only: events and
records always use the core words. -->

## Conventions
<!-- This area's own words and rules, one line each: "- Word: <core term> = <area word>" (e.g. "- Word: merge = ship";
core terms: the core words above and the actions merge, export) or "- Rule: <text>" (e.g. "- Rule: branch names
start with feat/"). Builders and checkers get them as the area's rules; words are display only. -->

## Deny paths
<!-- Paths no builder may change, one "- <glob>" line each, relative to the area's root (e.g. "- infra/**").
factory.md, .factory, .gitmodules and every .gitattributes are always denied. See docs/site-recipe.md for the glob rules. -->

## Kinds of work
<!-- Each type of item this site takes, with the checks the checker uses. Every kind needs Checks. -->
### Task
- For: any piece of work this site takes.
- Checks: every "Done when" line of the item is met and shown by a command or a file.

## Extra rules
<!-- Rules stricter than the core's. Advisory prose: the core's rules come first and win. -->
