<!-- SPDX-License-Identifier: MIT -->
# The read's extra cycle, the fill's search cycle, the idle cycles

Three costs the hardware manual (HM, SH7604) gives and this core did not have. The first part was
written 2026-12-24 **before any code**: what the manual says, what is built from it, and which
numbers should move. "What came out" at the end was written after.

## What the manual says

**Rule 1, the cache-through read.** HM 7.11.2: "For cache-through areas and on-chip peripheral
module read cycles, after an extra cycle is added to determine the cycle, the read cycle is started
through the internal bus. Read data is sent to the CPU through the cache bus." HM figure 8.6 draws
it: the address is on the internal bus one cycle after it was on the cache bus. Figure 8.7 draws
the read of `TAS.B` the same way.

**Rule 2, the line fill.** HM 7.11.2: "When the CPU starts a read access to a cache area, it first
takes a cycle to find the cache. If there is data in the cache, it fetches it and completes the
access. If there is no data in the cache, a cache data fill is performed via the internal bus, so
four consecutive longword reads occur." Figure 8.4 draws the tag comparison before the first of the
four addresses.

**Rule 3, the idle cycles.** HM 7.9: checks are made "if a read cycle is followed immediately by a
read access to a different CS space, and if a read access is followed immediately by a write from
the SH7604". The number is that of the area read (WCR's IW bits, 7.2.3: 0, 1 or 2; 2 after reset;
11 reserved). "When there is already a gap between accesses, the number of empty cycles is
subtracted". "When a write cycle is performed immediately after a read access, 1 wait cycle is
inserted even when 0 is specified". None from a write to a read. "When bus arbitration is being
performed, an empty cycle is inserted for arbitration, so no wait is inserted between cycles."

## What is built from it

| | Rule 1 | Rule 2 | Rule 3 |
| --- | --- | --- | --- |
| States | 1, before the bus cycle | 1, before the fill | up to 2, before the bus cycle |
| Areas | H'20000000 on, and the cache area with the cache off (CE = 0) or for `TAS.B`; every CS space, synchronous DRAM too | the cache area, on a miss; with ID or OD set too (the search was made, HM 8.4.5) | every CS space, synchronous DRAM too: 7.9 excepts none |
| Widths | 8, 16, 32, once per access and not per port cycle | any: a fill is a fill | once per access: a longword on a 16-bit port has none between its halves |
| Fetches | yes, always a longword | yes | yes |
| DMA | no: the DMAC sits on the internal bus (7.11.2), and the sentence is about reads sent "to the CPU through the cache bus" | no: DMA does not use the cache | yes: the BSC sees cycles, not masters (HM 9.3.5) |
| A buffered write under way | expected: beside it, the read starting at the later of "one state on" and "the write's end". **Built: after the write's end** (below) | the same | no idle after a write |
| Level | both: the access is longer, and an access is made by the same code at `pipeline` and `instruction` | both | both |

Choices the manual leaves open (HYPOTHESIS, one each in [undocumented-behavior.md](undocumented-behavior.md), U26):

- **Beside the buffered write.** 7.11.2 says the internal bus can be used while the external cycle
  has not ended, so the extra cycle, which comes before the internal bus, is taken to overlap too.
  (Overturned by measurement, below.)
- **The idle count** is from the end of the read's last state (a synchronous DRAM burst's unused
  data cycles included) to the first state of the next cycle. Rule 1's or 2's own state is a gap.
- **Slave mode** has no idle cycles: such a chip asks for the bus at every external access and
  gives it back after (HM 7.10), which is the arbitration 7.9 excepts. In master mode a board that
  gave the bus away says so with `bsc.bus_released()`, which exists for the banks already.
- **IW = 11**, reserved, counts as 2.
- **The external vector fetch** (ICR.VECMD = 1) gets none of the three; it is no CS space's cycle.

**Not built: on-chip module reads.** Rule 1's sentence names them. The core gives every on-chip
register one state, against a minimum of 3, 4 or 11 in Sega's Technical Bulletin #32; one state more
would be right for no module. That is a rung of its own, with the free-running timer's read (below).

**A board gets the three by default**: they are the chip's, and the text is plain. The constructor's
`read_cycles=False` leaves all three out, as `sdram_refresh=False` leaves out the refresh. Its use
is the programming manual's figures, which count a memory access as one state: no external space of
an SH7604 can do that, and the figures' test board already forces it.

**The access's width.** A board that must know whether a 16-bit cycle is half of a longword reads
`chip.access_width` in its callback. No signature changes, so no callback can break.

## What speaks against it, before a run

- **docs/timing.md**, "Simplified or not yet modelled": rules 1 and 2 were left out because "no
  CPU-resident hardware number needs them". True, and it stays true: a loop that stays in the cache
  has none of the three. Rung 4's 68 loops must not move.
- **32xspd's photograph of a real 32X** (research tier: one console, one exposure). Added by hand to
  the last recorded run (validation.md, 2026-11-05), one state a read:

  | Loop | hardware | recorded | with the state added |
  | --- | ---: | ---: | ---: |
  | SDRAM read, one fill | 22.08 | 20.91 | 21.91 |
  | sparse SDRAM read, four fills | 51.49 | 49.34 | 53.34 |
  | sparse SDRAM uncached, four reads | 51.37 | 49.02 | 53.02 |
  | sparse ROM uncached, four reads | 75.00 | 72.35 | 76.35 |

  One fill comes right, four in a row come out 1.4 to 1.9 states **too slow**. About two of the four
  extra states do not show on the hardware. The rules as written say nothing of that.
- The programming manual's one-state figures (above).

## Rule 1b, a question and no code

Measured loops on a CPS-3 (one board) that read uncached memory fit better if a fetch in the read's
slot runs beside the extra cycle and not after the whole read. As a rule it fails: other loops with
the same reads get worse (of 34 that it moves, 5 nearer and 29 further). The 32X's four-read loops
above point the same way: two of their four loads would share a slot with a fetch, if they are
placed as in the cached-read loop, and two states are what is missing. HYPOTHESIS. What would settle
it: one loop of uncached reads, timed at each of the four placements modulo a longword pair.

## The numbers that should move

- `tests/test_sdram.py`: a CPU read's callbacks come one state later, and a write straight after a
  read one state later still. The lengths of the bursts stay.
- `tests/test_pipeline.py`, `tests/test_instruction.py`, rung 1's figures of speed: nothing, on the
  one-state board built with `read_cycles=False`.
- `validation/rung4/dn.py`: nothing resident; the bus-crossing loops (detector) get slower, which is
  the side the board is on.
- docs/timing.md's table of synchronous DRAM costs: as the CPU sees them, each read row plus 1.
- Every board's timing. Their suites are run on this core and each changed expectation is listed.

# What came out (2026-12-24, after the code)

**Against what was expected.** The one choice that a measurement could judge was wrong as first
built: the extra state runs *after* a buffered write, not beside it. Rung 4's loops of a store and a
load (one CPS-3) say so, 56 of the 57 that tell the two apart, and the code follows them (FITTED,
U26). Everything in the table "What is built from it" is as written, that row excepted.

**Rung 4** (`validation/rung4/dn.py`, before and after): of the 68 loops that stay in the cache none
moves in its warm samples, and 67 fall in the board's spread as before. Of the 92 that cross the bus (a detector: that bus
is a sketch) 66 move, 65 nearer to the board and none further; within 2 %: 10 before, 15 after; the
median distance goes from 16.5 % to 10.0 %. The two loops of long uncached code, `fetch_8192`, went
from 3.7 % short to 0.1 %.

**Tests whose numbers moved**: `test_board_wait_states_lengthen_the_cycle` (10 states, now 11) and
`test_reset_values_select_no_sdram_and_no_refresh` (a fill of 32, now 33); in `tests/test_state.py`
the state's layout number, and the refresh period of one case, whose loop no longer ends a step on a
request at the old one. The programming manual's figures and the burst figures of
`tests/test_sdram.py` keep their numbers on chips built with `read_cycles=False`.

**Not judged by anything**: DMA's idle cycles,
slave mode, IW = 11.

# 32xspd against the photograph

Written 2026-12-24 **before the run** (sega32x-python `1d6e4ec` with this core, 380 frames). The
photograph's loops run from the cache, 16 bytes an iteration; figures are SH-2 clocks an iteration.
"Recorded" is the run of 2026-11-05 (validation.md); the expectation adds the rules by hand to it.
A figure is a count of batches in 30 frames, so the photograph itself is only that fine ("step").

| Loop | hardware | step | recorded | expected | why | expected against hardware |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| cached read | 11.31 | 0.01 | 11.31 | 11.31 | nothing leaves the cache | 0 |
| SDRAM read | 22.08 | 0.02 | 20.91 | 21.91 | one fill | -0.2 |
| ROM read | 76.53 | 0.26 | 75.00 | 76.00 | one fill | -0.5 |
| sparse SDRAM read | 51.49 | 0.12 | 49.34 | 53.34 | four fills | **+1.9** |
| sparse ROM read | 271.10 | 3.3 | 271.10 | 275.10 | four fills | **+4.0** |
| sparse SDRAM uncached | 51.37 | 0.12 | 49.02 | 53.02 | four reads | **+1.7** |
| sparse ROM uncached | 75.00 | 0.25 | 72.35 | 76.35 | four reads | **+1.4** |
| SDRAM write | 13.53 | 0.01 | 13.53 | 13.53 | no read | 0 |
| VRAM write | 41.14 | 0.08 | 40.62 | 40.62 | no read | -0.5 |
| SDRAM-VRAM copy | 46.59 | 0.10 | 41.44 | 41.4 to 42.4 | one fill, perhaps hidden behind the write FIFO; no idle state (the load's own state is the gap) | -4 to -5 |
| ROM-VRAM copy | 101.36 | 0.46 | 93.75 | 94.75 | one fill | -6.6 |

What would speak against a rule: rules 1 and 2 say **every** read and **every** fill pays the state.
If the four loops of four reads come out above the hardware by much more than their step, the
photograph contradicts that (rule 1 by the uncached pair, rule 2 by the sparse pair). Rule 3 is not
tried by any of these loops. Nothing will be fitted to the outcome.

## What came out (core `b61ce2a`, one run, 380 frames, 744 s)

| Loop | hardware | recorded | expected | **this core** | against hardware, before | now |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| cached read | 11.31 | 11.31 | 11.31 | **11.32** | 0 | 0 |
| SDRAM read | 22.08 | 20.91 | 21.91 | **21.97** | -1.2 | -0.1 |
| ROM read | 76.53 | 75.00 | 76.00 | **76.02** | -1.5 | -0.5 |
| sparse SDRAM read | 51.49 | 49.34 | 53.34 | **53.19** | -2.2 | **+1.7** |
| sparse ROM read | 271.10 | 271.10 | 275.10 | **274.40** | 0 | **+3.3** |
| sparse SDRAM uncached | 51.37 | 49.02 | 53.02 | **52.94** | -2.4 | **+1.6** |
| sparse ROM uncached | 75.00 | 72.35 | 76.35 | **77.32** | -2.7 | **+2.3** |
| SDRAM write | 13.53 | 13.53 | 13.53 | **13.53** | 0 | 0 |
| VRAM write | 41.14 | 40.62 | 40.62 | **40.62** | -0.5 | -0.5 |
| SDRAM-VRAM copy | 46.59 | 41.44 | 41.4 to 42.4 | **41.59** | -5.2 | -5.0 |
| ROM-VRAM copy | 101.36 | 93.75 | 94.75 | **94.94** | -7.6 | -6.4 |

The core before the branch (`042d60f`), run again on this same board, gives the "recorded" column to
the figure, so every difference is the core's. After the trap's mend (`f2d22ee`): this column again.
One row missed its expectation: sparse ROM uncached is a state above it (four steps): five states more than before for four reads. Not explained.

**The photograph goes against rules 1 and 2 as they are built.** One fill an iteration comes out
right (22.08 and 76.53, now 0.1 and 0.5 short). Four reads in a row come out too slow, by the
measure set before the run: 14 steps and 13 steps on SDRAM, 9 on uncached ROM; sparse ROM read is
one step off and says nothing. SDRAM is the cleaner witness, since its cycles are the manual's and
the cartridge's waits are the board author's choice. Without the rules the same loops are too fast
by a little more. The hardware lies between: about half a state a read, not none and not one.
Nothing was changed for it.

**HYPOTHESIS** (rule 1b above; written before this run, but with the same photograph in view, so the
run is no independent test of it). The half state is the size seen on the CPS-3, here on a second
machine. In all four loops loads 1 and 3 stand at 4n and loads 2 and 4 at
4n + 2, so by the pipeline's slots an instruction fetch falls beside loads 2 and 4 only. If a read
with a fetch beside it did not show its extra state, two of the four would pay: about 51.1, 50.9
and 75.3 by hand, against 51.49, 51.37 and 75.00. The single fills are load 1 and would keep theirs.
But CPS-3's loops made that rule fail as a general one, and a base cost half a state too high a read
would look the same here. What would decide it: the same four loads moved by one instruction, and
four loads with a `NOP` between, on a 32X or a CPS-3.

# The free-running timer's read: a plan, no code

HM 11.7, note 1: the timer runs on φ/4, "so a WAIT request will be generated from the FRT to the
CPU. The number of access cycles thus varies by between 3 and 12 cycles." That names the cause and
a range, not a rule. Sega's Technical Bulletin #32 has "11 states minimum" for the timer, the
watchdog and the serial port. The core charges 1.

**A rule that fits** every measurement there is: the access takes 11 states and then lasts until the
next edge of φ/4, 11 to 14 in all. Rung 4's data hold ten loops that read the timer (24, 25, 169 to
176; `dn.py` leaves them out). With that rule put in by a hook on `read_onchip`, all ten come within
0.02 % of the board. With 12 and the edge none does, with 10 and the edge seven, with a flat 12 five, with a flat 11 none.
Another reader of the same ten loops had found the same rule the day before by trying 5 to 12, with
11 the only one that fits all: so it is FITTED, to one board, with no loop held back, even if 11
is also the bulletin's number and 4 the manual's. It also contradicts the manual's 3 to 12, so
the manual does not settle it, and it is not built.

**The rung**, if wanted: (1) a cost for a module access, in `_onchip_read` and `_onchip_write`, so
that the board's `read_onchip` hook stays free; the edge is `chip.clock` modulo 4, as the timer
already counts. (2) The timer's reads by the rule above, judged by the ten loops. (3) The watchdog
and the serial port share the bulletin's row but have no measurement: the same rule as HYPOTHESIS,
or left alone. (4) The bulletin's 3 (BSC, DMAC, DIVU, UBC) and 4 (INTC, CCR, SBYCR), which contain
rule 1's state for on-chip reads: a separate change, DOC of the 32X's maker, no measurement here.
(5) Writes: no loop measures one. Before it lands, every board that polls the timer needs its long
runs again: a read that cost 1 state costs up to 14.
