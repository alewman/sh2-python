#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Put one-line faults into a copy of the core and see that the tests catch each.

    python scripts/seeded_faults.py            # the test files against every fault
    python scripts/seeded_faults.py 0 20       # the first twenty only (a slow machine: in parts)

Only the read cycles (docs/read-cycles.md), a state without pipeline data, a trap's fetches and the
middle timing level (docs/middle-level.md) have faults here so far; the tests named in ``TESTS`` run
against each.
The unchanged copy runs first and must pass. A fault counts as caught when pytest exits 1 (a test
failed) or runs past the time limit; any other exit is an error of the fault, not a catch.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECONDS = 120
CORE, BSC, CPU, PIPE, MIDDLE = "_core.py", "bsc.py", "cpu.py", "pipeline.py", "middle.py"
TESTS = ["tests/test_middle.py", "tests/test_read_cycles.py", "tests/test_state.py"]

#: (name, file, text, replacement, which occurrence of the text).
FAULTS = [
    ("no extra state on a cache-through read", CORE,
     "self.clock += self._read_extra\n        return self._bus_read",
     "return self._bus_read", 0),
    ("the extra state beside the buffered write", CORE,
     "            self.clock = self._wb_end\n        self.clock += self._read_extra\n"
     "        return",
     "            self.clock = self._wb_end - 1\n        self.clock += self._read_extra\n"
     "        return", 0),
    ("a fetch with the cache off skips it", CORE,
     "value = self._through_read(address, 32, FETCH | THROUGH)",
     "value = self._bus_read(address, 32, FETCH | THROUGH)", 0),
    ("a cache-through fetch skips it", CORE,
     "value = self._through_read(address, 32, FETCH | THROUGH)",
     "value = self._bus_read(address, 32, FETCH | THROUGH)", 1),
    ("a data read with the cache off skips it", CORE,
     "return self._through_read(address, width, THROUGH)",
     "return self._bus_read(address, width, THROUGH)", 0),
    ("a cache-through data read skips it", CORE,
     "return self._through_read(address, width, THROUGH)",
     "return self._bus_read(address, width, THROUGH)", 1),
    ("TAS skips it", CORE, "self._through_read(address, 8, THROUGH)",
     "self._bus_read(address, 8, THROUGH)", 0),
    ("a DMA read pays it", CORE,
     "return self._bus_read(address, width, kind)  # DMA",
     "return self._through_read(address, width, kind)  # DMA", 0),
    ("no search state on a miss", CORE,
     "self.clock += self._read_extra\n        if cache.ccr", "if cache.ccr", 0),
    ("the search state after ID and OD are asked", CORE,
     "self.clock += self._read_extra\n        if cache.ccr & (CCR_ID if kind & FETCH else CCR_OD):",
     "if not cache.ccr & 6:\n            self.clock += self._read_extra\n"
     "        if cache.ccr & (CCR_ID if kind & FETCH else CCR_OD):", 0),
    ("a cache switched off behind a write: no extra state", CORE,
     "                    self.clock += self._read_extra\n", "", 0),
    ("idle states on the same area", CORE,
     "elif area == self._idle_area:\n            return", "elif False:\n            return", 0),
    ("a write needs none at IW = 0", CORE, "states = states or 1", "states = states", 0),
    ("a write always takes one", CORE, "states = states or 1", "states = 1", 0),
    ("the number of the area that comes", CORE,
     "self.bsc.idles[self._idle_area]", "self.bsc.idles[area]", 0),
    ("the gap is not subtracted", CORE,
     "if self.clock < self._idle_from + states:\n            self.clock = self._idle_from + states",
     "self.clock += states", 0),
    ("a fill does not wait", CORE,
     "if self._idle_area >= 0:\n            self._idle(area, False)\n"
     "        self.access_width = 32",
     "self.access_width = 32", 0),
    ("a fill is not waited for", CORE,
     "if self._idle_cycles:\n            self._idle_area, self._idle_from = area, self.clock",
     "self._idle_area = -1", 0),
    ("a read does not wait", CORE,
     "if self._idle_area >= 0 and not kind & VECTOR:", "if False:", 0),
    ("a vector fetch waits", CORE,
     "if self._idle_area >= 0 and not kind & VECTOR:", "if self._idle_area >= 0:", 0),
    ("a read is not waited for", CORE,
     "if self._idle_cycles and not kind & VECTOR:", "if False:", 0),
    ("a vector fetch is waited for", CORE,
     "if self._idle_cycles and not kind & VECTOR:", "if self._idle_cycles:", 0),
    ("a write does not wait", CORE, "self._idle(area, True)\n", "pass\n", 0),
    ("a DMA unit does not wait", CORE,
     "                self._idle(area, False)\n            self.access_width = 32",
     "                pass\n            self.access_width = 32", 0),
    ("a DMA unit is not waited for", CORE,
     "            if self._idle_cycles:\n                self._idle_area, self._idle_from",
     "            if False:\n                self._idle_area, self._idle_from", 0),
    ("the width of a read", CORE, "self.access_width = width\n        if self._sdram",
     "if self._sdram", 0),
    ("the width of a write", CORE, "self.access_width = width\n        cycle", "cycle", 0),
    ("the width of a fill", CORE, "        self.access_width = 32\n        if", "        if", 0),
    ("the width of a DMA unit", CORE,
     "            self.access_width = 32\n            port", "            port", 0),
    ("IW read one area off", BSC, "wcr >> (8 + 2 * area)", "wcr >> (6 + 2 * area)", 0),
    ("IW = 11 as three", BSC, "min((wcr >> (8 + 2 * area)) & 3, 2)",
     "(wcr >> (8 + 2 * area)) & 3", 0),
    ("a release leaves the last read", BSC, "self.chip._idle_area = -1", "pass", 0),
    ("the last read not loaded", BSC,
     "self.chip._idle_area, self.chip._idle_from = values[28], values[29]", "pass", 0),
    ("a bare state keeps the last read", CPU,
     "        self._idle_area = -1\n        self.bsc.forget", "        self.bsc.forget", 0),
    ("a bare state keeps the buffered write", CPU,
     "self._wb_end = self._ccr_at = self._p_mm_end = 0", "self._ccr_at = self._p_mm_end = 0", 0),
    ("a bare state keeps the purge behind it", CPU,
     "self._wb_end = self._ccr_at = self._p_mm_end = 0", "self._wb_end = self._p_mm_end = 0", 0),
    ("a bare state keeps the multiplier", CPU,
     "self._wb_end = self._ccr_at = self._p_mm_end = 0", "self._wb_end = self._ccr_at = 0", 0),
    ("a bare state keeps the banks and the refresh", CPU,
     "        self.bsc.forget_times()\n", "", 0),
    ("a bare state keeps the refresh", BSC, "        self.chip._refresh_end = 0\n\n", "\n", 0),
    ("a bare state keeps the banks", BSC,
     "        self._ready = [[0, 0] for _ in range(4)]\n"
     "        self._pre_ok = [[0, 0] for _ in range(4)]\n        self.chip._refresh_end = 0",
     "        self.chip._refresh_end = 0", 0),
    ("idle cycles from another chip's state", CPU,
     "if not self._idle_cycles:", "if False:", 0),
    ("a trap's third fetch is not made", PIPE,
     "            self._place(ex)\n        if", "            pass\n        if", 0),
    ("a trap's third fetch in a slot that is over", PIPE,
     "            self._place(ex)\n        if", "            self._place(ex - 3)\n        if", 0),
    ("a slave has idle states", CPU, 'read_cycles and mode == "master"', "read_cycles", 0),
    ("off by default", CPU, "read_cycles: bool = True", "read_cycles: bool = False", 0),
    ("read_cycles=False keeps the extra state", CPU, "1 if read_cycles else 0", "1", 0),
    ("read_cycles=False keeps the idle states", CPU,
     'read_cycles and mode == "master"', 'mode == "master"', 0),
    ("middle: the last MA is not carried", MIDDLE,
     "self._p_lu_slot = 1 if mas and mas[-1] == 1 + stall else 0", "self._p_lu_slot = 0", 0),
    ("middle: the carried values are not in a loaded state", PIPE,
     "            self._p_fetch_line, self._p_mm_end, self._p_lu_dest, self._p_lu_slot,\n"
     "            self._fl0, self._fv0, self._fl1, self._fv1,\n"
     "            self._wb_end, self._ccr_at, self._ccr_value,\n        ) = values[:16]",
     "            self._p_fetch_line, *_,\n        ) = values[:16]\n"
     "        self._fl0, self._fv0, self._fl1, self._fv1 = values[9:13]\n"
     "        self._wb_end, self._ccr_at, self._ccr_value = values[13:16]",
     0),
    ("middle: the loaded register is not carried", MIDDLE,
     "self._p_lu_dest = self._load_dest[op]", "self._p_lu_dest = 0", 0),
    ("middle: the multiplier's end is not carried", MIDDLE,
     "self._p_mm_end = opened + took + plan.mm", "pass", 0),
    ("middle: the multiplier's end is that of its MA", MIDDLE,
     "self._p_mm_end = opened + took + plan.mm", "self._p_mm_end = opened + took", 0),
    ("middle: no load-use split", MIDDLE, "self._uses[op] & self._p_lu_dest", "0", 0),
    ("middle: no split with a fetch", MIDDLE, "or (new and stall == 0)", "or False", 0),
    ("middle: a split where the next ID is held", MIDDLE, "or (new and stall == 0)", "or new", 0),
    ("middle: a slot's fetch by its own address", MIDDLE,
     "new = target & 2 if target >= 0 else not pc & 2", "new = not pc & 2", 0),
    ("middle: no split inside an instruction", MIDDLE,
     "stall if new and stall and plain else -1", "-1", 0),
    ("middle: MAC at table 7.2's 3 states", MIDDLE,
     "1 + stall if plain else self._states[op]", "self._states[op]", 0),
    ("middle: the accesses back to back", MIDDLE,
     "self.clock = self._i_open = self._p_ex + slot + self._i_extra",
     "self._i_open = self.clock", 0),
    ("middle: the clock does not step back", MIDDLE,
     "self.clock = ex + states + self._i_extra",
     "self.clock = max(self.clock, ex + states + self._i_extra)", 0),
    ("middle: a fetch pays its first state", MIDDLE,
     "                self.clock -= 1  # its first", "                pass  # its first", 0),
    ("middle: a moved PC keeps the carried values", MIDDLE,
     "            self._p_lu_slot = 0\n        if start", "            pass\n        if start", 0),
    ("middle: an exception keeps them", MIDDLE,
     "external)\n        self._p_lu_slot = 0", "external)", 0),
    ("middle: a refetch keeps them", PIPE,
     "        self._p_lu_dest = 0\n        self._p_lu_slot = -1\n        self._fl0",
     "        self._p_lu_dest = 0\n        self._fl0", 0),
    ("a state forgets that the host moved the PC", PIPE,
     "self._p_pc = ring[48]", "self._p_pc = self.pc", 0),
    ("middle: a state does not name its level", CPU, "            timing=self.timing,\n", "", 0),
    ("middle: another level's state is taken", CPU,
     'if state.pipeline and state.timing not in ("", self.timing):', "if False:", 0),
]  # fmt: skip


def seeded(source: str, text: str, replacement: str, which: int) -> str:
    parts = source.split(text)
    if len(parts) < which + 2:
        raise SystemExit(f"not in the source: {text!r}")
    return text.join(parts[: which + 1]) + replacement + text.join(parts[which + 1 :])


def run(package: Path) -> int | None:
    """pytest's exit code on the copy, or None past the time limit."""
    env = {**os.environ, "PYTHONPATH": str(package.parent), "PYTHONDONTWRITEBYTECODE": "1"}
    path = f"pythonpath={package.parent} tests ."
    command = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-o", path]
    command += TESTS
    try:
        return subprocess.run(
            command, cwd=ROOT, env=env, timeout=SECONDS, capture_output=True, check=False
        ).returncode
    except subprocess.TimeoutExpired:
        return None


def main() -> int:
    first, last = (int(a) for a in sys.argv[1:3]) if len(sys.argv) > 2 else (0, len(FAULTS))
    faults, missed = FAULTS[first:last], []
    with tempfile.TemporaryDirectory() as folder:
        package = Path(folder) / "sh2_python"
        shutil.copytree(
            ROOT / "src" / "sh2_python", package, ignore=shutil.ignore_patterns("__pycache__")
        )
        if run(package) != 0:
            raise SystemExit("the unchanged copy does not pass")
        for name, file, text, replacement, which in faults:
            path = package / file
            source = path.read_text()
            path.write_text(seeded(source, text, replacement, which))
            code = run(package)
            path.write_text(source)
            caught = code in (1, None)
            print(f"{'caught' if caught else 'MISSED'}  {name}" + ("" if caught else f" ({code})"))
            if not caught:
                missed.append(name)
    print(f"{len(faults) - len(missed)} of {len(faults)} caught")
    return 1 if missed else 0


if __name__ == "__main__":
    raise SystemExit(main())
