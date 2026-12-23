# Plan: what I would do with a few days and unlimited compute and tokens

## Where things stand

- **Optimizer** (`mv/`): SSA, CSE and dead-code removal; late materialization
  (gather composition and column pruning); filters sunk onto base columns
  when they can't raise errors; filter before sort; `SORT`+`SLICE` to `TOPK`;
  the self-join idioms replaced by per-key aggregates and a sort-based rank.
  A static cost estimate picks among candidate plans. On the 8 examples the
  total drops from 60,363 to 33,276 cycles (45%).
- **Evaluator** (`ev/`): random well-typed programs and random table sets
  that keep the schema's constraints but not its stats. It compares results
  on `bin/minivm` and reports the first defect with a shrunk table set. It
  catches all 14 seeded bugs in `tools/mutants/`, most within 5 s, and passes
  2 correct transformations clean.
- **Known gaps**: one schema only; no mutant that adds an error; no proof that
  a rewrite is sound, only testing; the cost model is a hand estimate.

## Principles

1. **Soundness before speed.** A wrong answer costs more than a slow one.
   Every rule gets a written precondition and a test before it ships.
2. **The evaluator gates every change.** It runs before each commit, and a
   new rule only lands with a mutant that breaks it on purpose and gets caught.
3. **Measure, don't guess.** Cycle counts come from `bin/minivm`, not intuition.

## Day 1: make the evaluator hard to fool

The optimizer can only be as good as the thing that checks it, so this goes first.

- **Random schemas.** Generate tables, types and every constraint kind (`key`,
  composite keys, `not_null`, `refs`, `check`, `sorted`), so rules that lean on
  constraints get tested where they hold and where they don't.
- **Adversarial data.** Build data aimed at the program under test: values at
  `check` bounds, keys that just miss, all-NULL columns, one huge group, empty
  tables, `1` vs `1.0` vs `1.00` in group and join keys, strings that differ
  only in case or trailing blanks, INT values near 32-bit limits.
- **Bounded exhaustive checking.** For each program, try every table set up
  to 2–3 rows over a small value domain. Many bugs (NULL logic, empty input,
  ties) show up on tiny data, and here the search is complete, not lucky.
- **Program shrinking.** Shrink the failing program as well as the data:
  delete instructions and replace registers with literals while the defect
  persists. A 5-line repro is much easier to act on than a 60-line one.
- **More mutants.** Add bugs a real optimizer makes: hoisting `DIV` above a
  filter (adds an error), trusting stats as constraints, dropping a NULL check
  on a nullable column, `TOPK` tie order, `GMIN`/`GMAX` first-of-equals, join
  elimination without `refs`. Track the share caught and the time to catch.
- **Coverage-guided generation.** Measure which optimizer rules and branches
  the random programs reach, and bias generation toward the ones they miss.
- **A second oracle.** Write a small reference interpreter from the docs and
  run it against `bin/minivm` on everything. Disagreements show where I've
  misread the docs, which is where optimizer bugs come from.

## Days 2–3: a stronger optimizer

### Rewrites still missing

| Rewrite | Precondition |
|---|---|
| `NLJOIN` to `HJOIN` | none (same result and errors) |
| Drop a join that only checks existence | `refs` to a `key`, and the column is not NULL |
| Drop a `GROUP` used to remove duplicates | grouping keys include a `key` |
| Drop filters that `check` / `not_null` prove true | the bounds cover the literal, NULL handled |
| Constant folding and cheaper ops | no new errors (`DIV` by a literal 0 stays) |
| Normalize once (`UPPER(RTRIM(...))` per row) | pure, error-free op |
| Push filters through joins and groups | the filter reads only one side / only group keys |
| Use `sorted` to skip a `SORT` | sort keys are a prefix of `sorted`, all `ASC NF` |
| Semi-join to `GROUP` + `HJOIN` on distinct keys | output order unchanged or not set |

### Search instead of a fixed pipeline

Rules now run in a fixed order, and the estimate picks among two or three
variants. The next step is **equality saturation** (an e-graph): apply every
sound rule until nothing new appears, then extract the cheapest program. This
removes rule-ordering bugs and finds combinations a pipeline misses.

### A calibrated cost model

Fit the estimator against real cycle counts: run thousands of generated
programs on generated data with known stats, then fit join output size,
selectivity and string bytes. Report how often the model picks the faster of
two plans. q0006 regressed earlier because of exactly this error.

### Checking that rewrites are sound

- **Per-rule proofs.** State each rule as "left side equals right side, given
  these preconditions". Check it with an SMT solver over a model of
  three-valued logic, NULLs, INT/NUM mixing and error behavior, on symbolic
  tables up to a fixed size.
- **Translation validation.** For each program the optimizer outputs, try to
  prove it equal to the input, at least for the filter and projection parts.
  When the proof fails, fall back to the input program.

## Day 4: scale with agents and compute

- **Agents look for rewrites.** Have LLM agents read the example programs
  and propose rewrites for the waste they find. Each proposal must come with
  a precondition, an implementation and a mutant. It lands only if the full
  evaluator, exhaustive small-data checks and the SMT check all pass.
- **Agents attack the optimizer.** A separate group of agents tries to write
  programs that break the optimizer. Their failures go into a regression
  corpus that runs on every commit.
- **Long fuzz runs.** Run the evaluator for hours across many machines, with
  different seeds and schemas. Every defect, shrunk, joins the corpus.
- **Benchmark.** Generate a large set of SQL-like programs (the examples look
  machine-generated from SQL) and track total cycles saved and p99 optimizer
  time against the 1 s limit.

## Risks and how I'd handle them

| Risk | Handling |
|---|---|
| A rule is wrong only on data the generator never makes | exhaustive small data, SMT proofs, adversarial data |
| The optimizer runs over 1 s on big programs | time limit inside the optimizer; return the best plan so far |
| The cost estimate picks a slower plan | never output a plan rated costlier than the input; calibrate |
| The evaluator flags a correct optimizer | correct transformations stay in the mutant set and must come out clean |
| Misreading the docs | a second interpreter written from the docs, checked against `bin/minivm` |
