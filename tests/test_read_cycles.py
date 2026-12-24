# SPDX-License-Identifier: MIT
"""The read's extra cycle, the fill's search cycle, the idle cycles (docs/read-cycles.md).

DOC: HM 7.11.2 (figures 8.4, 8.6, 8.7), 7.9 (figure 7.47), 7.2.3. The bus here has no waits, so
an ordinary cycle is 2 states (HM 7.4.1); areas 1 to 3 have 32-, 16- and 32-bit ports.
"""

import pytest

from sh2_python import DMA, SH7604
from sh2_python.bus import VECTOR

BCR2, WCR = 0xFFFFFFE4, 0xFFFFFFE8
CCR = 0xFFFFFE92
THROUGH = 0x20000000
AREA = (0x00000000, 0x02000000, 0x04000000, 0x06000000)
NOP = 0x0009


def board(*, idle=(0, 0, 0, 0), cache=False, words=(), **options):
    """A chip and a log of (op, area, width, chip.clock, access_width) per callback; ``idle`` is
    WCR's IW field of areas 0 to 3, ``words`` a program at 0."""
    log = []

    def read(address, width, kind):
        log.append(("r", address >> 25, width, chip.clock, chip.access_width))
        code = [*words, *[NOP] * 8]
        at = address // 2
        pair = code[at : at + 2] if address < 2 * len(code) - 2 else (NOP, NOP)
        return (pair[0] << 16 | pair[1]) if width == 32 else pair[0]

    def write(address, width, value, kind):
        log.append(("w", address >> 25, width, chip.clock, chip.access_width))

    chip = SH7604(read, write, **options)
    chip._write(BCR2, 32, 0xA55A0000 | 0b11_10_11_00)
    wcr = sum(field << (8 + 2 * area) for area, field in enumerate(idle))
    chip._write(WCR, 32, 0xA55A0000 | wcr)
    if cache:
        chip._write(CCR, 8, 0x01)
    log.clear()
    return chip, log


def states(chip, access):
    start = chip.clock
    access()
    return chip.clock - start


def started(log):
    return [entry[3] for entry in log]


# -- rule 1 -----------------------------------------------------------------------------------


@pytest.mark.parametrize("area", range(4))
@pytest.mark.parametrize("width", [8, 16, 32])
def test_a_cache_through_read_starts_one_state_late(area, width):
    chip, log = board()
    cycles = 2 if area == 2 and width == 32 else 1  # two halves on 16 bits: one extra state
    assert states(chip, lambda: chip._read(THROUGH | AREA[area], width)) == 1 + 2 * cycles
    assert log[0][3] == 1


def test_a_read_with_the_cache_off_and_a_fetch_do_too():
    chip, _ = board()
    assert states(chip, lambda: chip._read(AREA[3], 32)) == 1 + 2
    assert states(chip, lambda: chip._read_fetch(AREA[3])) == 1 + 2
    assert states(chip, lambda: chip._read_fetch(THROUGH | AREA[3])) == 1 + 2


def test_tas_reads_through_the_cache():
    # Figure 8.7: the read's address is on the internal bus one cycle after the cache bus.
    chip, log = board(cache=True)
    chip._read(AREA[3], 32)
    log.clear()
    start = chip.clock
    chip._tas8(AREA[3])
    assert started(log) == [start + 1, start + 1 + 2 + 1]  # the write: rule 3's one state


def test_the_extra_state_comes_after_a_buffered_write():
    # FITTED (U26): one CPS-3's loops of a store and a load; the manual is silent.
    chip, log = board()
    chip._write(THROUGH | AREA[3], 32, 0)  # cycles 0-2, the CPU goes on at 1
    assert chip.clock == 1
    chip._read(THROUGH | AREA[3], 32)
    assert started(log) == [0, 3]
    chip, log = board(cache=True)
    chip._write(THROUGH | AREA[3], 32, 0)
    chip._read(AREA[1], 32)
    assert started(log)[:2] == [0, 3]


def test_an_on_chip_register_and_the_data_array_have_none():
    # The manual names on-chip reads; not built (docs/read-cycles.md says why).
    chip, _ = board()
    assert states(chip, lambda: chip._read(0xFFFFFE10, 8)) == 0
    assert states(chip, lambda: chip._read(0xC0000000, 32)) == 0


def test_a_dma_read_and_a_vector_fetch_have_none():
    chip, _ = board()
    assert states(chip, lambda: chip._dma_read(AREA[3], 32, DMA)) == 2
    assert states(chip, lambda: chip._bus_read(3, 8, VECTOR)) == 2


@pytest.mark.parametrize("timing", ["pipeline", "instruction"])
def test_both_timing_levels_pay_it(timing):
    # MOV.L @R1,R2 from the data array, so that no fetch leaves the chip.
    def cost(address, **options):
        chip, _ = board(timing=timing, **options)
        for at in range(0, 32, 2):
            chip._write(0xC0000000 + at, 16, 0x6212 if at == 4 else NOP)
        chip.R[1] = address
        chip.pc = 0xC0000000
        return sum(chip.step() for _ in range(8))

    through = THROUGH | AREA[3]
    assert cost(through) == cost(through, read_cycles=False) + 1


# -- rule 2 -----------------------------------------------------------------------------------


def test_a_miss_takes_a_state_to_search_and_a_hit_none_beyond_its_own():
    chip, log = board(cache=True)
    assert states(chip, lambda: chip._read(AREA[3], 32)) == 1 + 4 * 2
    assert started(log) == [1, 3, 5, 7]
    assert states(chip, lambda: chip._read(AREA[3] + 4, 32)) == 0
    assert states(chip, lambda: chip._read_fetch(AREA[1])) == 1 + 4 * 2


@pytest.mark.parametrize(("ccr", "read"), [(0x05, "_read32"), (0x03, "_read_fetch")])
def test_a_miss_that_may_not_replace_searched_too(ccr, read):
    chip, _ = board()  # OD: data; ID: instructions (HM 8.4.5)
    chip._write(CCR, 8, ccr)
    assert states(chip, lambda: getattr(chip, read)(AREA[3])) == 1 + 2


def test_a_purge_behind_a_buffered_write_lands_before_the_fill():
    # A CCR write waits behind a buffered write (U9), and so does the miss.
    chip, _ = board(cache=True)
    chip._write(THROUGH | AREA[3], 32, 0)  # ends at 2
    chip._write(CCR, 8, 0x11)
    assert (chip.clock, chip._ccr_at) == (1, 2)
    chip._read(AREA[1], 32)
    assert chip._ccr_at == 0
    assert states(chip, lambda: chip._read(AREA[1], 32)) == 0  # still there


def test_a_cache_switched_off_behind_a_buffered_write_leaves_a_through_read():
    chip, log = board(cache=True)
    chip._write(THROUGH | AREA[3], 32, 0)
    chip._write(CCR, 8, 0x00)
    chip._read(AREA[1], 32)
    assert started(log) == [0, 3]


# -- rule 3 -----------------------------------------------------------------------------------


def after_a_read(first, then, *, gap=0, **options):
    """How many states after a DMA read of area ``first`` ended ``then`` starts its cycle (the
    DMAC's cycles have no extra state, so nothing but rule 3 separates them)."""
    chip, log = board(**options)
    chip._dma_read(AREA[first], 32, DMA)
    end = chip.clock
    chip.clock += gap
    then(chip)
    return log[-1][3] - end


def reads(area):
    return lambda chip: chip._dma_read(AREA[area], 32, DMA)


def writes(area):
    return lambda chip: chip._write(THROUGH | AREA[area], 32, 0)


@pytest.mark.parametrize("first", [0, 1, 2, 3])
@pytest.mark.parametrize(("field", "read", "write"), [(0, 0, 1), (1, 1, 1), (2, 2, 2), (3, 2, 2)])
def test_the_number_is_the_area_reads(first, field, read, write):
    # HM 7.9: before a read of another CS space, or any write, the IW field of the space that
    # was read; a write one at least. 11 is reserved (as 2: U26).
    idle = [0] * 4
    idle[first] = field
    other = (first + 1) % 4 if first != 1 else 3  # area 2 is 16 bits: its log ends on a half
    assert after_a_read(first, reads(other), idle=idle) == read
    assert after_a_read(first, writes(other), idle=idle) == write
    if first != 2:
        assert after_a_read(first, writes(first), idle=idle) == write
        assert after_a_read(first, reads(first), idle=idle) == 0


def test_a_gap_is_subtracted():
    idle = (0, 2, 0, 0)
    assert [after_a_read(1, reads(3), idle=idle, gap=g) for g in range(4)] == [2, 2, 2, 3]
    assert [after_a_read(1, writes(3), gap=g) for g in range(3)] == [1, 1, 2]


def test_a_cpu_reads_extra_state_is_a_gap():
    def then(chip):
        chip._read(THROUGH | AREA[3], 32)

    assert after_a_read(1, then, idle=(0, 1, 0, 0)) == 1
    assert after_a_read(1, then, idle=(0, 2, 0, 0)) == 2


def test_a_fill_waits_and_is_waited_for():
    chip, log = board(idle=(0, 2, 0, 2), cache=True)
    chip._read(AREA[1], 32)  # 1-9
    chip._read(AREA[3], 32)  # two states after 9, not three
    assert started(log)[4] == 9 + 2
    end = chip.clock
    chip._write(THROUGH | AREA[3], 32, 0)
    assert started(log)[-1] == end + 2


def test_none_after_a_write_and_none_inside_an_access():
    chip, log = board(idle=(2, 2, 2, 2))
    chip._dma_write(AREA[1], 32, 0, DMA)
    chip._dma_read(AREA[3], 32, DMA)
    chip._dma_read(AREA[3], 32, DMA)
    assert started(log) == [0, 2, 4]
    chip, log = board(idle=(2, 2, 2, 2))
    chip._dma_read(AREA[2], 32, DMA)  # two 16-bit halves
    chip._dma_write(AREA[2], 32, 0, DMA)
    assert started(log) == [0, 2, 4 + 2, 4 + 2 + 2]


def test_a_buffered_write_holds_the_idle_states_not_the_cpu():
    chip, _ = board(idle=(0, 0, 0, 2))
    chip._dma_read(AREA[3], 32, DMA)
    assert states(chip, lambda: chip._write(THROUGH | AREA[3], 32, 0)) == 1
    assert chip._wb_end == 2 + 2 + 2


def test_arbitration_takes_their_place():
    # "an empty cycle is inserted for arbitration, so no wait is inserted" (HM 7.9): a slave
    # asks for the bus at every access (7.10); a master's board says when it gave it away.
    idle = (2, 2, 2, 2)
    assert after_a_read(1, writes(3), idle=idle, mode="slave") == 0

    def released(chip):
        chip.bsc.bus_released()
        chip._dma_read(AREA[3], 32, DMA)

    assert after_a_read(1, released, idle=idle) == 0


@pytest.mark.parametrize("options", [{"read_cycles": False}, {"mode": "slave"}])
def test_a_chip_without_idle_cycles_makes_none_from_a_state_that_owes_them(options):
    chip, _ = board(idle=(2, 2, 2, 2))
    chip._read(THROUGH | AREA[1], 32)
    other, log = board(idle=(2, 2, 2, 2), **options)
    other.restore_state(chip.capture_state())
    start = other.clock
    other._dma_write(AREA[3], 32, 0, DMA)
    assert started(log) == [start]


def test_a_vector_fetch_neither_waits_nor_is_waited_for():
    chip, log = board(idle=(2, 2, 2, 2))
    chip._dma_read(AREA[3], 32, DMA)
    chip._bus_read(3, 8, VECTOR)
    assert started(log) == [0, 2]
    chip, log = board(idle=(2, 2, 2, 2))
    chip._bus_read(3, 8, VECTOR)
    chip._dma_read(AREA[3], 32, DMA)
    assert started(log) == [0, 2]


def test_a_16_byte_unit_from_synchronous_dram_waits_and_is_waited_for():
    chip, log = board(idle=(0, 2, 0, 2))
    chip._write(0xFFFFFFE0, 32, 0xA55A0001)  # BCR1: area 3 synchronous DRAM
    chip._dma_read(AREA[1], 32, DMA)
    chip._dma_read_unit(AREA[3], DMA)
    assert started(log)[1] == 2 + 2
    end = chip.clock
    chip._dma_write(AREA[1], 32, 0, DMA)
    assert started(log)[-1] == end + 2


def test_the_last_read_is_in_the_saved_state():
    idle = (0, 2, 0, 0)
    chip, _ = board(idle=idle)
    chip._dma_read(AREA[1], 32, DMA)
    saved = chip.capture_state()
    fresh, log = board(idle=idle)
    fresh.restore_state(saved)
    log.clear()
    fresh._dma_read(AREA[3], 32, DMA)
    assert started(log) == [2 + 2]


def test_a_state_without_internals_owes_no_idle_states():
    chip, _ = board(idle=(2, 2, 2, 2))
    early = chip.capture_state(internal=False)
    chip.clock = 1000
    chip._dma_read(AREA[1], 32, DMA)
    chip.restore_state(early)
    assert states(chip, lambda: chip._dma_read(AREA[3], 32, DMA)) == 2


# -- the option, and the width a callback can read --------------------------------------------


def test_read_cycles_false_leaves_all_three_out():
    options = {"idle": (2, 2, 2, 2), "read_cycles": False}
    chip, _ = board(cache=True, **options)
    assert states(chip, lambda: chip._read(THROUGH | AREA[3], 32)) == 2
    assert states(chip, lambda: chip._read(AREA[1], 32)) == 4 * 2
    assert after_a_read(1, writes(3), **options) == 0
    assert SH7604(lambda *a: 0, lambda *a: None)._read_extra == 1  # the default has them


def test_a_callback_reads_the_width_of_the_access():
    chip, log = board()
    for width in (32, 16, 8):
        chip._read(THROUGH | AREA[2], width)
        chip.access_width = 0  # the write says its own
        chip._write(THROUGH | AREA[2], width, 0)
    assert [(e[0], e[2], e[4]) for e in log] == [
        ("r", 16, 32), ("r", 16, 32), ("w", 16, 32), ("w", 16, 32),
        ("r", 16, 16), ("w", 16, 16), ("r", 8, 8), ("w", 8, 8),
    ]  # fmt: skip
    log.clear()
    chip.clock = chip._wb_end  # a CCR write waits behind a buffered one
    chip._write(CCR, 8, 0x01)
    chip._read(AREA[2], 8)
    assert [(e[2], e[4]) for e in log] == [(16, 32)] * 8  # a fill is four longwords
    log.clear()
    chip._write(0xFFFFFFE0, 32, 0xA55A0001)
    chip.access_width = 8
    chip._dma_read_unit(AREA[3], DMA)
    assert {e[4] for e in log} == {32}
