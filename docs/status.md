<!-- SPDX-License-Identifier: MIT -->
# Status

What was run, with its count, commit and date; what has not been rerun; what is waiting to
travel; what is owed. Written 2026-12-22 for commit `19249d5`; the first rows below, and what they
change further down, are of 2026-12-23 for `c34d20e`. Where a number was not rerun on those dates,
the row says where it was recorded. [validation.md](validation.md) has the long form of every row
("What ran" sections) and says what each source can decide.

The checks are called rungs. Rungs 0 to 4 are this repository's; rung 5 (the modules against the
hardware manual and closed-box emulators) was planned as a rung of its own and has not been run
as one; rung 6 is the machines that use this chip, which keep their own records.

## Every check

| Check | Command | Count | Commit | Date |
| --- | --- | --- | --- | --- |
| Quick suite, CPython 3.14.4 | `python -m pytest` | 1,313 passed, 3 deselected (the slow ones; rung 2's need traces) | the code of `c34d20e` | 2026-12-23 |
| The same without the references, CPython 3.14.4 and PyPy 3.11.15 (7.3.23) | `python -m pytest` | 1,312 passed, 1 skipped (32xspd's program), 3 deselected, on each | the code of `c34d20e` | 2026-12-23 |
| Rungs 1 and 4 in full, PyPy | `python -m pytest -m slow tests/test_rung1.py`, then `tests/test_rung4.py` | 1 passed, 1 passed | the code of `c34d20e` | 2026-12-23 |
| Quick suite, CPython 3.14.4 | `python -m pytest` | 1,287 passed, 6 deselected (the slow ones) | `19249d5` | 2026-12-22 |
| Quick suite, PyPy 3.11.15 (7.3.23) | `python -m pytest` | 1,287 passed, 6 deselected | `19249d5` | 2026-12-22 |
| Quick suite before `scripts/fetch_references.py` has run, CPython 3.14.4 | `python -m pytest` | 1,286 passed, 1 skipped (32xspd's program is not there), 3 deselected | `19249d5` | 2026-12-22 |
| The same with the DIVU overflow interrupt's three cases (tests only), CPython 3.14.4 | `python -m pytest` | 1,289 passed, 1 skipped, 3 deselected | the commit that adds this row | 2026-12-23 |
| Rung 1 in full: the 16,600-case corpus, PyPy | `python -m pytest -m slow tests/test_rung1.py` | 1 passed (one test holds all the cases) | `19249d5` | 2026-12-22 |
| Rung 4 in full: Dunkley's loops, PyPy | `python -m pytest -m slow tests/test_rung4.py` | 1 passed | `19249d5` | 2026-12-22 |
| Lint | `python -m ruff check .` (ruff 0.16.8) | clean | `19249d5` | 2026-12-22 |
| The whole slow suite (rung 1, rung 2's four MAME replays, rung 4), PyPy | `python -m pytest -m slow` | 6 passed, 26 minutes on a loaded shared machine | `d4afab5` | 2026-12-07, recorded in validation.md, "What ran, the fetch filter" |
| Rung 2: four 32X games against MAME 0.285 traces, 129 M instructions | `validation/rung2/replay.py` (or the slow suite with traces in `tests/mame_traces`) | 4 of 4 register-exact; 58 events attributed to MAME | first run 2026-10-23; last recorded with the slow suite above | 2026-12-07 |
| Quick suite after the review of 2026-12-23, references fetched, CPython 3.14 and PyPy 3.11 | `python -m pytest` | 1,307 passed, 6 deselected, on each | `f1e95a1` | 2026-12-23 |
| The whole slow suite (rung 1, rung 2's four MAME replays, rung 4), PyPy | `python -m pytest -m slow` | 6 passed, 45 minutes on a loaded shared machine | `f1e95a1` | 2026-12-23 |
| Quick suite with the serial port's flag rule and the state's layout number, no references fetched, CPython and PyPy | `python -m pytest` | 1,315 passed, 1 skipped, 3 deselected, on each; rungs 1 and 4 in full on PyPy, 2 passed; rung 2 not rerun | the commit that changes this row | 2026-12-23 |
| Lint | `python -m ruff check .` | clean | the same | 2026-12-23 |
| Rung 3: the programming manual's 80 pipeline figures | in the quick suite (`tests/test_pipeline.py`) | 80 of 80 reproduced, some as ruled (validation.md has the table) | in the quick suite's runs above | 2026-12-22 |
| The instruction level (called rung 3i) | in the quick suite (`tests/test_instruction.py`) | 156 tests | in the quick suite's runs above | 2026-12-22 |
| Faults put in on purpose: the fetch filter's one new line | by hand, then `tests/test_fetch_filter.py` | 2 of 2 caught (8 and 3 of 15 tests fail) | `d4afab5` | 2026-12-07 |
| Faults put in on purpose: standby at the instruction level (the line removed; the line in the delay slot too) | by hand, then `tests/test_standby_instruction.py`, CPython and PyPy | 2 of 2 caught (1 of 6 cases each, at the instruction level); no other test of the quick suite fails without the line | the commit that adds this row | 2026-12-23 |
| Rung 4 with a pipeline rule removed | by hand | 58, 46 and 56 of 68 loops match, against 67 with the rules in | first run of rung 4 | 2026-10-23, recorded in validation.md |

The 2026-12-22 runs were made on a shared Linux machine, one at a time: the quick suite takes 11 s
on CPython and 20 s on PyPy, rung 1 in full 4 s and rung 4 in full 13 s on PyPy.

## 2026-12-24: the fetch beside a trap's EX

PM figures 7.93 and 7.97 draw the third instruction's IF beside the first EX of `TRAPA` and of an
illegal instruction (a bus cycle when it stands at 4n). Until this day it was put in a slot already
over: missing at the trap and, unless a later fetch took its place in the ring, made 64 slots
later, out of nowhere. A chip that took up a state did not have it, so the two went on differently
(34 of 416 random programs of a reader's at pipeline timing; none now). Every trap's timing moves by
it; nothing measured judges the new one: DOC only. sh2-rust transcribes the old placement.

A state without pipeline data now also drops the clocks of what was in flight in the chip that takes
it up: the buffered write's end, a purge behind it, the multiplier, a refresh, the SDRAM banks.

## What has not been rerun, and what that leaves open

- **Rung 2 (the MAME replays), closed on 2026-12-23.** It had not been rerun from `d4afab5`
  (2026-12-07) on, over changes to twelve source files; the four replays passed at `f1e95a1`
  (the table above). The replay compares registers and written bytes and substitutes MAME's
  values for time-dependent registers, so a changed bus wait count alone would not show. sh2-rust
  replayed the same four traces in full the same day with its transcription of `19249d5`: 129 M
  instructions, no unexplained difference (its docs/status.md).
- **Speed.** The figures in validation.md ("Speed") are of 2026-10-23 and were not remeasured.
- **Rung 5 as a rung.** Not run. Parts of it have been done piecemeal since: the module rules
  below were each compared with two closed-box emulators.

## Changes since the last full record (2026-12-07 to 2026-12-19)

Each has a test in the quick suite that fails on the rule before it. The emulators named were
run as closed boxes; their results are OBSERVED, which is agreement between emulators, not a
measurement of the chip. Each is marked provisional in
[undocumented-behavior.md](undocumented-behavior.md), which says before U1 how the comparisons
were made (the programs are in the Saturn board's repository, which is not public).

| Commit | Date | Change | Evidence, as tagged in the code |
| --- | --- | --- | --- |
| `bd8fad8` | 2026-12-17 | a save state carries the bus controller's pending refresh request | found by a save-state test downstream; no hardware claim |
| `5eca310` | 2026-12-18 | a watchdog control write with the timer off clears its overflow flag (U16) | OBSERVED: Ymir 0.4.1 and Mednafen 1.32.1 |
| `9b60aa5` | 2026-12-18 | BCR1.A0LW resets to 00, 3 waits (C22) | the hardware manual gives both values; which one the chip follows is HYPOTHESIS |
| `f3283c3` | 2026-12-18 | the divider's state after an overflow, and its H'18 to H'3F words (U12, U14) | OBSERVED: Ymir 0.4.1 and Mednafen 1.32.1; until this commit a HYPOTHESIS |
| `98c9002` | 2026-12-19 | a 16-byte DMA count ends when the count reaches 0 inside the unit (U25) | DOC: hardware manual figure 9.2; OBSERVED: Ymir 0.4.3 and Mednafen 1.32.1, which split on one detail |
| `ad6955c` | 2026-12-19 | standby initializes the timer, the serial port and the DMA control registers (U18) | DOC: hardware manual 14.4.1, table 14.3; OBSERVED: the same two |
| `19249d5` | 2026-12-19 | a word access at the cache control register reads it in both bytes and writes its lower byte (U16) | OBSERVED: the same two; the manual is silent |

### The review of 2026-12-23

An independent review read the on-chip modules against the hardware manual. Each finding was
checked in the manual again, then run on two closed-box emulators (OBSERVED: Ymir 0.4.3 and
Mednafen 1.32.1; what was written and read is in U16). Provisional.

| Commit | Change | Evidence, as tagged in the code |
| --- | --- | --- |
| `4cb528b` | RSTCSR's write keys: H'5A writes RSTE and RSTS, H'A5 clears WOVF; they were swapped | DOC: 12.2.4, figure 12.3; OBSERVED: both |
| `3f3d971` | WTCNT is 0 after a WTCSR write with TME = 0, and a WTCNT write does not stay while TME = 0 | DOC: 12.2.1, 12.2.2 for the first; OBSERVED: both, for the two; the second HYPOTHESIS for the chip |
| `2eb381e` | OCRA and OCRB are read directly, not through TEMP | DOC: 11.3; OBSERVED: both |
| `953ba14`, `a982f5d` | a flag cleared by "read 1, then write 0" must be read again once it is set again (FTCSR, CHCR.TE, DMAOR, WTCSR.OVF, RSTCSR.WOVF) | DOC: 9.2.4, 11.2.4, 12.2.2; OBSERVED: both on OCFA and OVF, Mednafen alone on TE |
| `4a1d510` | an NMI sets DMAOR.NMIF, which stops the DMA controller | DOC: 9.2.7; OBSERVED: Mednafen alone; that the NMI ending standby leaves it 0 is HYPOTHESIS |
| `811dfb1`, `f1e95a1` | a watchdog overflow with RSTE = 0 resets WTCNT and WTCSR | DOC: 12.2.3; OBSERVED: Mednafen alone |

`953ba14`'s message says five new cases failed before it; two did, and `a982f5d` replaced the
others. The watchdog's part of a save state (`internal()`) holds three values now, the clock and
the two read latches; it held the clock alone. So `ChipState` has a layout number since
(`version`, 2), and `restore_state` refuses any other before it writes. Left open from the same review: a state taken
after the host has moved PC does not carry that fact (up to one step's timing after a restore).
The serial port's SSR had the read latch that the fourth row changed elsewhere; it follows the
same rule since (DOC: 13.2.7; no emulator asked, and no game was seen to depend on it: a test
from the manual's text is all that holds it). A DMAC write of TDR does not clear TDRE here,
as that section says it does: open.

## Upstream and downstream

Nothing is upstream of this repository: behaviour is defined here.

| Who | Follows commit | Read from | Waiting to travel |
| --- | --- | --- | --- |
| sh2-rust (the Rust transcription) | `19249d5` | its README and docs/status.md, 2026-12-22 | the fetch filter (request S2, built here in `d4afab5`) has no counterpart in its `src/`; the review's changes of 2026-12-23 |
| saturn-python | `c34d20e` | its `pyproject.toml`, 2026-12-23 | the serial port's flag rule, the state's layout number |
| sega32x-python | `17e33cd` (2026-11-30) | its `pyproject.toml`, 2026-12-22 | everything since: the timer's input capture, the fetch filter, the seven changes above and the review's of 2026-12-23 |
| cps3-python | `d4afab5` (2026-12-07) | its `pyproject.toml`, 2026-12-22 | the seven changes above and the review's of 2026-12-23 |

## Branches

`main` is the line; local `main` and the public `main` were the same commit on 2026-12-22. The
other local branches (`fetch-filter`, `handler-subset`, `light-capture`, `timing-level`,
`tools-mednafen`, and the dated December ones) are all merged into `main`, except
`slave-start-a0lw-2026-12-19-pre-renumber`, an earlier copy of a merged branch kept from before
its decision numbers were renumbered. `docs-2026-12-22` is this documentation pass.

## Owed

- Rung 5 as a rung of its own: the modules against the hardware manual, item by item, with the
  closed-box comparisons gathered from the machines' repositories into this one's record.
- The external clock pin FTCI, bus arbitration between two chips, standby ending only by NMI or
  reset, and the user break controller beyond its register map (the "Not modelled" notes in
  `frt.py`, `dmac.py`, `_core.py` and `ubc.py`).
- A campaign of faults put in on purpose against this repository's own tests. Only the two
  small ones in the table have been done here.
- jgenesis' source is still fetched (unopened) for the rung-1 harness; moving that fetch to
  emu-tools-gpl is recorded as owed in [provenance.md](provenance.md).
- The SH toolchain and the self-written test programs of validation.md's "What could not be
  found" remain unbuilt.

## History: the README's status paragraphs

> Moved whole from README.md on 2026-12-22 (as they stood at commit `19249d5`), when the README
> was shortened. They are history: the tables above are the current state, and where the two
> differ the tables are right. In particular the second paragraph's "now a marked HYPOTHESIS"
> for the divider's early state was overtaken by `f3283c3` on 2026-12-18 (OBSERVED, provisional).

**Status (2026-12-04): rungs 0-4 pass (2026-10-23), with rung 3i for the instruction level
(2026-11-30) and the FRT's input capture (2026-12-04) since; the dated paragraphs below and
docs/validation.md ("What ran") hold each count. Rung 5 (the modules against HM and closed-box
detectors) has not been run as a rung of its own; rung 6, through the board, is
sega32x-python's gate, which runs this core (its docs/status.md, pin `17e33cd`).**
**Provenance rewrite (2026-11-19):** the divider's edge cases, the purge-space read
and one WDT value, which had been taken from Mednafen's GPL source, were removed
unread and rewritten from the Hitachi manuals; the early state the divider leaves
after an overflow is now a marked HYPOTHESIS (docs/provenance.md, "Wave 2"; U12,
U13). See NOTICE for the permissive sources.
**Save states and DMA address errors (2026-11-25):** a `ChipState` now loads into a
fresh chip and continues identically (the cache's lines, the SDRAM banks and the rest it
used to leave out), and the DMAC's address errors are modelled (vector 10); both found by
sh2-rust (docs/validation.md; U15). The debugger and the trace record the light
per-step capture, `capture_state(internal=False)`; save states keep the full
`capture_state()` (trace schema 4; docs/validation.md, last section).
**Handler subset (2026-11-25):** the instruction handlers keep to a named subset of
Python (docs/handler-subset.md), checked on the syntax tree by
`tests/test_handler_subset.py`, so a cached interpreter or a generator can read them as
data. TAS.B's bus work moved into a bus method, `_tas8`, with byte-identical traces.
FTOA's reset level is tagged (DOC for the chip, HYPOTHESIS for the 32X: decision B6).
**Instruction timing level (2026-11-30):** `SH7604(..., timing="instruction")` is a second,
coarser level a board may choose: each instruction its PM table 7.2 states plus its accesses'
extra states, no stage scheduler, the same bus cycles at the instruction's time (DOC;
docs/timing.md, "The instruction level"; rung 3i). The default, `"pipeline"`, is unchanged and
stays the specification. `sdram_refresh=False` leaves the BSC's refresh cycles out. Both are for
sega32x-python's coarse profile.
**FRT input capture (2026-12-04, request S1):** the FTI pin is modelled, for the Saturn's
MINIT/SINIT. The board drives it with `chip.set_fti(level, clock)`; the selected edge copies
FRC to ICR, sets ICF and, with TIER.ICIE, requests ICI (DOC: HM 11.2.3-11.2.6, 11.4.4-11.4.5,
11.5); where in the timer drive clock the capture lands is HYPOTHESIS (frt.py). With FTI
never driven nothing changes (docs/validation.md, "What ran, FRT input capture").
`src/sh2_python` is the SH7604: the SH-2 CPU (all 142 forms, delay slots,
exceptions, interrupts) with the cache, BSC, INTC, DMAC, DIVU, FRT (FTOA, FTI), WDT,
SCI and power-down as modules beside it (the UBC is a register map only), and the
tooling (`debug.py`, `trace.py`, `console.py`, `python -m sh2_python`). Timing is
PM section 7's pipeline: a stage scheduler (`pipeline.py`) with IF/MA splits,
load-use, the multiplier's `mm`, branch and exception overrun fetches, bus waits
stretching the stage that owns the cycle, and the BSC's one-level write buffer
(HM 7.11.2) with a CCR purge that waits behind a buffered store (U9).

What passed, with numbers, is in [docs/validation.md](validation.md) ("What
ran"): the decode table from PM appendix A against MAME's and jgenesis' decoders;
16,600 generated cases agreed by MAME and jgenesis or ruled from the manuals; 129 M instructions of four 32X games replayed register-exact against MAME 0.285;
all 80 SH-2 pipeline figures of PM section 7 reproduced state for state; and the
only hardware numbers there are: Dunkley's eight CPS3 purge-order values exactly,
67 of 68 of his CPU-resident CPS3 loops inside the board's warm samples (the 68th is
one line fill of the board's own working set), and 32xspd's cached-read loop at the
11 states an iteration a real 32X shows.

