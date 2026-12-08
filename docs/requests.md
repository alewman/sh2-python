<!-- SPDX-License-Identifier: MIT -->
# Requests to sh2-python (from its boards and its transcriptions)

Behaviour is fixed here first and carried down by merges (charter, "How change flows").
Downstream projects keep their own copies of what they sent (sh2-rust's docs/requests.md
holds R1 and R2, fixed in 8824075: docs/validation.md, last sections). This file lists
what is asked of the core and not yet built, with the evidence the builder will need.
A request that is built keeps its text, marked with the commit that built it.

## S1. FRT input capture on FTI (saturn-python, Phase 0; recorded 2026-11-25)

**Status: built** in `9d0629a` (2026-12-04, era3-07). `chip.set_fti(level, clock)` (or
assigning `chip.fti`) drives the pin; `frt.py`'s docstring has every rule with its tag;
`tests/test_frt_capture.py` (15 tests) has the repro below as
`test_s1_repro_a_sinit_write_takes_the_slaves_ici`; the gates are in docs/validation.md,
"What ran, FRT input capture". DOC: the edge select, FRC to ICR with ICF on the same clock,
ICR through TEMP, the read-1-then-write-0 clear, ICI at VCRC.FICV, the one-drive-clock delay
under an ICR upper-byte read, the six-φ minimum width. HYPOTHESIS: where the capture falls
inside the drive clock (`(t // 4 + 2) * 4` for an edge at state `t`), the read window of the
delay, and that a narrower pulse is captured all the same. Awaiting transcription in
sh2-rust (its docs/requests.md, S1) and the -fast and -turbo tiers. The text below is the
request as recorded.

**Why.** On the Saturn the two SH-2s signal each other through the FRT's input capture:
a 16-bit write to the SINIT area (H'01000000-H'017FFFFF) raises the slave's FTI
capture, and a write to MINIT (H'01800000-H'01FFFFFF) the master's. saturn-python cites
the Sega Saturn Dual CPU User's Guide, section 1.2, and its memory-map note (its
docs/memory-map.md, rows MINIT/SINIT; docs/start-here.md, "The family pieces it uses";
docs/handoff-brief.md, item 3 and open decision 9; docs/domains-and-speed.md, the
MINIT/SINIT channel). The 32X does not use the input capture. Today `frt.py` keeps
`chip.fti` as a pin attribute but does not sample it ("Not modelled yet (rung 5)" in its
docstring). FICR stays H'0000, ICF never sets, and ICI is never requested, although
`FRT.requests` already maps ICF with TIER.ICIE to VCRC.FICV.

**What the manual specifies** (HM = the SH7604 Hardware Manual, Rev. 4.0, as pinned):

- HM 11.1.3, table 11.1: FTI is the input capture input pin.
- HM 11.2.3: on the selected edge "the current FRC value is transferred to ICR. At the
  same time, the input capture flag (ICF) in FTCSR is set to 1"; the input pulse must
  be at least six φ wide to be captured reliably; ICR reads through TEMP (HM 11.3), and
  is H'0000 after a reset, in standby and in module standby.
- HM 11.2.4: TIER.ICIE enables the ICI request when ICF = 1.
- HM 11.2.5: FTCSR.ICF is set by hardware and cleared by software (written 0 after
  being read as 1; the model already keeps "read 1, then write 0" for the other flags).
- HM 11.2.6: TCR.IEDG (bit 7) picks the edge: 0, falling (initial value); 1, rising.
- HM 11.4.4, figures 11.8 and 11.9: the capture signal follows the pin on the timer's
  drive clock. When the edge comes while ICR's upper byte is being read, the capture is
  delayed by one timer drive clock.
- HM 11.4.5, figure 11.10: ICF sets and FRC goes to ICR on the same clock.
- HM 11.5, table 11.3: ICI is one of the FRT's interrupt sources, with its own vector
  (VCRC.FICV) and the FRT's priority.
- HM 15.3.5, table 15.11 (5 V; 16.3.5 and table 16.11 for 3.3 V): input capture setup
  time t_TICS of at least 80 ns (PLL on with the 1/4-cycle delay: 80 ns - 1/4 tcyc), which
  places an edge relative to the clock.

**What the board needs from the core.** Each Saturn board drives the other chip's FTI
from inside a bus callback, at the writing CPU's `chip.clock`. The core needs a way to
take that edge at a known clock: the FRT catches up to it (`run_until`), copies FRC to
FICR, sets ICF, and reschedules so that ICI is seen at the next boundary. Either sampling
`chip.fti` at timer clocks or a method the board calls with the edge's clock would do;
the builder chooses and documents it. The repro the Saturn's handoff asks for: with
TIER.ICIE = 1 and the FRT's IPR level set, an FTI edge of the selected polarity (the
other CPU's write to SINIT or MINIT) must set ICF, latch FRC into FICR, and take the ICI
vector at the next boundary.

**Evidence tags the build will carry:** DOC for everything above. Whether FTI is
synchronised on the timer drive clock or on φ, and so how many states the capture
lags the edge, is only drawn in figures 11.8-11.10, not given in states. It will be
HYPOTHESIS until a Saturn test (or Dunkley-style measurements) decides it.

## S2. A fetch filter for decrypting cartridge CPUs (cps3-python; recorded 2026-11-12, built 2026-12-07)

**Status: built** on branch `fetch-filter` (2026-12-07, w5-arcade-m1), approved by Aubrey as
cps3-python's open decision 3 (2026-11-12). `chip.fetch_filter(address, longword) ->
longword`, default `None`, a constructor option and a plain attribute like `observe`;
`tests/test_fetch_filter.py` (15 tests); the gates are in docs/validation.md, "What ran, the
fetch filter". Awaiting transcription in sh2-rust and its -fast and -turbo tiers.

**Why.** CPS-3's CPU sits in the security cartridge and XORs every instruction longword
with a mask of its address (cps3-python docs/encryption.md, docs/sh2-core.md). With a dead
cartridge (2nd Impact) only fetches from the program SIMMs are decrypted while data reads
of the same bytes are plain, and code copied into the cache data array (`C0000000`) is
decrypted with its data-array address. A line filled by a data read can later be executed,
and data-array fetches and cache hits make no bus cycle, so the board's `read` callback
cannot do it alone: the transform sits between the cache (or bus, or data array) and the
decoder.

**What was built.** In `_read_fetch`, after the value comes from the cache, the
cache-through bus cycle or the data array, `value = fetch_filter(address, value) & M32`
when a filter is set. `address` is the full 32-bit longword address, partition bits kept
(`06xxxxxx`, `26xxxxxx` and `C0000xxx` are told apart). Instruction fetches only: vector
reads (`_read32`), data reads, DMAC cycles and `observe` never see it. It is a value
transform with no time of its own (whether Capcom's part adds fetch latency is
unmeasured, cps3-python U2), and it is the board's, so save states do not carry it. A
disassembler gets the decrypted view from the host's own `peek16` (debug.py), so the core's
`disasm` needed no option. With no filter set the only cost is one attribute test per
fetched longword.
