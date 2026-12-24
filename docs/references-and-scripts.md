<!-- SPDX-License-Identifier: MIT -->
# References and scripts: what is fetched, and what each script does

> Moved from README.md on 2026-12-22 (its "What is fetched" and "Scripts" sections, as they stood
> at commit `19249d5`), when the README was shortened. One paragraph was corrected against the
> pin lists as it moved; the correction is marked.

## What is fetched

Nothing third-party is committed but two small extracts, each attributed:
`validation/rung4/dn_p2.json` (from Dunkley's CC-BY-4.0 companion data, by
`scripts/extract_dn_rung4.py`) and the ten words of 32xspd's cached-read loop in
`tests/test_rung4.py`. `scripts/fetch_references.py` rebuilds
`reference/` (about 70 MB) from `scripts/pinned_files.json` (9 files pinned by
SHA-256: the SH7604 hardware manual, three editions of the SH-1/SH-2
programming manual, Dunkley's CPS3 measurements and their data, the 32xspd
benchmark and its hardware photograph) and
`scripts/pinned_repos.json` (6 repositories at full commit SHAs, sparse:
MAME 0.285, ares, jgenesis, the 32XDK bulletins and wiki, and the optional SH-4
SingleStepTests corpus).

**Corrected 2026-12-22.** Until this date the paragraph above said 10 files, Mednafen 1.32.1
among them, and 12 repositories, with PicoDrive, Kronos, Yabause, Ymir and the Saturn and 32X
MiSTer SH-2 RTL. Those six pins were removed on 2026-11-24 and Mednafen's tarball pin on
2026-11-25 ([provenance.md](provenance.md), "Closed-box sources removed"); the counts here are
those of the two pin lists at commit `19249d5`. jgenesis (GPL-3.0) is still fetched, unopened,
only because the rung-1 harness in emu-tools-gpl builds its `sh2-emu` crate.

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
| `scripts/mame_trace.py` | MAME 0.285 per-instruction trace of either 32X SH-2 with its on-chip I/O accesses, and with `--bus` its external ones ([mame-oracle.md](mame-oracle.md)) |
| `scripts/extract_pm_tables.py`, `scripts/gen_decode.py` | PM table A.50 from the PDF, and the decode table from it |
| `$EMU_TOOLS_GPL/tools/sh2-python/build_jgenesis_harness.py` | the rung-1 referee harness around jgenesis' `sh2-emu`: a GPL tool kept outside this repository (docs/provenance.md, "History"); run from this checkout |
| `validation/rung1/` | the rung-1 corpus: generator, MAME runner, gate, rulings |
| `validation/rung2/replay.py` | the rung-2 replay of a MAME bus trace |
| `scripts/extract_dn_rung4.py` | DN/DP's P2 loops, samples and purge values from the companion into `validation/rung4/dn_p2.json` |
| `validation/rung4/dn.py`, `sh2asm.py` | the rung-4 run: P2's routines rebuilt (a small assembler for their forms) on a CPS3-like bus |
| `scripts/seeded_faults.py` | puts one-line faults into a copy of the core and sees that `tests/test_read_cycles.py` catches each |
| `benchmarks/harness_speed.py` | instructions per second on the minimal harness |

