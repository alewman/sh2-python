# SPDX-License-Identifier: MIT
"""The middle timing level (``timing="middle"``, middle.py; docs/middle-level.md).

The judge is our own pipeline level, so what passes here is OBSERVED against it, not against
a chip; the hardware loops (rung 4's, one CPS-3 and one 32X) are run at this level as well.
The programs where the two levels part are pinned with both counts: a limit that moves must be
seen.
"""

import dataclasses
import functools
import itertools
import random
import struct

import pytest
import test_rung4
from test_state import _random_chip

from sh2_python import SH7604
from validation.rung4 import dn

LEVELS = ("pipeline", "middle", "instruction")
CODE, DATA, STACK, VECTORS = 0x06010000, 0x06020000, 0x06021000, 0x06018000
CALLED, HANDLER = CODE + 0x800, CODE + 0x840
MIRROR = 0x20000000
DT_R14, NOP, RTS, RTE = 0x4E10, 0x0009, 0x000B, 0x002B


def _chip(words, level, *, offset=0, cache=True, fetch=0, data=0, mirror=False, reads=True):
    """``words`` at CODE + ``offset`` on a board that adds ``fetch`` or ``data`` states."""
    memory, log = bytearray(0x20000), []

    def put(address, values):
        memory[address - CODE : address - CODE + 2 * len(values)] = struct.pack(
            f">{len(values)}H", *values
        )

    def read(address, width, kind):
        at = (address & 0x1FFFFFFF) - CODE
        chip.wait += fetch if 0 <= at < 0x10000 else data
        log.append((chip.clock, "r", address))
        return int.from_bytes(memory[at : at + width // 8], "big") if 0 <= at < 0x20000 else 0

    def write(address, width, value, kind):
        at = (address & 0x1FFFFFFF) - CODE
        chip.wait += data
        log.append((chip.clock, "w", address))
        if 0x10000 <= at < 0x20000 or 0 <= at < 0x100:
            memory[at : at + width // 8] = value.to_bytes(width // 8, "big")

    chip = SH7604(read, write, timing=level, sdram_refresh=False, read_cycles=reads)
    chip.bsc.cycle_states[:] = [1, 1, 1, 1]
    put(CODE + offset, words)
    put(CALLED, [RTS, NOP])
    put(HANDLER, [NOP, RTE, NOP])
    for vector in range(256):
        put(VECTORS + 4 * vector, [HANDLER >> 16, HANDLER & 0xFFFF])
    if cache:
        chip.cache.write_ccr(0x11)
    through = MIRROR if mirror else 0
    chip.R = [3, 5, 7, 9, 11, 13, 15, 17] + [DATA + through + 0x40 * i for i in range(8)]
    chip.R[13], chip.R[14], chip.R[15] = CALLED, 60, STACK + through
    chip.gbr, chip.vbr, chip.sr = DATA + through + 0x400, VECTORS, 0xF0
    chip.pc = CODE + offset
    chip._pipeline_restart()
    chip.log, chip.put = log, put
    return chip


def _turn(body, level, **board):
    """The states of one turn of ``body`` closed by DT R14, BF; the mean of twelve."""
    words = [*body, DT_R14]
    words += [0x8B00 | (-(len(words) + 2) & 0xFF)] + [NOP] * 6
    chip = _chip(words, level, **board)
    first, heads = chip.pc, []
    while len(heads) < 44:
        if chip.pc == first and chip.delay_target < 0:
            heads.append(chip.clock)
        chip.step()
        assert chip.clock < 40_000
    return (heads[43] - heads[31]) / 12


# -- random loops ------------------------------------------------------------------------------


def _pieces(rng):
    """Instructions by kind, on pointers R8-R11 that nothing changes."""

    def rr(base, n=None, m=None):
        n = rng.randrange(8) if n is None else n
        return base | n << 8 | (rng.randrange(8) if m is None else m) << 4

    pointer = rng.randrange(8, 12)
    single = [
        rr(0x300C), rr(0x2009), rr(0x6003), 0x7001 | rng.randrange(8) << 8, NOP,
        rr(0x6002, m=pointer), rr(0x6001, m=pointer), rr(0x5000, m=pointer),  # loads
        rr(0x2002, n=pointer), rr(0x2002, n=pointer), 0xCDFF,  # stores; OR.B
        rr(0x200F), rr(0x200E), rr(0x0007), rr(0x300D), rr(0x3005),  # multiplies
        0x000A | rng.randrange(8) << 8, 0x001A | rng.randrange(8) << 8, 0x400A, 0x401A,
        0x4CCF, 0x0CCF,  # STS, LDS; MAC.W, MAC.L
    ]  # fmt: skip
    several = [
        [0x0028], [0x4B1B], [0x4F13, 0x7F04], [0x7FFC, 0x4F17], [0x4F22, 0x7F04],
        [0x4F12, 0x7F04], [0x7FFC, 0x4F26], [0x7FFC, 0x4F16],  # CLRMAC, TAS, SR, PR, MACL
        [0xA000, rng.choice(single)], [0xA001, rng.choice(single), NOP],
        [0x8F00, rng.choice(single)], [0x8D00, rng.choice(single)], [0x4D0B, rng.choice(single)],
        [0x8B00, NOP], [0x8900, NOP], [0xC321],
    ]  # fmt: skip
    return rng.choice([[rng.choice(single)], [rng.choice(single)], rng.choice(several)])


def _loops(seed, count):
    rng = random.Random(seed)
    for _ in range(count):
        body = [word for _ in range(rng.randrange(2, 8)) for word in _pieces(rng)]
        yield body, rng.choice((0, 2))


@pytest.mark.parametrize("reads", [True, False], ids=["read cycles", "one-state reads"])
@pytest.mark.parametrize(
    "data", [{}, {"data": 3}, {"data": 3, "mirror": True}], ids=["fast", "slow", "slow mirror"]
)
def test_loops_in_the_cache_take_the_pipelines_states(data, reads):
    """No loop differs. The instruction level is wrong in most."""
    coarse = 0
    for body, offset in _loops(24, 40):
        board = {"offset": offset, "reads": reads, **data}
        want = _turn(body, "pipeline", **board)
        assert _turn(body, "middle", **board) == want, [hex(word) for word in body]
        coarse += _turn(body, "instruction", **board) != want
    assert coarse > 20


def test_data_cycles_come_at_the_pipelines_intervals():
    """Not the turn's length alone: each access is in its own MA slot."""
    for body, offset in _loops(25, 30):
        times = []
        for level in LEVELS[:2]:
            words = [*body, DT_R14]
            words += [0x8B00 | (-(len(words) + 2) & 0xFF)] + [NOP] * 6
            chip = _chip(words, level, offset=offset, mirror=True)
            chip.R[14] = 40
            while chip.R[14] > 20:
                chip.step()
            chip.log.clear()
            while chip.R[14] > 5:
                chip.step()
            cycles = [entry for entry in chip.log if entry[2] != 0][:60]
            times.append([(b[0] - a[0], *b[1:]) for a, b in itertools.pairwise(cycles)][:40])
        assert times[0] == times[1], [hex(word) for word in body]


# -- hardware ------------------------------------------------------------------------------------


def test_the_cps3_loops_fall_in_the_measured_spread(monkeypatch):
    monkeypatch.setattr(dn, "SH7604", functools.partial(SH7604, timing="middle"))
    test_rung4._gate(test_rung4.QUICK)


@pytest.mark.slow
def test_every_cps3_loop_falls_in_the_measured_spread(monkeypatch):
    monkeypatch.setattr(dn, "SH7604", functools.partial(SH7604, timing="middle"))
    assert sum(row["resident"] for row in test_rung4._gate(dn.LOOPS)) == 68


def test_32xspds_cached_read_takes_the_photographs_11_states(monkeypatch):
    monkeypatch.setattr(test_rung4, "SH7604", functools.partial(SH7604, timing="middle"))
    assert set(test_rung4._spd_states_per_iteration()[4:]) == {11}


# -- where the levels part (docs/middle-level.md) ----------------------------------------------

NO_CACHE = {"cache": False, "fetch": 3, "data": 3, "reads": False}
ONE_STATE = {"cache": False, "reads": False}


@pytest.mark.parametrize(
    ("body", "board", "states"),
    [
        ([0x4B1B, 0x4B1B], NO_CACHE, (34, 29, 27)),
        ([0x4F12, 0x7F04, 0x4F22, 0x7F04], {**ONE_STATE, "offset": 2}, (10, 12, 9)),
        ([0x0028, 0x8B00, NOP], {**NO_CACHE, "offset": 2}, (24, 18, 17)),
    ],
    ids=["slow fetches", "words held", "dropped fetch"],
)
def test_known_differences(body, board, states):
    assert tuple(_turn(body, level, **board) for level in LEVELS) == states


@pytest.mark.parametrize("level", LEVELS)
def test_a_line_past_a_taken_branch_is_filled_by_the_pipeline_alone(level):
    """BT taken at a line's last word (PM 7.7.5): the next line's fetch is dropped."""
    chip = _chip([NOP] * 6 + [0x0018, 0x8900 | (0x100 - 0x0E - 4) // 2], level)
    chip.put(CODE + 0x100, [NOP] * 8)
    for _ in range(12):
        chip.step()
    lines = {address & ~15 for _, kind, address in chip.log if kind == "r"}
    assert (CODE + 0x10 in lines) == (level == "pipeline")


@pytest.mark.parametrize("ahead", [2, 3])
def test_a_store_over_the_next_words_is_seen_at_once(ahead):
    ran = []
    for level in LEVELS:
        chip = _chip([0x2811] + [NOP] * 8, level)  # MOV.W R1,@R8: ADD #1,R0 over a NOP
        chip.R[1], chip.R[8] = 0x7001, CODE + 2 * ahead
        for _ in range(8):
            chip.step()
        ran.append(chip.R[0])
    assert ran == [3, 4, 4]


@pytest.mark.parametrize(("level", "states"), [("pipeline", 7), ("middle", 9), ("instruction", 8)])
def test_an_interrupts_pushes_come_early(level, states):
    """From the PC push to the first store of the handler: PM figure 7.95 gives 7."""
    chip = _chip([0xAFFE, NOP], level, mirror=True, reads=False)
    chip.put(HANDLER, [0x2802, NOP, RTE, NOP])
    chip.sr, chip.irl = 0, 8
    for _ in range(40):  # the handler and the vector are in the cache
        chip.step()
    chip.irl = 0
    for _ in range(40):
        chip.step()
    chip.log.clear()
    chip.irl = 8
    while len(chip.log) < 3:
        chip.step()
    assert [kind for _, kind, _ in chip.log[:3]] == ["w"] * 3
    assert chip.log[2][0] - chip.log[1][0] == states


# -- the carried values ----------------------------------------------------------------------------

LOAD, USE = 0x6082, 0x7001  # MOV.L @R8,R0; ADD #1,R0


def _before_the_use(level="middle", **board):
    """A chip at the ADD that uses the register the load before it brings."""
    chip = _chip([NOP, LOAD, USE, NOP, USE, NOP], level, offset=2, **board)
    chip.put(CODE, [NOP])
    warm = chip.R[:]
    for _ in range(6):
        chip.step()
    chip.R, chip.pc = warm, CODE + 2
    chip._pipeline_restart()
    chip.step(), chip.step()
    return chip


def test_a_saved_state_holds_the_carried_values_and_names_its_level():
    chip = _before_the_use()
    saved = chip.capture_state()
    assert saved.timing == "middle"
    # The multiplier's end, the loaded register, the last MA in the next EX's slot.
    assert saved.pipeline[6:9] == (0, 1, 1)
    fresh = _before_the_use()
    fresh.step()
    fresh.restore_state(saved)
    assert fresh.step() == chip.step() == 2
    dropped = (*saved.pipeline[:8], 0, *saved.pipeline[9:])
    fresh.restore_state(dataclasses.replace(saved, pipeline=dropped))
    assert fresh.step() == 1  # so two turns of a loop are the same only with them equal


def test_a_moved_pc_and_a_bare_state_carry_nothing():
    chip = _before_the_use()
    saved = chip.capture_state()
    chip.pc = CODE + 10  # the host's: another ADD on the register, in the same line
    assert chip.step() == 1
    chip.restore_state(saved)
    bare = dataclasses.replace(saved, pc=CODE + 8, pipeline=(), timing="")
    chip.restore_state(bare)  # at a new longword, which would split a carried MA's slot
    assert chip.step() == 1


@pytest.mark.parametrize("level", LEVELS)
def test_a_pc_moved_before_the_capture_is_moved_in_the_state(level):
    """Every level: nothing fetched for the old stream may run at the new address."""
    chip, fresh = _before_the_use(level), _before_the_use(level)
    chip.pc = CODE + 8  # ADD #1,R0: the load's result, and another longword
    fresh.restore_state(chip.capture_state())
    fresh.bsc.cycle_states[:] = chip.bsc.cycle_states  # the test's own, not a register's
    assert fresh.capture_state() == chip.capture_state()
    turns = [[(c.step(), c.clock, c.pc, c.R[0]) for _ in range(6)] for c in (chip, fresh)]
    assert turns[0] == turns[1]


def test_an_exception_leaves_the_handler_nothing_carried():
    states = []
    for after_the_load in (True, False):
        chip = _before_the_use()
        if not after_the_load:
            chip.step()
        chip._read_fetch(HANDLER)  # its line is in the cache
        chip.sr, chip.irl = 0, 8
        chip.step()
        assert chip.pc == HANDLER
        states.append(chip.step())
    assert states == [1, 1]


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("other", LEVELS)
def test_a_state_goes_back_only_to_its_own_level(level, other):
    saved = _before_the_use(level).capture_state()
    chip = _before_the_use(other)
    before = chip.capture_state()
    if level == other:
        chip.restore_state(saved)
        return
    with pytest.raises(ValueError, match=f'"{level}" level, this chip runs "{other}"'):
        chip.restore_state(saved)
    assert chip.capture_state() == before
    chip.restore_state(dataclasses.replace(saved, pipeline=()))  # nothing in flight: welcome


@pytest.mark.parametrize("level", LEVELS[1:])
@pytest.mark.parametrize("seed", range(12))
def test_a_random_program_goes_on_the_same_from_a_state(seed, level, monkeypatch):
    monkeypatch.setattr("test_state.SH7604", functools.partial(SH7604, timing=level))
    runs = []
    for cut in (None, random.Random(seed).randrange(1, 200)):
        chip, log, fresh = _random_chip(seed)
        for n in range(300):
            if n == cut:
                saved = chip.capture_state()
                chip = fresh()
                chip.restore_state(saved)
            log.append(("s", chip.step(), chip.clock, chip.pc))
        runs.append((log, chip.capture_state()))
    assert runs[0] == runs[1]
