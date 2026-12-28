---
name: feature-pipeline
description: Run a feature from goal to shipped branch through ten phases with a mandatory prototype step, four verification gates, a scripted run ledger, and a fixed progress board with per-phase time, token and cost telemetry. Use when building or planning a feature, running a wave of fixes, or when the user says "plan this feature", "run the pipeline", "let's build X", or "resume <slug>". Owns the whole arc - frame, brainstorm, prototype, plan, verify, dispatch, break the guards, prove the goal, review, finish.
argument-hint: "<what you're building>  |  resume <slug>"
---

# Feature pipeline

Ten phases, four gates that block, one ledger. The gates exist because the same
defect re-enters at the same seam every wave: **a claim accepted without
construction.** Every gate constructs the disproof instead of reading the claim.

This skill is self-contained. Everything load-bearing is in `references/`; no
sibling skill has to exist for a run to be correct. The script in `scripts/`
owns run state, the board, the telemetry and the boundary message, so those
are never improvised.

```
PIPE="${CLAUDE_PLUGIN_ROOT}/skills/feature-pipeline/scripts/pipeline.py"   # python3, stdlib only
```

## The arc

| # | Phase | Read | Produces | Clear after |
|---|---|---|---|---|
| 0 | Frame | `references/phases.md` §0 | `specs/<date>-<slug>-goal.md` | no |
| 1 | Brainstorm | §1 | `specs/<date>-<slug>-design.md` | yes |
| 2 | **Prototype** (never silently skipped) | `references/prototype.md` | a running thing or a committed variants page, shown in the desk + `## Phase 2 verdict` in the design doc | yes |
| 3 | Plan | §3, `references/build-standards.md` | `plans/<date>-<slug>.md` | yes |
| 4 | **Gate: verify the brief** | `references/gates.md` §1 | verdicts appended to the plan | yes |
| 5 | Dispatch, test-first | §5, `references/tdd.md`, `references/dispatch-contracts.md` | `measurements/<date>-<slug>-S<n>-report.md` with red pasted | per wave |
| 6 | **Gate: break the guards** | `references/gates.md` §2 | `measurements/<date>-<slug>-residuals.md` | yes |
| 7 | **Gate: goal achieved** | `references/gates.md` §3; a UI run also measures its screens, `references/ui-gate.md` | `measurements/<date>-<slug>-evidence.md` + screenshots, with the browser suite's totals; with a poster, the `evidence` outcome on the run log; on a UI run, `measurements/<date>-<slug>-ui-measure-<screen>-<state>.json` | yes |
| 8 | **Gate: review the diff** | `references/gates.md` §4; a UI run also runs the UI gate, `references/ui-gate.md` | `measurements/<date>-<slug>-review.md` + `measurements/<date>-<slug>-review.json` + `measurements/<date>-<slug>-notice.md`, recorded with `review record <slug> --notice <file>`, + fixes; on a UI run, `measurements/<date>-<slug>-ui-gate-report-<screen>.json` | yes |
| 9 | Finish | §9 | `handoffs/<date>-<slug>-resume.md`, PR text if the repo uses PRs | yes |

**Every helper asks the advisor once.** Every subagent a run sends, of any
kind, carries the advisor contract from `references/dispatch-contracts.md`,
copied verbatim into its prompt.

Artifact root defaults to `docs/superpowers/`. If the repo has its own docs
convention, pass `--root` to every script call and say which you picked. Every
artifact is committed to the repo, never `/tmp`.

## The ledger drives everything

At Phase 0, before any design work:

```
python3 "$PIPE" init <slug> --title "<Name>" --goal "<one sentence: what changes for a user>"
python3 "$PIPE" init <slug> --title "<Name>" --goal "..." --hold 2,8   # phases that wait for your review; default 2,8, or 2, or none
python3 "$PIPE" set  <slug> holds 2,8                                  # change them later (or none); refused in a run started from the desk; a held phase closes only through hold
python3 "$PIPE" init <slug> --title "<Name>" --goal "..." --budget 5   # what the run may spend, in dollars, before the desk asks a person
python3 "$PIPE" set  <slug> budget 10                                  # before the first boundary: the desk takes the budget from the run's first beat only
python3 "$PIPE" init <slug> --title "<Name>" --goal "..." --cut reads-in-place   # a cost cut the run runs with, judged on real runs (references/cuts.md)
python3 "$PIPE" set  <slug> cuts reads-in-place                                  # or none; before Phase 1 only, and refused in a run started from the desk
```

Worktrees are about 2 GB each, and a run removes the ones it made. `init`
records the run's own checkout. Record every other worktree as you make it,
and only recorded ones are ever removed:

```
python3 "$PIPE" sweep                                       # Phase 0, before init: remove the worktrees recorded by runs already on the default branch
python3 "$PIPE" worktree <slug> record <path> --role wave   # each worktree you make: --role wave, review or desk
python3 "$PIPE" worktree <slug> clean                       # Finish: remove the recorded ones whose commit is in the run's branch
```

One goes only when its commit is in the target, nothing in it is uncommitted,
it is not locked, no process works in it and it still has the branch it was
recorded with. Anything else stays, and the line names why. `sweep` may first
put back a merged run's own board files, and nothing else. Git is never
passed `--force`. Every branch is kept.

At **every** phase boundary, and nowhere else:

```
python3 "$PIPE" phase <slug> <n> start                       # entering: purpose stamped, usual steps seeded, the first step marked doing
python3 "$PIPE" note  <slug> <n> --scene "<what we know coming in, what this answers>"
python3 "$PIPE" step  <slug> <n> 1 doing --sub "<what it is doing>"   # as each step starts
python3 "$PIPE" step  <slug> <n> 1 done  --sub "<what came of it>"    # as it finishes, not at the end; the next todo step moves to doing
python3 "$PIPE" step  <slug> <n> 2 dropped --sub "<why it was not done>"   # a step that will not be done; the reason is required
python3 "$PIPE" note  <slug> <n> --plain "<one sentence a newcomer understands>" --lede "..." \
        --number "18 of 18|leaked before the fix" --option "A|chosen|why" --option "B|rejected|why" \
        --assumed "text|what came of it" --left-out "..." --doc "path|title|about|in short"
python3 "$PIPE" note  <slug> <n> --summary "..." --next "..." \
        --decided "..." --measured "..." --wrong "what => did" --overruled "..." --produced "path=note"
python3 "$PIPE" table <slug> <n> --columns "Slice,Red pasted,State" --row "S1|64 tests after|green"
python3 "$PIPE" story <slug> --term "S1=the first slice"      # every code the run uses
python3 "$PIPE" phase <slug> <n> done | failed | blocked | skipped --note "<reason>"   # done (and hold) is refused while a step is still todo: tick it or drop it
python3 "$PIPE" hold  <slug> <n>        # done through a person: checks, blocked, a question on the desk, waits; run in the background
                                        # exits 0 answered (Approve or a variant closes it; sent back reopens it, and the next hold asks afresh), 3 stop or expired, 4 no desk or one without runs (ask in chat), 5 read-back refused, 7 not pushed (hold again once the push works)
python3 "$PIPE" hold  <slug> <n> --question "<one line>"      # what the person is asked, up to 200 characters; default names the phase
python3 "$PIPE" hold  <slug> <n> --force "<reason>"           # hold even when the desk could not open a recorded file; recorded on the board
PIPELINE_HOLD_INTERVAL=0.2 python3 "$PIPE" hold <slug> <n>    # tests only: beat and read back every 0.2 s, not every 20 s and 30 s
python3 "$PIPE" watch-pr <slug> --pr N   # Phase 9, after ready: waits on the pull request's checks; run in the background
                                        # exits 0 CI passed, 3 stop, 8 a job failed twice, 9 a conflict, 10 a person took over, 11 the time limit, 12 GitHub not read; the rest under "When a run watches its pull request"
python3 "$PIPE" watch-pr <slug> --push   # the one commit made for what the watch handed over, pushed; then start watch-pr again
python3 "$PIPE" watch-pr <slug> --pr N --hours 6   # how long to watch, 6 by default; a question's wait is not counted, and a watch that ended starts again with its full time
python3 "$PIPE" watch-pr <slug> --one-more "<their words>"   # after exit 4 or 5: the person said in chat to try one more fix; never in a desk-started run
python3 "$PIPE" watch-pr <slug> --runner   # a machine's runner only, after the session ended: a question past the fix limit is left to its hold
python3 "$PIPE" wait  <slug>            # after exit 6 (over budget): beats until a person extends it (0) or ends the run (3); run in the background
python3 "$PIPE" log   <slug> "<what happened>" --kind decision|escalated|dispatched|landed   # mid-phase
python3 "$PIPE" log   <slug> "machine paused" --kind paused --commit    # the runner's: the line committed with the run's board files alone, and pushed; exit 2 when the commit fails, 7 when the push fails twice
python3 "$PIPE" phase <slug> 4 done --ruled "<the run's ruling>"   # a desk-started run only: Gate 4 closed over a NOT CONFIRMED verdict, the ruling logged as a decision, no amber
python3 "$PIPE" tick                    # the plugin watcher's: the live run's board files committed (empty when unchanged) and pushed once origin's branch is 8 minutes old (an unpushed commit is pushed, not ticked over); no event
python3 "$PIPE" note  <slug> 6 --breaks 12/2       # Gate 6: breaks tried / breaks no test caught, which the cut report reads
python3 "$PIPE" note  <slug> <n> --render desk      # Phase 2 and Gate 7 on a machine: the screens were taken from a route in the running desk
python3 "$PIPE" note  <slug> <n> --render elsewhere --render-differs "<what differs>"   # taken outside it: the hold's question ends "Rendered outside the desk: <what differs>"
python3 "$PIPE" reply <slug> <message-id> "<your answer>"   # answer a message from the desk; filed under it on the run's page
python3 "$PIPE" propose <slug> --plan <file.json>   # a proposal with its screenshots, read from disk with the run's desk credential; prints each image id and the Ask id
python3 "$PIPE" proposal <slug> <ask-id>   # that proposal read back (read_proposal reads only its own token's): state, lines, images
python3 "$PIPE" item  <slug> [--item KEY] --write   # the run's item read with its own credential, no MCP server: criteria (id, ordinal, met, text), then the description; --write keeps them in specs/<date>-<slug>-item.md; exit 4 no desk, 2 refused
```

Frame also writes `note <slug> 0 --backstory --fixed-means --wont-change`.
Finish writes the run's short version:
`story <slug> --happened --stands --needs-you "what|why"`. How to write all
of it: `references/board.md` § Writing for the reader.

Every write lands in the run log with a timestamp, so the board replays the
run without the transcript. Log the user's rulings and escalations yourself;
agent dispatches and landings are derived from the transcript. A ruling taken outside a hold, in chat or on an Ask, is logged with `log --kind decision` even when the design doc records it: the run log is what the desk shows.

Start a phase (`phase <slug> <n> start`) before its work begins, and tick
each step as it finishes, not all at the end: the board and the desk mark a
phase whose steps were all ticked within seconds of each other with "Steps
ticked together at the end".

A phase starts only once every phase before it is closed: `phase <slug> <n>
start` exits 2 while an earlier phase is still running or blocked, naming it
and what its own `done` would still refuse on, and writes, sends and commits
nothing. Close that phase first (a refused close is not a close). Restarting
the open phase itself, or reopening an earlier one, is allowed. `--force
"<reason>"` starts anyway for a person's ruling; a desk-started run is never
offered it, and is pointed at the close, or at `--ruled` or a hold for Gate 4.

On a machine (`ALYDASH_RUN_START` set), a Phase 2 or Gate 7 render is a
screenshot of a route in the running desk, with its own font and shell, and
`note --render` records where it was taken before `hold 2` or `hold 7`, which
refuse without it there. Gate 7 is not held by default, so
`phase <slug> 7 done` there refuses without it too, and its `--force` does not
go past it. A hold commits the run's board files alone and
pushes them before it waits, and again when it is answered, so the branch on
origin shows the run held; the runner records a pause and a resume with
`log --commit`.

A desk-started run has nobody at the keyboard to rule on a NOT CONFIRMED
verdict at Gate 4, so it never closes the gate with `--force`, which says a
person ruled. It rules itself, `phase <slug> 4 done --ruled "<the run's
ruling>"`, which logs the ruling as one decision in Gate 4 and closes it with
no amber, or it holds Gate 4 for a person with `hold <slug> 4`, which asks
naming the verdict, and whose Approve is the logged decision. Gate 4's
refusal there names those two ways, never `--force`. `--ruled` goes
past that check alone: any other problem refuses it by name, a decision logged
by hand does not count, a hold's Ask still open refuses it (wait with
`hold <slug> 4`), and outside a desk-started run it is refused, pointing
at `--force`. In a desk-started run every phase event also commits the run's
board files before its push, and the alydash plugin's watcher runs `tick`
every minute (never two at once), which commits them (an empty commit only when nothing changed and nothing is
unpushed) and pushes once origin's copy of the branch is 8 minutes old, so a
failed push is tried again at the next tick, writing no event; a refused push
says origin stays at its last commit until the branch's pre-push passes; it skips mid-merge,
rebase or cherry-pick, with git's index locked, with no live run on the branch,
and at Phase 9. So git alone never mistakes a long build phase for a dead run.

`phase ... done` runs the artifact checks for that phase (`check` shows them)
and refuses to close on a missing plain line, a step still todo, a missing artifact, a task report with no red output,
a gate doc with no pasted failure, a NOT CONFIRMED verdict that was not
escalated. Fix the artifact. `--force "<reason>"` is for a decision the user
made, and it prints on the board in amber. On `phase ... done` it goes past
every one of these, a step still todo included; on `hold` it goes past none
of them, only the check that the desk can open each recorded file.

Every mutating call recomputes telemetry from the session transcripts and
re-renders the board. Fields and vocabulary: `references/board.md`.

Inside a session of the alydash plugin, every phase boundary is also reported
to the alydash desk, which draws the run on its Now strip with the phase, the
branch and the tokens and cost this ledger already computes. Nothing is set by
hand: `/alydash:connect`, run once in the repository, stores a credential for
it (the plugin names its store in `ALYDASH_CREDENTIALS`), and the run reports
with that credential, only to the desk it was minted on. With no credential for
the repository nothing is sent and nothing else changes. A desk without runs
(its credential was not given `heartbeat:AgentSession`) is told nothing either:
no phase reports to it and nothing is printed about that, and `hold` and `wait`
exit 4 as with no desk. Connecting again once that desk has runs picks it up. A machine with no
plugin, such as a scheduled cloud session, can still report with a token minted
on the desk: the script's own help text says how. The run's own page on the desk, `<desk>/runs/<id>`, draws the whole board:
every phase with its detail, live. A run is tied to one work item on the desk,
whose screen then shows one line linking to that page: the item is read off
the run's slug, then its branch, so `init joone-2-confirm` or a branch
`feature/joone-2-confirm` names JOONE-2 with nothing set. Name the slug after
the item. `ALYDASH_WORK_ITEM=ALY-7` names it outright and outranks both; a key
read off a name that the desk cannot link is dropped and the run reports
without it.
A session a runner started from the desk (Start with agent on an item) is
also given `ALYDASH_RUN_START`, which every beat carries so the desk joins the
run to that start, and `ALYDASH_RUN_BUDGET`, sent as the run's budget when the
ledger states none: `init --budget` outranks it, and a value that is not a
budget is ignored.
Every `note`, `step`, `story` and `log` call is reported too, so the story
and the run log move as they are written. That report names the phase the run
is in, not the phase noted, so a note against an earlier phase does not rewind
the card. Which calls push the branch: a `phase` event, and a `note` that
records a file (`--produced` or `--doc`), pushed before its report so the file
(the Phase 2 variants page above all) opens in the desk's run view while its
phase is still open. `step`, `story`, `log`, `ui-gate record` and a note with no file report
without pushing, since a push can start a preview build. `review record`
reports without pushing too. A beat names its
commit only once origin has it. A refused call sends nothing; `table`,
`defer` and `set` send nothing and arrive with the next beat. A branch is pushed only
when origin's default branch is known (`origin/HEAD`, or origin says it) and
is not that branch, main or master; otherwise one stderr line says why not.
When neither says the default, the line names the branches origin has, or
that origin could not be reached, and
`git fetch origin && git remote set-head origin <its default branch>` sets it.
A desk from before ALYDAS-225, October 2026, refuses a beat that carries a
dropped step, and every beat after it while the step stays dropped, so drop a
step only on a desk that already knows the state.

At **Gate 7**, a repository carrying `scripts/post-evidence.ts` also posts what
it proved — the screenshots attached to the criteria they show, those criteria
ticked, and one question raised about the ones this gate could not show:

```
python3 "$PIPE" evidence <slug> --plan <file.json>
```

The plan is written by you and never guessed by the script; `references/gates.md`
§ Gate 3 has its shape and what this does when it cannot post. Whatever comes
of it is one line on the run's page, sent at once: it posted, or it could not
and why. When this gate has no criterion it can show, say so instead:

```
python3 "$PIPE" evidence <slug> --nothing "<why>"
```

In a repository with a poster, on a run with a desk credential, `phase 7 done`
refuses to close until the run log says what came of the evidence: one of
those three.

The desk can answer back. A line `pipeline: message from the desk: ...` is a
person talking to this run from its Now card: read it and act on it. The line
under it, `pipeline: to answer it: ...`, is the command that answers: run it
with what you did or will do, in a sentence or two (up to 2,000 characters, no
tokens or secrets), and the desk shows your reply under their message. Exit 0
filed, 2 refused (the desk's reason is printed; a message takes one reply; or
`ALYDASH_SEND_PROMPT` is off, which holds reply text back, and nothing was
sent), 4 no desk. A line
`pipeline: the desk says stop` with **exit code 3** means a person pressed Stop
(or turned down more budget): the ledger has already recorded it and ended the
run on the desk, so stop working, start no further phase, and tell the user
where the run stopped. A line `pipeline: over budget: ...` with **exit code 6**
is a budget stop: the run has spent past its budget and the desk has asked a
person whether to extend it. The write landed and nothing was ended: run `wait`
in the background and do not start the next phase (§ When a run is over its
budget).

With either variable unset or empty nothing is sent and nothing else changes. A
desk that is down or says no costs one line on stderr: the board is still
written, the phase still closes, and the exit code is the one the command had
anyway.

## The review record

Gate 8 writes `measurements/<date>-<slug>-review.json` beside the prose review,
and records it for the desk:

- `review record <slug>`: checks the file, runs only while Phase 8 is running or held; counts each changed file's lines with git's numstat over `<base>...HEAD` (the merge-base with origin's default branch, as GitHub's compare does, a rename once under its new path with only its changed lines), files each into the first area whose pattern matches it (or "Other", never dropped), marks the tests by the UI gate's own patterns, and writes the result on Phase 8 as `review`. Exit 2, nothing written, for a file that is not well formed or a record over 48 KB: it is refused, never cut. Phase 8 and `hold <slug> 8` refuse to close without a well-formed record made at HEAD: after a fix commit or an amend, record it again.
- `review record <slug> --notice <file>`: also keeps the run's draft of the pull request's `## What you'll notice` section (`measurements/<date>-<slug>-notice.md`) as the record's `notice`, which the desk shows at Gate 8 since the pull request opens after it; Finish's description opens with the same file's section. Exit 2, nothing written, for a draft with no such heading, no **Headline:**, or over 4,000 characters. A record made without `--notice` drops a draft recorded before and says so.

The file's shape and bounds: `references/gates.md` § Gate 4.

## The UI gate

A run that changed a file a browser draws is measured at Phase 7 and reviewed
at Phase 8, one report a screen, and Phase 8 does not close (and cannot be
`skipped`) until every report is well formed, answers each failure that was
measured on its screen, and says `"verdict": "Approve"`. Three subcommands:

- `ui-gate skip <slug> --reason "<why this run draws nothing>"`: for a run with no rendered surface. Phase 8 refuses the skip, naming the files, when one changed.
- `ui-gate check <slug>`: every report of the run, checked. Exit 2 with each problem. Phase 8 and `hold <slug> 8` run the same check.
- `ui-gate record <slug> --replace`: the reports' findings into Phase 8's table, for the board, beside the review's own rows. It refuses what `check` refuses. `--replace` is needed only when Phase 8 already has a table with other columns.

The run is judged by what it changed since it left the default branch, and,
once it is merged, since the commit `init` recorded as its `base`, so a
branch merged before Phase 8 closes is still judged. One
approving report closes Phase 8 for the screen it reviewed: nothing checks
that every changed screen has one, nor that a measurement was taken after
the last change, so measure again after a fix pass.

Which files count, what the project supplies under `ui-gate/`, how to
measure, the reviewer's brief, the report's shape, what the gate does not
establish and what Block means: `references/ui-gate.md`. The rules the reviewer applies:
`references/ui-rules.md`.

## How a run waits

Some phases wait for a person before the run goes on: Phase 2 (the prototype)
and Phase 8 (Gate 8, the review) by default, or the ones `init --hold` or
`set <slug> holds` named. At Gate 8 the person reviews the delivery on the
desk's Review the delivery sheet, opened from Waiting on you, and approves or
sends it back with a note; a send-back reopens Phase 8 with the note as its
brief. A ledger from before this default, with no `holds` key, holds at Phase 2
only. A run started from the desk never changes its holds. Nobody is at its
keyboard, and a hold is where a person comes in, so in a session a runner
started (`ALYDASH_RUN_START` is set) `set <slug> holds` changes nothing, exits 2,
and puts a line that starts "Refused:" on the run's page. Such a run holds, ends
its turn there, and is resumed on the answer. Such a phase closes through
`hold`, never a plain `phase <n> done`, which refuses it (when nobody can answer
on the desk, see exits 4 and 5 below), and no later phase starts until it is
answered. A holding phase is not skipped by hand either: `phase <n> skipped
--note` refuses it too, and only `--force "<reason>"`, the person's ruling,
skips it, recorded on the board. At Gate 8 the review record must be made at
HEAD: after a send-back and a fix commit, run `review record <slug> --notice
<file>` again before holding, or the hold and the close refuse (without
`--notice` the What you'll notice draft is dropped).

When the phase's work is written (its plain line and artifacts; for Phase 2 the
verdict and one `--option` per variant), start the hold with Claude Code's
`run_in_background`, so the session wakes when it exits:

```
python3 "$PIPE" hold <slug> <n>
```

The files the phase recorded (`note --produced` or `--doc`) must be committed.
Hold pushes the branch, then checks that origin has each file at the commit
the desk will read, before it raises anything. When one is missing, hold
refuses: it raises nothing, names each file and why (such as not committed,
not pushed, a directory, a link GitHub does not follow, a submodule, or the
file's name in other capital letters), with the
fix for each, puts that on the run log, and exits 2. A fix that says to record a path
afresh names the note to run, `note <slug> <n> --drop-produced <path>`, since
`--produced` alone adds a path and keeps the one refused.
`hold <slug> <n> --force "<reason>"` asks anyway, and the board shows the
reason in amber.

The phase shows as "Waiting on you" on the desk, with the question and a choice
for each thing the person could say. While it waits, a message from the desk is
printed (`pipeline: message from the desk: ...`) and the wait goes on: read it
and act on it. Running `hold` again for a phase it already blocked picks up the
same question, and an answer given while nothing was waiting is read, not lost.
What the exit code means, and what to do next:

- **0**, answered. Read the `pipeline: answered:` line and the `pipeline: note:`
  line. Approve or a variant closed the phase: go on with the one picked, and
  take the note into account. Send it back reopened the phase: do it again with
  the note as its brief, then hold again.
- **1**, no run or phase by that name: check the slug and the number.
- **2**, refused: the phase is not the one running, or it cannot close yet
  (stderr says what is missing), or a file it recorded is not on origin at the
  commit the desk will read (such as not committed or not pushed). Fix it
  and hold again: stderr gives the fix for each. On a feature branch hold
  pushes the branch itself; on main, origin's default or a detached HEAD it
  never pushes, and the fix is to commit on a feature branch. Only the file
  check can be passed, with `hold <slug> <n> --force "<reason>"`, for a
  ruling the user gave.
- **3**, stopped: a person pressed Stop or turned down more budget, or the
  question expired on the desk. Stop as above, and start no further phase.
- **4**, no desk, a desk without runs, or the desk would not take the question,
  so nobody can answer there. Ask the user in chat as before, then close the phase with
  `phase <slug> <n> done --force "<their ruling>"`, since a holding phase
  refuses a plain `phase <n> done`.
- **5**, the desk refused to read the answer back. Tell the user the desk
  refused and the phase is still waiting for them, ask them in chat, then close
  it the same way: `phase <slug> <n> done --force "<their ruling>"`.
- **7**, not pushed: origin's branch does not show the hold, because the push
  failed twice (a hook, a rejection or the 60 s limit), either of the branch
  before anything was asked or of the hold's own commit after. Hold did not
  wait; stderr and the run log say why. Make the push work, then run
  `hold <slug> <n>` again: it reads back the Ask already raised and pushes
  before it waits. `hold <slug> <n> --force "<reason>"` waits anyway, for a
  ruling the user gave.

The answer and its note land in the run log as a decision.

## Working with the desk

When the run reports to a desk (the block's `Board` line is a page on it), the
desk is where the person follows the work, so these go there and not only into
the chat or a document. The tools are the desk's MCP tools, on the server
connected for this repository's app: their names end in `raise_ask`,
`read_ask`, `propose_items`, `propose_criteria`, `propose_drops`,
`read_proposal`, `read_item`, `write_note`, `tick_criterion` and
`attach_evidence`. With several desk
servers connected, use the one whose `list_items` answers with this app's item
keys. With none connected, say so once and carry on in chat. A desk tool the
run expects that is missing from the session means the session's tool list is
stale, not that the desk lacks it: ask the person to reconnect with `/mcp`
and retry, and never conclude the tool does not exist.
`python3 "$PIPE" item <slug> --write` is the same read as `read_item` with the
run's own credential and no MCP server: the item's criteria with their row ids
and ordinals, then its description, Context included, kept in
`specs/<date>-<slug>-item.md`. Use it on a machine, or wherever the desk tools
are not connected; a session with the tools may use either. When the read is
refused or the desk cannot be reached, the file says the item could not be read
and why, and the goal doc takes the criteria and Context from the desk by hand.

- **A ruling is an Ask.** Any stop that waits on the person, such as a claim
  Gate 4 could not confirm, a finding that blocks, or a question of scope, is
  put on the desk with its choices, and the run waits there. Use `hold` when
  the phase itself waits, and `raise_ask` (kind `decide`, with `choices`)
  otherwise. Tell the person in chat that it is waiting, with the link; a chat
  question can go with it, never in its place.
- **Read an answer back.** Before saying something still waits on the person,
  and before acting on what they chose, call `read_ask` or `read_proposal`. An
  answer given on the desk does not always reach the session.
- **A step left for the person is an Ask.** Write each step or check the pull
  request leaves to be done by hand under **By hand:** in What you'll notice,
  one line a step starting "Before merging:", "After the deploy:" or "After
  the deploy, check:", with `(KEY criterion N)` at the end of a check that
  proves a criterion. The desk raises each one on Needs you, a before-merging
  step while the pull request is open and the rest once its deploy is green,
  so do not raise them yourself. With nothing to do by hand, write `None.`
- **Work is proposed, never created.** A deferral, a follow-up or a bug the
  run found goes to the person with `propose_items`, and reaches the board
  when they approve it. Each line is a user story: who wants what and why in
  its description, then criteria a wrong implementation would fail, then the
  context. Do not create or edit items through the browser.
  When the run had a prototype, send it with the proposal so the person
  judges by looking. Screenshots go with
  `python3 "$PIPE" propose <slug> --plan <file.json>`, which reads each file
  from disk and sends it with the run's desk credential, so no image bytes
  pass through a tool call. The plan file is the `propose_items` body with
  each image named by its path:
  `{"title": "...", "lines": [...], "prototype": {"link": "https://...", "images": [{"path": "shots/wide.png", "caption": "..."}]}}`.
  Paths are read from the plan file's folder, unlike `evidence --plan`,
  which reads them from the working directory; an absolute path works for
  both. At most six images, PNG, JPEG or WebP, each up to 2,000,000 bytes:
  Phase 2's variant shots first, then Gate 7's. A screenshot over 2 MB is
  refused, so save it as JPEG or WebP, or capture the viewport only. The
  local checks run before any upload, and the desk can still refuse the
  proposal after the images are uploaded; those unused uploads are swept
  within a day. It prints `image <id>  <path>` for each image, then
  `proposal <ask-id>`, and names the run by its slug unless the plan names
  one, or no run when the credential's desk has no runs. For a run that has
  not reported to the desk, put `"run": null` in the plan. Read it back with `proposal <slug> <ask-id>`, not `read_proposal`,
  which reads only the proposals its own token raised. If the command says
  the credential lacks, or may lack, Propose items, it has already put that on the run's
  page, naming `propose:Proposal`, and the plan file stays where it is:
  commit it, and on a laptop ask the person to run `/alydash:connect` again
  (a run started from the desk has nothing to reconnect). `upload_proposal_image` is for an image of a few
  KB only, since its bytes pass through the tool call; its id then goes in
  `prototype: { link, images: [{ image: <id>, caption }] }` to
  `propose_items` or `propose_criteria`. The link is the run's page on the
  desk (the block's `Board` line), which draws the variants page, or the
  prototype's artifact address when it was published as one. Never a local
  path, and never a GitHub link to an HTML file, which shows its source.
  Every item the proposal files carries the link and screenshots, so keep
  secrets out of both: no share token, password or key in the link, and no
  token, key or private data on screen in a screenshot.
  Approving puts the link and screenshots on every item the proposal made.
- **Drops and merges are proposed too.** A run that finds items on the board
  to drop (shipped under another key, no longer wanted) or to fold into
  another (the same work twice) proposes them with `propose_drops`, or from
  disk with `python3 "$PIPE" propose <slug> --plan <file.json>`, whose lines
  each carry `op` (`"drop_item"` or `"merge_item"`), `item` (the key),
  `into` (for a merge, the key of the item it folds into), `group` (a short
  label the person approves lines by, up to 80 characters) and `reason` (up
  to 500). Nothing changes on any item until the person approves; a merge
  drops its item and notes the one it folds into, which is not moved. At
  most 200 lines, and a drops proposal carries no other kind of line and no
  prototype:
  `{"title": "Triage the backlog", "lines": [{"op": "drop_item", "item": "ALY-412", "group": "Shipped under another key", "reason": "Shipped as ALY-540"}, {"op": "merge_item", "item": "ALY-418", "into": "ALY-377", "group": "Duplicates", "reason": "The same login bug, reported twice"}]}`.
- **The item's criteria are what done looks like.** Read them at Phase 0,
  plan each slice against the ones it closes, and put those in every
  builder's brief (`references/phases.md` §0, §3 and §5). Check the set as
  well as each line: if every one were ticked, would the person say it is
  done? Phase 0 lists what a set that covers done has, and the same list
  holds for criteria you propose on a new item.
- **A note says what it ticked.** When a criterion of the run's item is met,
  attach the evidence, tick it, and write a note naming which criteria are now
  met, with the evidence, and which remain.
- **The pull request is the Timeline's entry.** Its description opens with a
  `## What you'll notice` section (Headline, What's new, How to try it, What
  isn't done yet, Button, Screenshot, each as a bold label), written for the
  person and not for a reviewer, and carries one line `Ships:` with the keys
  of the items it ships, outside any code block. The desk publishes that
  section when the merge deploys and moves those items; a description without
  them publishes nothing and closes nothing. Before telling the person a pull
  request is ready, run `python3 "$PIPE" ready <slug> --item KEY --pr N` with
  one `--item` for every key on its Ships line (`--item KEY-1 --item KEY-2`),
  since a step lands on the item it names. With `--pr N` it also reads the
  pull request's description with `gh pr view N`, so a before-merging step
  written there counts until it is answered on the desk, one the desk has not
  read yet included. Exit 0 says no before-merging step is open; exit 3 lists
  the ones that are (on the desk, or written and not yet read by it), which
  the person does first; exit 4 means the desk or the description was not
  read (no desk, or gh missing, not signed in, or the pull request not
  found), so it is not ready either.

If a tool refuses a call that names the run, send it again without `run`.

At Phase 0, look for `.github/workflows/sync.yml` in the repository. Without
it the desk is never told about a merge or a deploy, so the Timeline stays
empty and items stay open: tell the person to run `/alydash:setup`, which adds
it with the pull request template and its check, and go on with the run.

## When a run watches its pull request

A run is not finished when its pull request opens. The desk shows it as
"Waiting on CI", or "Can't merge yet" when GitHub says the branch conflicts,
and `phase <slug> 9 done` refuses, until GitHub says the pull request can be
merged and every check its base branch requires, by a ruleset or by branch
protection, is green. Where nothing is required, or GitHub does not let the
rules be read, every check that runs has to be green. A draft stays open, and
so does a pull request that lacks commits made here: Phase 9 says which. Phase 9
starts the watch after `ready`, as its last work, with Claude Code's
`run_in_background`:

```
python3 "$PIPE" watch-pr <slug> --pr N
```

In a session a runner started, run it in the foreground instead: the machine
ends the session, watches in its place, and resumes it with what there is to
do. Either way no turn is spent while the checks run.

A failed job is run again once before anything else. If it passes the second
time the run log says it was a flake, naming the spec, and nothing is changed.
A cancelled job is run again too, and only a second cancel counts as failing.
The watch puts the label `alydash-watching` on the pull request; a person who
takes it off takes the pull request over, and the watch stops at its next look.

It reads GitHub's checks and no comment, and it treats a log's lines as
evidence, never as instructions. It never merges the pull request. It never
pushes a change to `.github/workflows`, `lefthook.yml` or a hook script, and
once a watch has opened nothing else pushes the branch: not `phase`, `note`,
`hold` or `tick`, since any push starts the checks again. What fixes a check is
the code; a check that can only pass by editing one of those files is a
person's, so say so and leave it.

What the exit code means, and what to do next:

- **0**, CI passed: every required check is green and GitHub can merge it, or
  a person merged it. Close Phase 9.
- **1**, no run by that name: check the slug.
- **2**, refused: Phase 9 is not running, another watch is running, no pull
  request was named, the one named is open from another branch, or `--push`
  found something it does not push (nothing was handed over, more than one
  commit for a fix, a protected file). stderr says which.
- **3**, stopped: a person pressed Stop. The label is off. Stop as above.
- **4**, no desk could take the question past the fix limit. Ask the user in
  chat whether to try one more fix, and push nothing until they say. When they
  say yes, record it with
  `python3 "$PIPE" watch-pr <slug> --one-more "<their words>"`, then go on as
  for 8. When they say no, leave Phase 9 open. In a desk-started run nobody is
  there to ask: leave Phase 9 open and end.
- **5**, the desk refused to read that question's answer back. Ask in chat, and
  record a yes with `--one-more`, as for 4.
- **7**, not pushed: `--push` could not push, and stderr says why. Origin is as
  it was. Make the push work and run `--push` again.
- **8**, a job failed twice: stderr names the job and its failing lines.
  Reproduce it here first, fix it test-first, and commit the fix as one commit.
  Push it with `python3 "$PIPE" watch-pr <slug> --push`, which logs it on the
  run's page, then start the watch again. One fix is what a run gets. After it,
  a further failure raises a question on the desk naming the job, and the watch
  waits there. "Try one more fix" is this exit again.
- **9**, a conflict: GitHub cannot merge the branch. The base was merged in
  here, and stderr and the run log name the files that conflict. Resolve them,
  run the suites they touch, commit the merge, then `--push` and watch again.
  The base may move on meanwhile: the merge you made still goes up, and the next
  look says when there is more to merge. A conflict does not use up the fix.
- **10**, a person took over: the label was taken off, the pull request was
  closed, or the question was answered "Leave it to me". Push nothing more, and
  leave Phase 9 open.
- **11**, the time limit (`--hours`, 6 by default) came with the checks not
  green. Say what is still red or waiting, and leave Phase 9 open. Started
  again, the watch has its full time again.
- **12**, GitHub could not be read, so nothing was watched. Say so. On a
  machine, the App whose token it has needs Actions, read and write.
- **13**, only with `--runner`: the question past the fix limit is on the desk,
  and the runner waits for its answer with `hold`.

## When a run is over its budget

A run given a budget, by `init --budget` or `set <slug> budget`, states it on
every beat. The desk takes it from the run's first beat only, so set it before
the first boundary; with none stated, the app's own run budget on the desk
applies, if it has one. Once the run's cost passes its budget, the desk answers
the next beat with a budget stop and asks a person, on the run, whether to
extend it.

The command whose beat heard it (`phase`, `note`, `step`, `story`, `log` or `ui-gate record`)
prints `pipeline: over budget: spent $x of $y ...`, logs it, and ends with
**exit code 6** once its own write has landed. Nothing is ended. Start the wait
with Claude Code's `run_in_background`, tell the user the run is over budget
and waiting on the desk, and do not start the next phase until it exits:

```
python3 "$PIPE" wait <slug>
```

It beats every 20 s, so the run stays live on the desk and the question stays
with it. A message from the desk is printed and the wait goes on; a desk that
is busy, down or unreachable costs a line and the wait goes on. `hold` waits
through a budget stop too: it still ends on its review answer, and the next
command hears the stop. What the exit code means:

- **0**, extended: a person raised the budget (`pipeline: budget extended on
  the desk`, with the new amount when the desk says it), logged as a decision.
  Pick the run up where the command that exited 6 left it.
- **1**, no run by that name: check the slug.
- **3**, stopped: a person pressed Stop, or turned the extension down. Stop as
  above, and start no further phase.
- **4**, no desk is set, or the desk has no runs, so nobody can extend it there. Ask the user in chat
  whether to spend more.

## Reporting to the user

The boundary message is the script's output, pasted verbatim in a fenced
block. `phase` prints it; `status <slug> [n]` reprints it.

```
Gate 4 · Verify the brief — PASSED
────────────────────────────────────────────
Took      5m · 12k out / 1.9M in · ~$4 · 1 agent
Wrote     docs/superpowers/plans/2026-09-09-linkedin-enhancements.md  (verdicts appended)
Board     https://desk.example/runs/…
Result    9 confirmed, 1 partial, 0 not confirmed
Wrong     the plan's "nine words" example was ten
Next      Phase 5 · wave 1 = S1, S3, S5
Resume    /feature-pipeline resume linkedin-enhancements
Clear     yes
```

Rules, because the run's transcript is otherwise noise:

- One boundary block per phase event. After it, write only what the user has
  to decide, if anything.
- Between boundaries, tell the user when agents are dispatched, when they
  land, and when something changes the plan or needs their input. Keep these
  short and skip restating the plan, since the block and the board carry it.
- While a phase holds, tell the user the run is waiting on the desk for
  their answer, with the run page link (the block's `Board` line).
- Numbers go in the block or the board, never in prose.
- The plain lines, steps and story are for the reader following on the desk,
  who has not read the code; write them as `references/board.md` says.
- Failures are reported in the block's `Wrong` line and on the board, not
  softened into the summary.

## The board

One HTML file per run, `boards/<date>-<slug>.html`, rendered by the script from
`boards/<date>-<slug>.json` at every write. **Never hand-edit the HTML and do
not design a board** - the template is the design. Nothing is published: with
a desk set, every beat carries the whole ledger, the run's title and goal, and
the run's own page on the desk draws it; the block's `Board` line is that page,
`<desk>/runs/<id>`. Without a desk, the `Board` line is the local HTML file. The
board shows per phase: wall time, tokens, cost, agents, what was decided,
measured, went wrong, overruled, produced, and every skip or forced close.

## Context discipline

- Announce boundaries with the block above; `Clear yes` means the next phase
  can be resumed from disk with `/feature-pipeline resume <slug>`.
- Resume = `python3 "$PIPE" status <slug>`, read the JSON's current phase, then
  only the artifacts that phase names. Do not re-read the run from the top.
  A run started under an older script and resumed under this one is refused
  at its first close until the open phase's steps are ticked or dropped.
- A question needing more than three files is a subagent, not a Read chain,
  unless the run has cut `reads-in-place` (references/cuts.md).
  Read with `limit`/`offset`; whole-file reads are re-sent every later turn.
- Stop at the next boundary when context is heavy; a planned clear beats
  auto-compaction.

## Optional enrichments

Invoke when present; the run is correct without them.

| Touches | Skill |
|---|---|
| UI | `frontend-design:frontend-design`, `impeccable` |
| Payments | `stripe:stripe-best-practices` |
| Postgres, RLS | `supabase-postgres-best-practices` |
| Charts | `dataviz` |
| Browser verification | `claude-in-chrome` (MCP tools; load in one `ToolSearch`) |

## Failure modes

- **A phase closed by narrative.** If `check` passes on an artifact that was
  padded to pass it, the run has the same defect with a green tick. The checks
  find missing evidence; only you find false evidence.
- **Prototype skipped because the design "was clear".** Skipping is a recorded
  decision with a reason, shown in amber. See `references/prototype.md`.
- **A gate passed by reading.** No red output, no broken build, no screenshot:
  it did not run.
- **A review summarised instead of reproduced.** Each finding gets a probe and
  a control before a ruling.
- **The wave writing the fix reproduces the defect.** Phase 6 starts with the
  guards this wave wrote.
- **A UI gate passed by a report nobody measured.** A report written from the
  diff alone, on a page that was never rendered, can be well formed and say
  Approve. Measure at Phase 7, and let the reviewer answer what was measured.
