# Item home, journal, kill-safe runs

Why: before the item home, an item's identity was a file name moving between `inbox/` and `inbox/taken/`, and a run
kept its progress only in memory. A kill lost items, a re-added name clashed, and drop had to guess.
Now a taken item has one home folder, and the factory writes where it is before every stage.

## Layout
```
<area>/.factory/          the area's state (docs/structure.md; lib/area.py)
  inbox/                  people put new .md files here; only the factory takes them out
  items/<id>/             everything about one item
    item.md               the item text (moved from inbox/, or copied if named from elsewhere)
    journal.json          the factory's state of the item (below); agent text never goes here
    runs/                 run records <id>-<time>.md + .json, item-check records, work-clone archives,
                          prepare logs <id>-prepare-<time>.log (the site file's prepare:, lib/prepare.py)
    approved              approval marker written by site-approve (renamed approved-used-<time> after finish)
    stage-approved        a person stage's approval, by site-approve --stage (kept as stage-approved-used-<time> or -stale-<time>)
    send-back.txt         the last send-back, given to the next builder (data: no decision reads it)
    review/               roles.checker: person: the diff held for review, attempt-<n>-<sha>.diff (kept)
    verdict.json          a person's verdict written by site-verdict (commit, attempt, pass or send-back, why);
                          used once, kept as verdict-used-<time>.json (a stale one: verdict-stale-<time>.json)
    drop.json             only while a drop is under way (site-drop)
    notified.json         the last phone message (state:reason, sending/sent); archived as notified-cleared-<time>.json when the item runs again
  checks/                 item-check records for a file that is not an item (item-check run by hand)
  archive/dropped/<id>/<time>/   a dropped item's whole folder, plus item.bundle (its ref)
  archive/layout-<time>/  the old layout (inbox/taken, runs/, drops/) after migration
  locks/<id>.lock         lib/lock.py: one run or drop of an item at a time (the OS frees it on a kill)
  locks/<id>.mark         an empty file each run holds open; every child it starts inherits it (the sweep below)
  work/<id>/              the throwaway clone of a running item (removed at the end; a leftover is redone)
  cache/uv/               the area's own uv cache, written only by the prepare step (outside every session's reach);
                          work/ must hold only item clones while prepare is set (anything else holds the item stuck)
  person/<id>/            roles.builder: person: the person's own clone (branch item-<id>), made with sandboxed git;
                          outside every session's reach (work/ is not: sessions write there). Kept while the item
                          waits; an unusable one (a link, no .git) is archived into runs/ and renamed
                          <id>-unusable-<time>; once the item is done (whatever roles.builder is then) archived into runs/ and removed,
                          or, if it cannot be archived, renamed <id>-done-<time>; site-drop moves it in
  notify-outbox.jsonl     notices for people (inbox file waiting too long); the notifier sends them
  words.json, stages.json the area's words and stages from the approved factory.md, for the dashboard and board (display only)
```

## Taking an item (lib/items.py `take`)
- Under the lock of the chosen id: the id is the file name without `.md`, made plain (anything but letters,
  digits, `- _ .` becomes `-`; then a valid git ref component: `..` becomes `-`, no leading or trailing dot, a
  final `.lock` becomes `-lock`). The one id rule is lib/lock.py `valid`; a named id that breaks it is refused. If `items/<id>`, `archive/dropped/<id>` or `refs/factory/<id>` exists, the id
  is `<name>-2`, `-3`, ... An event says so. Nothing is refused or overwritten, so no file blocks the queue.
- Steps: `mkdir items/<id>` (claims the id) -> move the inbox file to `items/<id>/item.md` -> write the journal.
  Killed after the mkdir: an empty folder, ignored. Killed after the move: `item.md` without a journal is a
  queued item.

## Journal (lib/journal.py)
`items/<id>/journal.json`, written whole to a temp file and renamed over (a reader sees old or new).
```
{"item": id, "state": "running|stopped|held|done|migrated", "stage": "queued|checking-item|building|
 checking-work|finish-merge|finish-export|finish-pr", "started": time, "attempt": builder attempt, "tries": times
 this stage was started, "pid": site-run's pid, "child": {"pid", "started"} of a running session or null,
 "base": main the clone was made from, "tip": last checked bundle,
 "passed_sha", "kind", "held_reason", "taken": time, "from": "inbox/<file>", "ended": time,
 "pr_branch": push-pr, once pushed, "pr_url": push-pr, once its pull request is open,
 "scan_findings", "scan_sha", "scan_digest", "scan_count": push-pr, held scan-finding: the findings (at most 200),
 the commit, the hash and count of the full list (a waiver names the hash)}
```
Written before each stage starts, and at the end of a run. `running` and `stopped` are unfinished.

## Resume (on every `site-run <area>`)
Before taking a new inbox file the runner looks for an unfinished item whose lock is free and that has no
`drop.json` (checked again once the lock is taken: a drop may have begun in between). Then the sweep: it kills
the group of a recorded `child` that is still the same process (if `ps` cannot tell, it kills the group anyway
and holds the item `stuck`), and every process holding `locks/<id>.mark` (a child killed before it was recorded,
a setsid grandchild). A process found only by its cwd or a file in `work/<id>/` may be a person's shell or editor:
it is never killed; the item is held `stuck` with its pid and command in the record. So is one that will not die,
or a `ps`/`lsof` that fails, exits non-zero or prints what cannot be parsed: `work/<id>` is never made again while
an old process uses it. The same
sweep runs after every session of a run, and after every sandboxed command (lib/sandbox.py sweep, marker only: what the watch saw below the command, or what holds the marker, is killed; one started during the
command with only its cwd or a file in the run's folders is never killed, and the item is held `stuck` naming it).
A child is started stopped, recorded in the journal, then continued.
Then it redoes the last unfinished stage:

| Stage in journal | Redo |
| --- | --- |
| queued, checking-item | the item check (a new check record) |
| building (attempt n) | a fresh clone at `tip` (or `base`), the builder's attempt n with the saved reasons |
| checking-work (attempt n) | a fresh clone at `tip`, only the checker |
| `<core stage>/<name>` (an area's stage) | a fresh clone at `tip`, that stage and the steps after it (lib/stages.py); one after checking-work only if the journal's `checked` is `tip` (the checker passed it), else held `stuck`. A stage the site file no longer has, or an attempt started under another site file (the journal's `site_sha`): everything after building again, on the same commit. A held `needs-stage` item whose stage was removed is not waited for; an approval left unused is kept as `stage-approved-unused-<time>` at done |
| finish-merge | if main already contains `passed_sha`: done, nothing merged again; else the merge |
| finish-export | if the source's `factory/<id>` is already at `passed_sha`: done; else the export |
| finish-pr (push-pr) | if the journal has `pr_url`: held `pr-open` again; else the checks, the scan, the push (a branch already at `passed_sha` is up to date) and the pull request (an open one for the branch is reused if it is not a fork's and its head is `passed_sha`). Held `stuck` or `scan-finding` here with an unused approval for `passed_sha`: `site-run <area> <item>` tries again on that approval |

A stage started 3 times without ending (killed or stopped each time) is held `stuck` with a record. Before
holding for this or a time limit, the runner checks whether the checked commit is already merged (main contains
`passed_sha`) or exported (the source's `factory/<id>` is at it): then the item is done, not held.
`refs/factory/<id>` is reset to the journal's `tip` before a resumed build (a kill during a fetch leaves
nothing unchecked behind). A missing journal holds the item `stuck`, unless the home has no state at all (only `item.md`, and no
`refs/factory/<id>`: killed right after the take, a queued item). An unreadable journal or a missing item file
also holds it `stuck`.
A session's result is read by lib/claude_result.py and fails closed. Not logged in (exit 3): held `needs-login`
(this try not counted); the next run (after a login) redoes the stage. The plan's usage limit (exit 5): held
`usage-limit` with `resume_after` (the reset in the result, else 60 minutes on); no other item of the area runs
before then, and the first run after it redoes the stage. Any other failed turn (an API error, e.g. an outage
`529 Overloaded`): the run stops (exit 4, the item not held, `--all` takes nothing more), the next run redoes the stage
(counts a try, so a third start holds it `stuck`). An empty result, an error subtype or no result line: held
`stuck`. An answer that cannot be read as a verdict (exit 4): the item stays `stopped`, the next run redoes the stage
(counts a try). A session hold can also be run at once by name: `site-run <area> <id>`.
An unfinished item can also be named: `site-run <area> <id>`. A held or done one is not run again (a held
`needs-approval` one goes to finish only after `site-approve`; a held `needs-stage` one goes on only once
`site-approve <area> <id> --stage` has written `stage-approved`, naming the stage and the commit: the run notes it in the
journal's `stages_ok` and keeps the file as `stage-approved-used-<time>`; one for another stage or commit is kept as
`stage-approved-stale-<time>` and the item is held again); to run it again, put a file in inbox/.

## Time limits
Each stage has a limit in minutes: core defaults in core/ontology.yaml `stage_minutes`, a site's own in
factory.md (`stage_minutes.building: 30` under `settings:`). A stage that runs longer is stopped (its process group is
killed) and the item is held `stuck` ("time limit"). An inbox file older than `wait_hours` (core default,
factory.md may set it) is reported on every run and written once to `notify-outbox.jsonl`.

## Drop (site-drop, on the item home only)
Under the item's lock, first the same sweep (marker holders killed, a stopped child too; a process found only
by its cwd in the work clone, or an unreadable `ps`/`lsof`: refused, nothing changed). Then each step checked
before the next; a rerun repeats from the first unfinished one:
1 write `items/<id>/drop.json` (state `dropping`, the archive folder); 2 bundle `refs/factory/<id>` into
`items/<id>/item.bundle` and verify it names that ref and sha; 3 move a leftover `work/<id>` in;
4 delete the ref (compare-and-swap); 5 rename `items/<id>` to `archive/dropped/<id>/<time>`; 6 event
`dropped`, state `dropped`. inbox/ is never touched. A file put back in inbox/ is a new item (`<id>-2`).

## Migration (site-new, safe to rerun)
For each old item name found in `inbox/taken/<id>.md` or `runs/<id>-...`: make `items/<id>/`, move its
taken file to `item.md`, its records, check records, work archives (also old `work/<id>-work*.tar.gz`)
to `runs/`, and `runs/<id>.approved` to `approved`. Its journal comes from the newest run sidecar:
held (with its reason and passed sha) or done; with none, `migrated` (never resumed by itself).
Then what is left of `inbox/taken/`, `runs/` and `drops/` moves to `archive/layout-<time>/`.
Nothing is deleted; each move is a rename, and a rerun skips what is already moved.

## Dashboard: waiting on you and scores (lib/review_queue.py)
`factory-dashboard` shows, above the lanes, every held item with its reason and the exact next command (the
text the notifier sends, from `Event.next_command` in lib/notify.py, relative to the site's state folder: needs-approval `site-approve <area> <id>`; needs-review `read items/<id>/review/, then site-verdict <area> <id> pass (or send-back "<why>"), then site-run <area> <id>`; needs-person `commit on branch item-<id> in person/<id>, then site-run <area> <id>`; needs-stage `site-approve <area> <id> --stage, then site-run <area> <id>`; unclear `edit items/<id>/item.md, then site-run <area> <id>`; stuck `read items/<id>/runs/<record>, then site-run <area> <id> or site-drop <area> <id>`; time limit `read ...<record>, then site-run <area> <id>`; unreadable `read items/<id>/<file>`; usage-limit `site-run --all after <reset>`; needs-login `CLAUDE_CONFIG_DIR="$PWD/.factory/config" claude, type /login, then site-run --all`). The alert is sent after the run record is written and names it (`Record: .factory/items/<id>/runs/<record>`); one left "sending" is sent again by the next `site-run --all` pass; a notify lock that cannot be opened is printed and listed on the dashboard ("Alert not sent", from `<area>/.factory/notify-problems.jsonl`). Under
it, per site, the last 7 days (items whose journal ended `done` in that time): items done, done without help
(no held record, no resumed record, no send-back), send-backs per done item (journal `attempt` - 1), inbox
wait (`item.md` time to `taken`), held wait (a held record's end to the next record's start) and tokens per
done item (sum of the run sidecars). It reads only journals and run sidecars, through one reader
(`site_dirs()` says where). A file that cannot be read is listed
as "unreadable — check". Only ids, fixed words and numbers are shown, never a title or a record's text, and
everything is escaped. Needs-review and usage-limit rows come with their items. Each open friction proposal
(`lib/proposals.py` `peek()`, read only) is a row too: its id, `proposal: <kind>, seen <count>` and
`site-proposals <id>` (20 rows at most, then one "+N more" row); the blocked text and the suggestion stay in the
proposal file. The Discord board adds one line,
`Proposals: <n> open (site-proposals)`.
