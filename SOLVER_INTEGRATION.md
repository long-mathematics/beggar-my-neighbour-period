# Certified standalone SAT/SMT integration

25 November 2026. Copyright (c) 2026 Christopher D. Long. MIT License.

`verify_unique38.py` retains its original `z3` backend and now accepts
`cadical-native`, `kissat-native`, `cadical300`, `kissat404`, and
`bitwuzla-native`. Use the existing `/home/clong/war52/.venv/bin/python`;
no additional environment or package installation is needed.

The shared `solver_backend.py` is copied byte-for-byte from
`/home/clong/war52/local/solver_backend.py`. `solver_paths.json` supplies
absolute executable paths, with `--solver-config` and individual executable
flags available for overrides. Canonical machine capabilities, including
verified SCIP/VIPR certification, are recorded in
`/home/clong/war52/local/TOOL_INVENTORY.md`.

## Exact finite reduction

The original integer gap model is unchanged. For the standard inventory,
all eighteen initial gaps are nonnegative and sum to 36; hence each lies
in [0,36]. Every orbit rank lies in [1,4]. The adapter explicitly checks
that these premises occur in the original assertions. It rejects an
unbounded-ordinary-count model instead of applying the finite bounds to it.

`finite_sat.py` propagates integer intervals through every arithmetic AST
node. Its permitted operations are integer constants, the bounded input
variables, addition, subtraction, negation, multiplication, and conditional
expressions. For a conditional, its range is the union of the branch ranges;
for multiplication, all four endpoint products bound the result. Boolean
connectives, equality, distinctness and signed comparisons are translated
structurally. Unrecognized operations raise an error.

One width W is selected so that every recorded interval lies in
[-2^(W-1),2^(W-1)-1]. Each arithmetic operation produces its integer result
modulo 2^W, and the interval bound makes that residue's signed interpretation
unambiguous. Structural induction therefore preserves each arithmetic
subexpression and each Boolean condition. Intermediate modular additions
or products do not change the final residue. The translated formula retains
all original assertions and explicit variable bounds. Consequently the
original standard-inventory integer query and the BV query are equisatisfiable,
with the same gap/rank assignments.

Every run saves the original SMT, translated SMT, all expression intervals,
selected width, and original source hashes. Z3 then bit-blasts the finite
formula; every emitted CNF atom must be a Boolean constant. This is an
explained game-to-formula and formula-to-CNF argument, not a Lean proof.
A checked SAT certificate does not by itself prove the translation correct.
An additional independent integer-domain audit proved all 117 expression
intervals for both benchmark queries using only variable-domain bounds,
without the game constraints or the blocking clause. These saved Z3 checks
are an audit, not a formal proof-assistant certificate.

SAT assignments are verified clause by clause, reconstructed through the
bit-blasting model converter, and checked against every original integer
assertion. Both existing card-by-card and challenge-by-challenge simulators
then replay the full rank-state return, checking the exact 36/4/4/4/4
inventory, winner sequence, face counts, leader, primitive period and plays.
All initial gap and orbit-rank variables are blocked before the next query.
Thus the existing complete-model enumeration semantics are preserved.

## Certificates and measurements

Native CaDiCaL emits DRAT or direct LRAT. Native Kissat emits DRAT.
DRAT-trim checks and converts DRAT to LRAT, and lrat-check independently
checks the LRAT. A required proof failure cannot count as a mathematical
UNSAT exclusion. Raw statuses remain separately recorded.

PySAT CaDiCaL retains its bundled implementation and proof logging.
PySAT Kissat exposes no seed setter, proof logging, or reliable statistics
for an UNSAT result in this installed API. Its requested and effective seed
are distinguished, unavailable statistics are explicit, and external CPU,
wall/RSS measurements remain available. A separate native CaDiCaL solve on
the identical CNF supplies a certificate when required.

Native Bitwuzla consumes the translated SMT. Its returned constant model
is checked against the saved formula and original integer constraints.
After an SMT UNSAT, the certified BMN path additionally requires a native
CaDiCaL proof for the corresponding exact CNF. This cost is separately
recorded. An UNKNOWN or failed certificate makes classification fail closed.

Each solver invocation records parameters, seeds, versions, binary/module
hashes, elapsed wall time, user/system CPU time and peak RSS. GNU time
measures the exec'd child so that the large Python compiler parent's
pre-exec address space does not inflate the reported solver RSS. Checker
resource measurements and proof sizes/hashes are separate fields.

## Running

```bash
/home/clong/war52/.venv/bin/python verify_unique38.py \
  --backend cadical-native --proof-format lrat \
  --artifact-dir verification/fresh_native --workers 4 --seconds 300
```

The artifact directory must be fresh. The native classification report
is written there by default, preserving the historical classification.
The original `--backend z3` remains the default for compatibility.

This integration benchmark checks the known positive itinerary and its
complete blocking query; it does not rerun the full 43,808-case classification
or strengthen the historical theorem. All standalone/bundled SAT backends
receive identical CNF bytes for each benchmark instance. Bitwuzla is
reported separately as an SMT comparison. Exact evidence is retained under
`/home/clong/war52/local_runs/standalone_integration_20261125/`.
