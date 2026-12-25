<!-- SPDX-License-Identifier: MIT -->
# Changelog

What a board or a program that uses this core will notice. The full record is
[docs/status.md](docs/status.md) and the commits.

## Unreleased (0.1.0.dev0)

### 2026-12-24

- **Every timing moves by default.** A CPU read outside the cache costs one state more, a cache miss
  one state to search first, and WCR's idle cycles follow a read (Hitachi's SH7604 manual, 7.11.2 and
  7.9; [docs/read-cycles.md](docs/read-cycles.md)). `SH7604(..., read_cycles=False)` gives the old
  timing. Three things in it are HYPOTHESIS: a whole state at every read in a row (one photograph of a
  32X has about half); no idle cycles in slave mode; and the master of a two-chip board gets idle
  cycles where the bus changed hands until the board calls `chip.bsc.bus_released()`.
- **`TRAPA` and illegal instructions** at an address that is a multiple of 4 make the manual's bus fetch of the
  third instruction (figures 7.93, 7.97). It was missing there and could come 64 slots later; with
  `read_cycles=False` this is the only timing that differs from before.
- **Save states had layout 3** before the middle level came; a state of another layout is refused (`ValueError`). A state without
  pipeline data no longer keeps the taking chip's own unfinished accesses.
- **A third timing level**, `SH7604(..., timing="middle")`: the instruction level with the load-use,
  fetch and multiplier stalls between instructions ([docs/middle-level.md](docs/middle-level.md)). The
  default and the other two levels do not change.
- **Save states have layout 4** and name their timing level (`ChipState.timing`): one with something in
  flight is refused at another level. A host's change of `chip.pc` between the last step and the
  capture is in the state now; the chip that loaded it kept the old stream's fetches.
- New in a data callback: `chip.access_width`, the width of the access the bus cycle belongs to.
