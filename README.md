# sh2-python

> **Lineage:** **sh2-python** → sh2-rust → sh2-rust-fast → sh2-rust-turbo · boards:
> sega32x-python, saturn-python · fixes start here and flow down by merges ·
> [family charter](https://github.com/alewman/emulator-lineage/blob/main/docs/charter.md)

A readable, pure-Python **Hitachi SH-2** core, as the **SH7604** chip: the CPU
of the Sega 32X (two of them) and the Sega Saturn (two more), and of the ST-V
arcade board. The SH7604 is a whole microcontroller: the SH-2 CPU core plus a
4 KB cache, a two-channel DMA controller, a divider, a free-running timer, a
watchdog, a serial port, a bus state controller and an interrupt controller.
They are part of the chip, so they are part of this core, each a module beside
the CPU (the same call that put the 2A03's sound and DMA into 6502-python).
The boards, [sega32x-python](../sega32x-python) first and Saturn/ST-V later,
own everything outside the package.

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
What passed, with numbers, is in [docs/validation.md](docs/validation.md) ("What
ran"): the decode table from PM appendix A against MAME's and jgenesis' decoders;
16,600 generated cases agreed by MAME and jgenesis or ruled from the manuals; 129 M instructions of four 32X games replayed register-exact against MAME 0.285;
all 80 SH-2 pipeline figures of PM section 7 reproduced state for state; and the
only hardware numbers there are: Dunkley's eight CPS3 purge-order values exactly,
67 of 68 of his CPU-resident CPS3 loops inside the board's warm samples (the 68th is
one line fill of the board's own working set), and 32xspd's cached-read loop at the
11 states an iteration a real 32X shows.

```python
from sh2_python import SH7604

chip = SH7604(read, write)        # read(address, width, kind), write(address, width, value, kind)
chip.reset()                      # PC and R15 from vectors 0 and 1, through read
states = chip.step()              # one instruction or exception sequence
```

```sh
python -m sh2_python ROM.bin                        # the minimal harness: run, print R0
python -m sh2_python ROM.bin --console              # the line debugger
pytest                                              # rungs 0-4 and 3i (fast); -m slow for all of it
```

## Interface

The bus is two callables, one call per external bus cycle, at `chip.clock` (φ states since
construction): `read(address, width, kind) -> int` and `write(address, width, value, kind)`
(docs/handoff-brief.md, "The bus contract"). Inside a callback the board may add WAIT
states to `chip.wait` and change the pins.

- **Pins in**, plain attributes the board sets: `irl` (0-15, the inverted IRL3-IRL0 level),
  `nmi` (the level; the edge ICR.NMIE selects is detected), `dreq0`/`dreq1`, `ftci` (not
  sampled yet).
- **FTI**, the FRT's input capture input, takes a time: `chip.set_fti(level, clock=None)`
  drives the pin to `level` at `clock`, in this chip's φ states (default its own
  `chip.clock`). A board whose other master makes the edge from inside its own bus callback
  (the Saturn: a 16-bit write to SINIT pulses the slave's FTI, to MINIT the master's) passes
  that writer's clock, so the capture lands where the edge did even when the two chips
  are stepped in turn. `chip.fti` reads the level; assigning it is `set_fti(level)` at
  `chip.clock`. The pin starts at 0; a board whose FTI idles high sets it before reset.
  The capture is due 5 to 8 states after the edge (HYPOTHESIS, frt.py) and the chip
  reschedules for it, so ICI is taken at the boundary where it falls due. An edge at a
  clock the FRT has already counted past is captured when it next catches up. Nothing
  here touches the instruction handlers (docs/handler-subset.md).
- **Pins out**, optional callables: `on_ftoa(level, clock)`, `on_ftob`, `on_dack(channel,
  clock)`, `on_txd(byte, clock)`, `on_wdtovf(clock)`; `observe(address, width, kind)` sees
  every CPU access.
- **Fetch filter** (request S2, for CPS-3's decrypting cartridge CPU): `fetch_filter(address,
  longword) -> longword`, optional, transforms each fetched instruction longword between the
  cache, bus or data array and the decoder; full fetch address, fetches only, no time, not
  in save states.
- **State**: `chip.capture_state()` and `restore_state()` (a `ChipState`); the FRT's part of
  `ChipState.internal` holds the FTI level and the captures in flight (a state saved before
  S1 still loads, with the pin at 0 and nothing due).

The documents in [`docs/`](docs/README.md) gather what the build needs, each fact
with its source and tier, and the brief it was built from
([docs/handoff-brief.md](docs/handoff-brief.md)).

There is **no hardware-captured test corpus for the SH-2** and no die-derived
model. The strongest evidence is Hitachi's manuals, one board's worth of CPS3
measurements published two days before this was written, and a photograph of a
32X benchmark: [docs/validation.md](docs/validation.md) says what each can
decide.

## What is fetched

Nothing third-party is committed but two small extracts, each attributed:
`validation/rung4/dn_p2.json` (from Dunkley's CC-BY-4.0 companion data, by
`scripts/extract_dn_rung4.py`) and the ten words of 32xspd's cached-read loop in
`tests/test_rung4.py`. `scripts/fetch_references.py` rebuilds
`reference/` (about 70 MB) from `scripts/pinned_files.json` (10 files pinned by
SHA-256: the SH7604 hardware manual, three editions of the SH-1/SH-2
programming manual, Dunkley's CPS3 measurements and their data, the 32xspd
benchmark and its hardware photograph, Mednafen 1.32.1) and
`scripts/pinned_repos.json` (12 repositories at full commit SHAs, sparse:
MAME 0.285, ares, PicoDrive, jgenesis, Kronos, Yabause, Ymir, the Saturn and
32X MiSTer SH-2 RTL, the 32XDK bulletins and wiki, and the optional SH-4
SingleStepTests corpus).

```sh
python scripts/fetch_references.py              # everything missing (~70 MB)
python scripts/fetch_references.py --optional   # plus the 350 MB SH-4 corpus
python scripts/fetch_references.py --verify     # check what is present
python scripts/build_referees.py                # check MAME 0.285 + 32x romset, build Mednafen (in emu-tools-gpl2)
```

They need `git`, `curl`, `make`, a C++ compiler and SDL2/zlib development
files (for Mednafen). No sudo. No BIOS or game ROM is downloaded: MAME's `32x`
romset and the cartridges come from the user's own collection.

## Scripts

| Script | What |
| --- | --- |
| `scripts/fetch_references.py` | the pinned manuals, measurements, test ROM and source trees |
| `scripts/build_referees.py` | checks MAME 0.285 and its `32x` romset; has emu-tools-gpl2 build Mednafen 1.32.1 (Saturn only) at `$EMU_TOOLS_GPL2/tools/mednafen/build/ss/bin/mednafen` |
| `scripts/mame_trace.py` | MAME 0.285 per-instruction trace of either 32X SH-2 with its on-chip I/O accesses, and with `--bus` its external ones ([docs/mame-oracle.md](docs/mame-oracle.md)) |
| `scripts/extract_pm_tables.py`, `scripts/gen_decode.py` | PM table A.50 from the PDF, and the decode table from it |
| `$EMU_TOOLS_GPL/tools/sh2-python/build_jgenesis_harness.py` | the rung-1 referee harness around jgenesis' `sh2-emu`: a GPL tool kept outside this repository (docs/provenance.md, "History"); run from this checkout |
| `validation/rung1/` | the rung-1 corpus: generator, MAME runner, gate, rulings |
| `validation/rung2/replay.py` | the rung-2 replay of a MAME bus trace |
| `scripts/extract_dn_rung4.py` | DN/DP's P2 loops, samples and purge values from the companion into `validation/rung4/dn_p2.json` |
| `validation/rung4/dn.py`, `sh2asm.py` | the rung-4 run: P2's routines rebuilt (a small assembler for their forms) on a CPS3-like bus |
| `benchmarks/harness_speed.py` | instructions per second on the minimal harness |

## Licence

MIT (see `LICENSE`), for what is in this repository. The fetched material keeps
its own terms, recorded per entry in the pin lists.
