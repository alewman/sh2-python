<!-- SPDX-License-Identifier: MIT -->
# sh2-python

> **Lineage:** **sh2-python** → sh2-rust → sh2-rust-fast → sh2-rust-turbo · boards:
> sega32x-python, saturn-python, cps3-python · fixes start here and flow down by merges ·
> [family charter](https://github.com/alewman/emulator-lineage/blob/main/docs/charter.md)

[![CI](https://github.com/alewman/sh2-python/actions/workflows/ci.yml/badge.svg)](https://github.com/alewman/sh2-python/actions/workflows/ci.yml)

The Hitachi SH-2 is the 32-bit RISC processor of the Sega 32X and the Sega Saturn (two in each),
of Sega's ST-V arcade board and, in a close relative, of Capcom's CPS-3. The part the Sega
machines carry, the SH7604, is a whole microcontroller: the CPU plus a 4 KB cache, a bus
controller, a divider, timers, a DMA controller and a serial port. This repository is that chip
in plain Python: every instruction is one ordinary method that cites the manual section its rule
comes from. It is the specification this family's SH-2 work is built from, so it is written to
be read and checked, not to be fast.

**Choose this repository** to learn how the SH-2 and its on-chip modules work, to step through an
SH-2 program with a debugger, or to build a machine in Python. For a Rust program, use
[sh2-rust](https://github.com/alewman/sh2-rust). It is a chip, not a whole 32X or Saturn.

## What works, and what does not

**Works.** All 142 instruction forms of the SH-2, delay slots, exceptions and interrupts, and the
chip's modules: the cache, the bus state controller (ordinary and synchronous-DRAM cycles,
refresh, the one-level write buffer), the interrupt controller, the DMA controller, the divider,
the free-running timer (output pin and input capture), the watchdog, the serial port, sleep and
standby. Time is counted in clock states by a model of the five-stage pipeline Hitachi's manual
draws, or at one of two coarser levels (`timing="instruction"`, and `"middle"`, which adds the stalls
one instruction leaves the next: [docs/middle-level.md](docs/middle-level.md)). Also: a debugger, traces, save states.

**Not here.** On-chip module registers cost 1 state an access; Sega's 32X Technical Bulletin #32
gives minimums of 3 (bus, DMA, divider, break controller), 4 (interrupt, cache and standby
control) and 11 (timer, watchdog, serial port), so code that polls them runs too fast here
([the timer's read](docs/read-cycles.md)). Reads in a row are about half a state each too slow
against the one photograph of a 32X; a chip in slave mode makes no idle cycles, and a board with two
chips must call `bsc.bus_released()` when the bus changes hands, or its master makes some too many
([changelog](CHANGELOG.md)). The user break controller is a register map only. The timer's external
clock pin is not sampled; DRAM, pseudo-SRAM and burst-ROM cycle shapes and the bus arbitration
between two SH-2s are not modelled (a board adds waits itself); standby can end without an NMI or a
reset.
Other SuperH chips (SH-1, SH-DSP, SH-4) are not covered. Version 0.1.0.dev0, not on PyPI.

**Not known.** No SH-2 test set captured from a real chip, and no model read from its silicon,
was found (searched 2026-10-21), so for what each instruction computes the judges are Hitachi's
manuals; other emulators only show where to look. The only numbers here that came from hardware
are one CPS-3 board's cache and bus measurements (one board, one author) and one photograph of a
benchmark on a real 32X; they cover timing and the cache, not results. Several module behaviours
the manuals leave open (such as what the divider holds after an overflow) follow what two other
emulators agree on, or a reasoned guess ([the list](docs/undocumented-behavior.md)).

## A short example

```console
git clone https://github.com/alewman/sh2-python
cd sh2-python
python -m pip install -e '.[dev]'   # Python 3.11 or newer, CPython or PyPy; no dependencies
```

```python
from sh2_python import SH7604

memory = bytearray(0x1000)
memory[0:8] = bytes.fromhex("00000100" "00000800")  # reset vectors: PC, then R15 (the stack)
memory[0x100:0x104] = bytes.fromhex("E02A" "7001")  # MOV #42,R0; ADD #1,R0

def read(address, width, kind):  # one external bus cycle; width is 8, 16 or 32 bits
    return int.from_bytes(memory[address : address + width // 8], "big")

def write(address, width, value, kind):
    memory[address : address + width // 8] = value.to_bytes(width // 8, "big")

chip = SH7604(read, write)
chip.reset()  # reads PC and R15 from vectors 0 and 1, through read
states = chip.step()  # one instruction; returns the clock states it took
assert chip.R[0] == 42
states += chip.step()
assert chip.R[0] == 43 and states == 13  # 7 + 6: each fetch here is a two-state bus cycle, one state late
```

The host owns the memory and passes it in as two functions, called once for each bus cycle the
chip makes outside itself (a cache hit makes none); `kind` says whether the cycle is a fetch, a
cache line fill, a DMA transfer. The pins are plain attributes ([interface](docs/interface.md)).
`python -m sh2_python IMAGE.bin` runs a flat image loaded at address 0; `--console` debugs it.

## How it is tested, and what each test proves

Each test is named with where its expected answers came from. The numbers are its "rung" in docs/.

| Test | Its answers came from | Passing shows | It cannot show |
| --- | --- | --- | --- |
| 0: the decode table, generated from the programming manual's instruction table and compared with two other disassemblers over all 65,536 words | Hitachi's manual; MAME 0.285 and jgenesis, two other emulators, run as programs | each of the 53,752 defined words decodes to one form, the same form the others name | what an instruction does |
| 1: 16,600 generated single-instruction cases | MAME and jgenesis where they agree (15,949 cases); the manuals for the other 651, each ruling cited | registers and memory after each instruction agree with both emulators, or with the manual where they split | that the emulators match the chip; timing |
| 2: the main CPU's first 30 to 35 million instructions of each of four 32X games, 129 million in all | a MAME 0.285 trace | registers agree after every instruction, but for 58 interrupts MAME takes where the manual forbids one | timing, the cache, the divider's delay (MAME models none of them) |
| 3: all 80 SH-2 pipeline figures of the programming manual | the manual's drawings | each stage of each instruction starts on the state the figure draws | that the figures are the chip |
| 4: cache purge order and loop timings | measurements on one real CPS-3 board and a photograph of a benchmark on a real 32X, both published by others | the 8 purge values exactly; 67 of 68 loops that stay inside the CPU within the board's own spread; 11 states a benchmark iteration | other boards; anything that crosses the CPS-3's bus |
| unit tests of the modules | the hardware manual; for some rules, two other emulators agreeing | the code does what the manual or the agreement says | that either is the chip |

Results for the code of commit `c34d20e`, run on 2026-12-23: the quick suite (1,313 tests; rungs 0
and 3 and a sample of 1 and 4) passes on CPython 3.14, and rungs 1 and 4 in full pass on PyPy
3.11. Before the references are fetched the quick suite is 1,312 passed and one skipped, on
CPython and PyPy. Rung 2 passed here at `f1e95a1` the same day, with the watchdog, the timer, the
flags and the NMI's stop of the DMA controller as they are now; the serial port's flag rule came
after it. Three checks were shown able to fail (rung 4 with a pipeline rule
taken out; the fetch filter and standby with two faults each put in on purpose); no wider campaign
of such faults has been run. [docs/status.md](docs/status.md) has every row.

```console
python -m pytest                       # the quick suite, about 15 s
python -m pytest -m slow tests/test_rung1.py tests/test_rung4.py   # rungs 1 and 4 in full
python scripts/fetch_references.py --no-repos   # manuals, measurements, one test program
python scripts/fetch_references.py     # those, and source trees for comparison: about 70 MB
```

The second form also clones, into `reference/src/` (git-ignored), parts of other projects'
source at fixed commits: MAME's and ares's SH-2 files, Sega's 32X bulletins, and the SH-2 crates
of jgenesis, which are **GPL-3.0**. jgenesis is kept there unopened, only so that a separate GPL
tool can build it as a judge ([references and scripts](docs/references-and-scripts.md)); moving
it out of this MIT repository's fetch is owed. `--no-repos` fetches none of them.

CI runs the quick suite on CPython 3.11, 3.14 and PyPy 3.11 and rungs 1 and 4 in full, on every
push to `main`. Rung 2 needs MAME, its `32x` romset (`MAME_ROMPATH`) and the reader's own games.

## Where it sits in the family

This is one of a family of emulators that keeps three versions of each part. The Python one
(this) is the specification, where hardware behaviour is defined and corrected;
[sh2-rust](https://github.com/alewman/sh2-rust) transcribes it line by line and must match it on
every bus cycle; the fast one (sh2-rust-fast) makes that faster without changing a cycle; a turbo
one (sh2-rust-turbo) may reorder work but must keep everything a game or player can observe. A
bug found in a Rust version is reported here, fixed here, and carried down by merges. Three
machines depend on this chip at a fixed commit: saturn-python at `c34d20e`, sega32x-python at
`17e33cd`, cps3-python at `d4afab5` (their manifests, 2026-12-23). sh2-rust follows `19249d5`.
Of the repositories named here, only sh2-rust is public.

## More to read

- [Start here](docs/start-here.md) (the chip, its registers, the pipeline, the cache) and
  [interface](docs/interface.md) (the bus, the pins, save states).
- [Timing](docs/timing.md) and [undocumented behaviour](docs/undocumented-behavior.md): the
  pipeline rules; what the manuals leave open (U1-U25) and where sources disagree (C1-C22).
- [Validation](docs/validation.md), [status](docs/status.md), [provenance](docs/provenance.md);
  [references and scripts](docs/references-and-scripts.md); [the MAME recipe](docs/mame-oracle.md);
  [the handler subset](docs/handler-subset.md); [requests](docs/requests.md) from the machines;
  [the brief this was built from](docs/handoff-brief.md) (history).

## Licence and credits

MIT (see [LICENSE](LICENSE) and [NOTICE](NOTICE)), for what is in this repository. The fetched
material keeps its own terms, recorded per entry in the pin lists. Nothing third-party is
committed but two small extracts, each attributed: `validation/rung4/dn_p2.json` (from Dunkley's
CC-BY-4.0 companion data, by `scripts/extract_dn_rung4.py`) and the ten words of 32xspd's
cached-read loop in `tests/test_rung4.py`. No BIOS or game ROM is downloaded or committed.

The behaviour comes from Hitachi's SH7604 Hardware Manual and SH-1/SH-2 Programming Manual and
Renesas's SH-1/SH-2/SH-DSP Software Manual; from J.R. Dunkley (board research XeD), "Cache, Bus,
Interrupt Order and Slowdown on a CPS3" and his purge-ordering note with their data (Zenodo,
CC-BY-4.0); from the 32xspd benchmark and its hardware photograph (attached to jgenesis issue
#493); and from the Sega 32X technical bulletins and the 32XDK wiki. MAME's BSD-3-Clause SH-2
files (copyright-holders Juergen Buchmueller, R. Belmont) and ares (ISC; the ares team, Near et
al.) were read and are cited for facts, nothing copied; their notices are in NOTICE. MAME 0.285,
jgenesis, Ymir and Mednafen are run as closed boxes (programs whose output is read and whose
source is not). That was not always so: the research before the build read GPL emulator source
(Mednafen, Ymir, Kronos, Yabause, jgenesis) and srg320's unlicensed MiSTer RTL. An audit on
2026-11-13 found three pieces of the core taken from Mednafen's code and fragments of those
sources in the documents; all were removed unread and rewritten from the manuals on 2026-11-19.
[docs/provenance.md](docs/provenance.md) has that record in full.
