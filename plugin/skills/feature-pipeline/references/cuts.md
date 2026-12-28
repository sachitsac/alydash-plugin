# Cost cuts

A cost cut changes one instruction of this skill for a whole run, so the run's
cost can be set beside runs that did not have it. A cut is not adopted because
it looks cheaper: it is judged on real runs, and dropped when the work got
worse.

## The cuts

| Id | Title | Phases | What it changes |
|---|---|---|---|
| `reads-in-place` | Builders read a handful of files themselves | 1, 3, 5 | Without it, a question needing more than three files is a subagent, and Brainstorm pushes reading into subagents. With it: read up to about ten files yourself, with limit and offset; send a subagent only for a sweep wider than that. |

The table in `pipeline.py` (`CUTS`) is the source: its title is what the run's
page shows, and its instruction is what `phase <slug> <n> start` prints, one
line `Cut <id>: <instruction>`, at the start of each phase the cut touches.

## Switching one on

Name it when the run starts, at Phase 0:

```
python3 "$PIPE" init <slug> --title "<Name>" --goal "..." --cut reads-in-place   # repeat --cut for more than one
python3 "$PIPE" set  <slug> cuts reads-in-place                                  # or none; before Phase 1 only
```

The ledger keeps the ids in `cuts` (`[]` when none), and every beat sends them
with their titles, so the run's page says which cuts it ran with. `set` is
refused, exit 2, once Phase 1 has begun: a cut is judged over a whole run, and
one switched on halfway would be judged on work it never touched. A run
started from the desk keeps the cuts it was started with, as it keeps its
holds: `set` is refused there, and the run log says what was tried. An id
that is not in the table is refused, exit 2, naming the ones there are.

While a cut is on, the lead copies each active cut's instruction into every
builder brief (`dispatch-contracts.md`), so the builders work the way the cut
says.

## How a cut is judged

`pnpm cuts:report` in alydash reads the finished runs and sets each cut's runs
beside recent runs without it: tokens and list-price cost per run and per
slice, Gate 6 missed breaks and Gate 8 findings per slice, and later fixes to
what each run shipped. Gate 6's count comes from
`note <slug> 6 --breaks <tried>/<missed>` (`gates.md` § Gate 2): tried = breaks
tried, and missed = breaks the tests as they stood at the start of Gate 6 did
not catch, counted before any fix pass.

- Below 3 runs with the cut, the report says there are too few runs to judge,
  and names any quality figure already worse.
- A cut is called a saving only from 3 runs, when its cost per slice is lower,
  no quality figure per slice is worse by more than a fifth, and each quality
  figure is stated for at least 3 of its runs. Later fixes are not stated
  until 7 days after each run's merge, nor while its pull request is still
  open, so no cut reads saving until its third run is 7 days past its merge.
- While a cheaper cut waits only on those later fixes, the report reads
  "not judged yet" (verdict `too early`): how many of its runs are too early
  and how many are not merged yet, and when the last window closes. A cut
  that costs more reads no saving, waiting or not.
- Each figure a verdict names says over how many runs on each side it was
  stated ("stated for 3 of 4 runs with it, 1 of 10 without"); a figure a run
  does not state is left out, never read as 0.
- From 3 runs, a cut is marked to revert when any quality figure per slice
  (missed breaks, findings or later fixes) is worse by more than a fifth,
  whatever it saved.
