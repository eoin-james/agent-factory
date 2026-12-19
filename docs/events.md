# Event format

Each thing that happens to an item is one line of JSON, added to the end of
`$AGENT_FACTORY_HOME/events/<site>.jsonl`. `AGENT_FACTORY_HOME` defaults to `~/.agent-factory`. `<site>` is the
area's folder name made plain (lib/area.py label, display only); the file is named by the area's random id
(`events/<id>.jsonl`, field `area`), so two areas with the same folder name never share one. The events will move into
each area in a later version.
Lines are only ever added, never changed.

| Field | Needed | What it is |
| --- | --- | --- |
| `time` | yes | When it happened, ISO 8601 in UTC, e.g. `2026-12-12T10:15:00Z` |
| `site` | yes | Which factory site wrote it, e.g. `pseudo` (same as the file name) |
| `item` | yes | The item's id, e.g. `01` |
| `title` | first event | The item's name in a few words; later events may leave it out (`factory-event` takes `title=...`) |
| `stage` | yes | One of the stages below (the list lives in `core/ontology.yaml`) |
| `actor` | yes | Who did it: `builder`, `checker`, `person`, ... |
| `doing` | yes | One plain line: what is happening now |
| `minutes` | no | Minutes spent in this step (number) |
| `tokens` | no | Tokens used in this step (whole number) |
| `reason` | no | Why, mostly for `sent-back` and `held`. A `held` event must carry one of the held reasons below |

## Stages

| Stage | Meaning | Where it shows |
| --- | --- | --- |
| `queued` | Waiting to start | Lane 1 |
| `checking-item` | The item itself is being checked | Lane 2 |
| `building` | Being built | Lane 3 |
| `checking-work` | The finished work is being checked | Lane 4 |
| `done` | Finished | Lane 5 |
| `held` | Stopped, waiting for a person | Side branch |
| `sent-back` | Check failed, going back to build | Side branch |
| `dropped` | A person ran `site-drop`; the item and its work are archived. Terminal | Side branch |

An item sits in the stage of its newest event. The stages, their order and the held reasons are
defined once, in `core/ontology.yaml`; `tests/test_10_ontology.sh` checks this page against it.

## Held reasons

A `held` event's `reason` is exactly one of these (the detail goes in `doing`). Run records use the same word.

| Reason | Meaning |
| --- | --- |
| `unclear` | The item check had questions |
| `sent-back-limit` | The checker still said SEND BACK after `send_backs` send-backs |
| `needs-approval` | A red action waits for a person |
| `stuck` | A git or merge problem stopped the run, the prepare step failed (its log is named), or a session ended with an error the factory does not know |
| `needs-review` | `roles.checker: person`: the diff waits for a person's verdict, `site-verdict <area> <item> pass` or `site-verdict <area> <item> send-back "<why>"`, then `site-run <area> <item>` |
| `needs-person` | `roles.builder: person`: a person commits on branch `item-<item>` in their own clone `<area>/.factory/person/<item>`, then runs `site-run <area> <item>` |
| `usage-limit` | A session hit the plan's usage limit; it runs again after the reset (`resume_after`) |
| `needs-login` | The area is not logged in; it runs again after a login |
| `site-file-changed` | The area's `factory.md` on the trusted main differs from the approved one; a person runs `site-approve <area> --site-file` (shows the diff and hash), then types `site-approve <area> --site-file <sha256>` |
| `needs-stage` | The item is at one of the area's person stages (`## Stages`); a person runs `site-approve <area> <item> --stage`, then `site-run <area> <item>` |
| `scan-finding` | `finish: push-pr`: the public-repo scan found a home path, a secret-shaped string or a `scan_deny:` word in a commit it would push (the `file:line` list is in the record and journal); nothing was pushed. `site-approve <area> <item> --scan <sha>` waives those findings for that one commit |
| `pr-open` | `finish: push-pr`: the branch is pushed and its pull request is open (address in the journal); the owner merges it and the next `site-run` marks the item done |
| `pr-closed` | `finish: push-pr`: the pull request was closed without a merge |

## Writing one

    bin/factory-event pseudo 01 building "writing the dashboard" actor=builder minutes=12 tokens=40000

A stage name that is not in the table is refused.

## Order of a run

`bin/site-run <area>` sends these events for one item, in this order (the actor is who does the step):

| # | Stage | Actor | When | Carries |
| --- | --- | --- | --- | --- |
| 1 | `queued` | person | The item is taken from the inbox | `title` |
| 2 | `checking-item` | builder | The item check starts (sent by `item-check`) | |
| 3 | `checking-item` | builder | The item is clear, ready to build | `reason=passed` |
| 3a | `building` | finisher | Only with `prepare:` in the site file (outside the wall; third-party wheels only, the repo's own packages built with a hash-pinned backend): "prepare: <command> in a fresh clone of main (outside the wall)", before the builder's first start in each run (a failure: `held`, reason `stuck`, `doing` names the log) | |
| 4 | `building` | builder | The builder starts (attempt 1) | |
| 5 | `building` | builder | The builder finishes | `minutes`, `tokens` |
| 6 | `checking-work` | checker | The checker starts on the diff | |
| 7 | `checking-work` | checker | The checker has answered PASS or SEND BACK | `minutes`, `tokens` |
| 8 | `sent-back` | checker | Only after SEND BACK, while send-backs are left; then back to step 4 | `reason` |
| 9 | `done` | finisher | After PASS, once the finish step has merged the branch (`local-merge`) or exported it (`export`, after `site-approve`); with push-pr, when a later run sees the pull request merged | |

Other ends: `held` replaces step 9 when the item check has questions (step 3 is then `held`, sent by
`item-check`), when SEND BACK is still the answer after `send_backs` send-backs, or when the merge fails. A red action holds `needs-approval` instead of step 9.
With push-pr, the approved run sends `held` with `scan-finding`, `stuck` (gh not logged in, the repo not found, unpushed commits on main, a failed push or PR) or `pr-open`; a later run sends `done` (merged) or `held` `pr-closed`, or `stuck` if the pull request no longer has the pushed commit. A waived scan sends `checking-work` with actor `person` and doing `public-repo scan: N finding(s) waived by a person for <sha>`.
An area's own stages (`## Stages`) send their events under the core stage they refine: an agent stage after
building sends `building` events after step 5 ("area stage <name> judging the diff", then "... said PASS or SEND BACK"),
one after checking-work sends `checking-work` events after step 7 (only after PASS). Their SEND BACK is step 8. A person
stage sends `held` with reason `needs-stage`, and a `building` or `checking-work` event "approved by a person" once approved.
Minutes and tokens sit only on the "finished" events, so the dashboard adds them up without double counting.
A site that is not logged in is held `needs-login`; a used-up plan is held `usage-limit` (lib/claude_result.py reads the session's result).
