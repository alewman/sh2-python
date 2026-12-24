<!-- SPDX-License-Identifier: MIT -->
# Interface: the bus, the pins, the fetch filter, save states

> Moved whole from README.md on 2026-12-22 (its "Interface" section, as it stood at commit
> `19249d5`), when the README was shortened. The bus contract was first proposed in
> [handoff-brief.md](handoff-brief.md), "The bus contract"; [start-here.md](start-here.md), "The
> bus as the board sees it", explains it.


The bus is two callables, one call per external bus cycle, at `chip.clock` (φ states since
construction): `read(address, width, kind) -> int` and `write(address, width, value, kind)`
(docs/handoff-brief.md, "The bus contract"). Inside a callback the board may add WAIT
states to `chip.wait` and change the pins. `chip.access_width` there is the width of the access the cycle
belongs to (8, 16 or 32): two 16-bit cycles of one longword say 32, two word accesses 16; a line
fill's cycles say 32. A callback must not make an access on the same chip: the width of the inner one
would stay for the rest of the outer one.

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
- **Read cycles**: `SH7604(..., read_cycles=True)`, the default, charges the state a read costs
  outside the cache and the idle cycles after a read ([read-cycles.md](read-cycles.md)). A board
  whose bus was given to another master between two accesses says so with
  `chip.bsc.bus_released()`: no idle cycle follows arbitration (HM 7.9). A slave chip has none.
- **State**: `chip.capture_state()` and `restore_state()` (a `ChipState`); the FRT's part of
  `ChipState.internal` holds the FTI level and the captures in flight.
  `ChipState.version` numbers the layout: `restore_state()` refuses any other with a
  `ValueError` and leaves the chip as it was (2 since 2026-12-23, when the watchdog's two read
  latches joined; 3 since 2026-12-24, with the bus controller's last read; 4 the same day, with the timing level's name:
  a state with something in flight goes back only to its own level; states from before carry no number and are refused too).

