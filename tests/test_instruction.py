# SPDX-License-Identifier: MIT
"""Rung 3i: the instruction timing level (``timing="instruction"``, instruction.py).

The level's rule is PM table 7.2's states counted as PM 7.3 counts them (the interval from an
instruction's EX to the next one's), with each access's and each new fetch's states beyond
one added. These tests pin that rule on PM's own case (one-state memory, no contention),
where the table's minimums are exact, and record where the level and the pipeline level
part company (the overrun fetches, the IF/MA splits, the multiplier): the pipeline level
stays the specification of the chip's timing, this level is a board's coarser choice
(docs/timing.md, "The instruction level").
"""

import itertools
import struct

import pytest
from test_pipeline import CODE, DATA, HANDLER, STACK, VECTORS
from test_rung4 import SPD_AT, SPD_LOOP, SPD_POOL

from sh2_python import SH7604
from sh2_python._decode import decode_index
from sh2_python.pipeline import CLASSES, EXCEPTIONS, TAKEN_EXTRA

NOP = 0x0009
LOAD = 0x6A92  # MOV.L @R9,R10
ADD = 0x321C  # ADD R1,R2
STORE = 0x2B82  # MOV.L R8,@R11
MOV = 0x6213  # MOV R1,R2
SHLL = 0x4100  # SHLL R1
MULS_W = 0x243F  # MULS.W R3,R4
STS_MACL = 0x051A  # STS MACL,R5

_INDEX = decode_index()


THROUGH = 0x20000000  # the cache-through space (HM table 8.2)


def _board(program, *, timing="instruction", waits=None, offset=0, sr=0, cached_code=False):
    """PM's test board (test_pipeline's): one-state memory, ``waits`` added by the board at
    those addresses. The cache is off, unless ``cached_code``: then the program's lines are
    in the cache before the first step (PM 7.4.2's case: fetches without bus cycles) and the
    data, the stack and the vectors are reached through the cache-through space, one state
    each."""
    waits = waits or {}
    memory = bytearray(0x10000)
    low = bytearray(0x400)
    for vector, address in VECTORS.items():
        low[4 * vector : 4 * vector + 4] = address.to_bytes(4, "big")
    base = CODE + offset
    code = b"".join(struct.pack(">H", w) for w in program)
    memory[base - CODE : base - CODE + len(code)] = code
    memory[HANDLER - CODE : HANDLER - CODE + 64] = struct.pack(">H", NOP) * 32
    memory[STACK - CODE : STACK - CODE + 8] = struct.pack(">II", CODE + 0x100, 0)
    chip: SH7604

    def read(address, width, kind):
        chip.wait += waits.get(address, 0)
        if address < len(low):
            return int.from_bytes(low[address : address + width // 8], "big")
        offset_ = (address & 0x1FFFFFFF) - CODE
        if 0 <= offset_ < len(memory):
            return int.from_bytes(memory[offset_ : offset_ + width // 8], "big")
        return 0

    def write(address, width, value, kind):
        chip.wait += waits.get(address, 0)
        offset_ = (address & 0x1FFFFFFF) - CODE
        if 0 <= offset_ < len(memory):
            memory[offset_ : offset_ + width // 8] = value.to_bytes(width // 8, "big")

    chip = SH7604(read, write, timing=timing, read_cycles=False)
    chip.bsc.cycle_states[:] = [1, 1, 1, 1]  # PM's one-state memory
    chip.R = [DATA + 0x40 * i for i in range(16)]
    chip.R[15] = STACK
    chip.gbr = 0x10
    chip.sr = sr
    chip.pc = base
    if cached_code:
        chip.cache.write_ccr(0x01)  # CE
        for line in range(base & ~15, base + 2 * len(program), 16):
            chip._read_fetch(line)
        chip.R = [THROUGH | r for r in chip.R]
        chip.vbr = THROUGH
        chip.gbr = THROUGH | chip.gbr
        chip.clock = 0
        chip._wb_end = 0
    return chip


def _first_opcode_of_each_form():
    seen = {}
    for opcode, form in enumerate(_INDEX):
        if form is not None and (form.mnemonic, form.operands) not in seen:
            seen[(form.mnemonic, form.operands)] = (opcode, form)
    return list(seen.values())


#: Conditional branches have their own test below (taken and not taken).
FORMS = [f for f in _first_opcode_of_each_form() if not f[1].pipeline.startswith("branch_cond")]


def test_the_level_is_chosen_at_construction_and_checked():
    assert SH7604(lambda *a: 0, lambda *a: None).timing == "pipeline"
    with pytest.raises(ValueError):
        SH7604(lambda *a: 0, lambda *a: None, timing="cycle")


@pytest.mark.parametrize("opcode,form", FORMS, ids=lambda f: getattr(f, "mnemonic", ""))
def test_every_form_takes_its_table_states_on_one_state_memory(opcode, form):
    """PM 7.3 / table 7.2: on one-state memory with no contention an instruction's
    execution states are the table's (a not-taken conditional branch: 1)."""
    chip = _board([opcode, NOP, NOP, NOP], cached_code=True)
    states = chip.step()
    assert states == CLASSES[form.pipeline].states, (hex(opcode), form.mnemonic)


@pytest.mark.parametrize(
    "opcode,t,taken",
    [(0x8902, 1, True), (0x8902, 0, False), (0x8B02, 0, True), (0x8B02, 1, False),
     (0x8D02, 1, True), (0x8D02, 0, False), (0x8F02, 0, True), (0x8F02, 1, False)],
    ids=["BT taken", "BT not", "BF taken", "BF not", "BT/S taken", "BT/S not", "BF/S taken",
         "BF/S not"],
)  # fmt: skip
def test_conditional_branches_take_table_a50s_counts(opcode, t, taken):
    """PM table A.50: BT/BF 3 taken, 1 not; BT/S, BF/S 2 taken, 1 not."""
    chip = _board([opcode, NOP, NOP, NOP, NOP, NOP], sr=t, cached_code=True)
    form = _INDEX[opcode]
    want = 1 + (TAKEN_EXTRA[form.pipeline] if taken else 0)
    assert chip.step() == want


def test_an_access_pays_its_states_beyond_one():
    """A load whose cycle the board stretches by 2 WAIT states lasts 1 + 2 (code cached)."""
    chip = _board([LOAD, NOP], waits={DATA + 0x40 * 9: 2}, cached_code=True)
    assert chip.step() == 3


def test_a_fetch_pays_its_states_beyond_one_once_a_longword():
    """A longword fetch of 3 states (2 WAIT) is paid by the instruction at 4n; the one at
    4n + 2 comes with it (PM 7.4.2)."""
    chip = _board([NOP, NOP, NOP, NOP], waits={CODE: 2, CODE + 4: 2})
    assert [chip.step() for _ in range(4)] == [3, 1, 3, 1]


def test_exceptions_take_the_states_pm_draws_from_their_ex_to_the_handlers():
    """PM figures 7.95, 7.97: an interrupt 9 states, an illegal instruction 8 (one-state
    memory: the pushes and the vector read cost nothing extra)."""
    chip = _board([NOP] * 8, cached_code=True)
    chip.irl = 5
    assert chip.step() == EXCEPTIONS["interrupt"].states
    assert chip.pc == HANDLER
    chip = _board([0xFFFF, NOP, NOP], cached_code=True)
    assert chip.step() == EXCEPTIONS["illegal"].states
    assert chip.pc == HANDLER


def test_the_levels_agree_where_pm_draws_no_contention():
    """Register-only code on one-state memory: no MA, so no IF/MA split, no load-use, no
    multiplier: the two levels give the same total, instruction for instruction."""
    program = [ADD, MOV, SHLL, NOP, ADD, MOV, SHLL, NOP, ADD, NOP, NOP, NOP]
    totals = {}
    for timing in ("pipeline", "instruction"):
        chip = _board(program, timing=timing)
        totals[timing] = [chip.step() for _ in range(11)][1:]  # after the first fetch
    assert totals["pipeline"] == totals["instruction"] == [1] * 10


def test_pm_figure_7_5_counts_at_the_instruction_level():
    """PM 7.3's example (figure 7.5): a load from 2-state code with a 3-state MA, an ADD,
    a store. PM counts 5 + 1 + 1 = 7 states for the three (the pipeline level 6, with the
    SH-2's longword fetches: test_pipeline's figure 7.5, ruling C14); the instruction level
    gives 5 + 2 + 1 = 8: the load's fetch (2) and MA (3) run back to back, and the ADD pays
    the next longword's fetch, which the pipeline hides in the load's slots."""
    waits = {CODE: 1, CODE + 4: 1, DATA + 0x40 * 9: 2}
    chip = _board([LOAD, ADD, STORE, MOV, NOP, NOP], waits=waits, offset=2)
    assert [chip.step() for _ in range(3)] == [5, 2, 1]


def test_the_multiplier_is_not_modelled():
    """The level's stated difference: STS MACL right after MULS.W waits for the
    multiplier's two mm states at the pipeline level (PM figure 7.56), not at this one."""
    program = [MULS_W, STS_MACL, NOP, NOP, NOP, NOP, NOP, NOP]
    sums = {}
    for timing in ("pipeline", "instruction"):
        chip = _board(program, timing=timing, cached_code=True)
        sums[timing] = sum(chip.step() for _ in range(4))
    assert sums["instruction"] == 4
    assert sums["pipeline"] > sums["instruction"]


def _spd(timing):
    """test_rung4's 32xspd board, at ``timing``: states per iteration."""
    area1, area3 = bytearray(0x2000), bytearray(0x20000)
    area1[SPD_AT & 0x1FFF : (SPD_AT & 0x1FFF) + 20] = struct.pack(">10H", *SPD_LOOP)
    for address, value in SPD_POOL.items():
        area1[address & 0x1FFF : (address & 0x1FFF) + 4] = value.to_bytes(4, "big")

    def region(address):
        if (address >> 25) & 3 == 1:
            return area1, address & 0x1FFF
        return area3, address & 0x1FFFF

    def read(address, width, kind):
        memory, offset = region(address)
        return int.from_bytes(memory[offset : offset + width // 8], "big")

    def write(address, width, value, kind):
        memory, offset = region(address)
        memory[offset : offset + width // 8] = value.to_bytes(width // 8, "big")

    chip = SH7604(read, write, timing=timing)
    chip.cache.write_ccr(0x11)
    chip.pc = SPD_AT
    arrivals = []
    while len(arrivals) < 40:
        if chip.pc == SPD_AT + 4 and chip.delay_target < 0:
            arrivals.append(chip.clock)
        chip.step()
    return [b - a for a, b in itertools.pairwise(arrivals)][4:]


def test_32xspd_cached_read_loop_runs_faster_than_the_chip_at_this_level():
    """The one hardware number at instruction level (the 32xspd photograph, rung 4): the
    pipeline level gives the chip's 11 states an iteration; this level gives 9 (8
    instructions + the taken BF/S's 1), without the two MA/IF splits. A recorded difference,
    not a pass: the level runs this loop 18 % fast."""
    assert set(_spd("pipeline")) == {11}
    assert set(_spd("instruction")) == {9}


def test_the_same_bus_cycles_in_the_same_order_without_overrun_fetches():
    """Data cycles are the pipeline level's, in order; only fetches differ (no overruns)."""
    program = [LOAD, STORE, ADD, 0x8902, NOP, NOP, LOAD, STORE, NOP, NOP, NOP, NOP]
    cycles = {}
    for timing in ("pipeline", "instruction"):
        seen = []
        chip = _board(program, timing=timing, sr=1)
        read, write = chip.read, chip.write

        def r(address, width, kind, read=read, seen=seen):
            seen.append(("r", address, width))
            return read(address, width, kind)

        def w(address, width, value, kind, write=write, seen=seen):
            seen.append(("w", address, width, value))
            write(address, width, value, kind)

        chip.read, chip.write = r, w
        for _ in range(7):
            chip.step()
        cycles[timing] = [c for c in seen if not (CODE <= c[1] < CODE + 0x100)]
    assert cycles["pipeline"] == cycles["instruction"]


def test_without_refresh_the_bsc_makes_no_refresh_cycle():
    """``sdram_refresh=False``: the 32X's boot-ROM BSC values, no REFRESH call."""
    from sh2_python.bus import REFRESH

    kinds = []

    def read(address, width, kind):
        kinds.append(kind)
        return 0

    for refresh, expect in ((True, True), (False, False)):
        kinds.clear()
        chip = SH7604(read, lambda *a: None, sdram_refresh=refresh)
        for address, value in ((0xFFFFFFE0, 0xA55A0001), (0xFFFFFFE8, 0xA55A0055),
                               (0xFFFFFFEC, 0xA55A0AB8), (0xFFFFFFF0, 0xA55A0008),
                               (0xFFFFFFF8, 0xA55A0059)):  # fmt: skip
            chip.bsc.write(address, 32, value)
        chip.clock = 5000
        chip._service_events()
        assert any(k & REFRESH for k in kinds) is expect
