# SPDX-License-Identifier: MIT
"""Rung 0: the on-chip modules' rules that the manuals settle (and U12-U14's choices).

Most tests talk to the chip through programs or through its own access path
(``chip._read``/``chip._write``, what a CPU access does), so the on-chip register map,
the size rules and the side effects are exercised together.
"""

import pytest
from conftest import make

from sh2_python import FETCH, FILL, FIRST, HIT, SH7604, THROUGH
from sh2_python.cache import lru_victim
from sh2_python.divu import early_state


def bare(**options):
    """A chip whose bus logs every cycle and reads a pattern (address-derived)."""
    log = []

    def read(address, width, kind):
        log.append(("r", address, width, kind))
        return (address * 0x01010101) & ((1 << width) - 1)

    def write(address, width, value, kind):
        log.append(("w", address, width, value, kind))

    chip = SH7604(read, write, **options)
    return chip, log


# -- DIVU (HM chapter 10; U12-U14) ---------------------------------------------------


def divide32(chip, dividend, divisor, ovfie=False):
    chip._write(0xFFFFFF08, 32, 2 if ovfie else 0)  # DVCR
    chip._write(0xFFFFFF00, 32, divisor & 0xFFFFFFFF)  # DVSR
    chip._write(0xFFFFFF04, 32, dividend & 0xFFFFFFFF)  # DVDNT: starts 32 / 32
    return chip._read(0xFFFFFF14, 32), chip._read(0xFFFFFF10, 32)  # quotient, remainder


def test_divu_32_by_32_quotient_and_remainder():
    chip, _ = bare()
    assert divide32(chip, 100, 7) == (14, 2)
    assert divide32(chip, -100, 7) == ((-14) & 0xFFFFFFFF, (-2) & 0xFFFFFFFF)  # truncation


def test_divu_read_waits_for_the_39_states():
    # HM 10.4.1: an access during the division "is continuously extended until the
    # operation ends".
    chip, _ = bare()
    chip._write(0xFFFFFF00, 32, 3)
    start = chip.clock
    chip._write(0xFFFFFF04, 32, 30)
    chip._read(0xFFFFFF14, 32)
    assert chip.clock - start == 39


def divide64(chip, dividend, divisor, ovfie=False):
    chip._write(0xFFFFFF08, 32, 2 if ovfie else 0)  # DVCR
    chip._write(0xFFFFFF00, 32, divisor & 0xFFFFFFFF)  # DVSR
    chip._write(0xFFFFFF10, 32, (dividend >> 32) & 0xFFFFFFFF)  # DVDNTH
    start = chip.clock
    chip._write(0xFFFFFF14, 32, dividend & 0xFFFFFFFF)  # DVDNTL: starts 64 / 32
    high = chip._read(0xFFFFFF10, 32)
    states = chip.clock - start
    return chip._read(0xFFFFFF14, 32), high, chip._read(0xFFFFFF08, 32) & 1, states


def test_divu_32_by_32_is_64_by_32_of_the_sign_extension():
    # HM 10.2.2: DVDNT is copied to DVDNTL and its sign fills DVDNTH.
    chip, _ = bare()
    chip._write(0xFFFFFF00, 32, 1)
    chip._write(0xFFFFFF04, 32, 0xFFFFFFF0)
    assert chip._read(0xFFFFFF10, 32) == 0  # remainder 0 of -16 / 1
    assert chip._read(0xFFFFFF14, 32) == chip._read(0xFFFFFF04, 32) == 0xFFFFFFF0


def test_divu_quotient_range_is_signed_32_bits():
    # HM 10.3.3: only a quotient outside the signed 32-bit range overflows; H'80000000
    # itself fits, whichever operand is negative.
    chip, _ = bare()
    assert divide64(chip, -(1 << 31), 1) == (0x80000000, 0, 0, 39)
    assert divide64(chip, 1 << 31, -1) == (0x80000000, 0, 0, 39)
    assert divide64(chip, 1 << 31, 1)[2:] == (1, 6)
    assert divide64(chip, -(1 << 31) - 1, 1)[2:] == (1, 6)


def test_divu_most_negative_by_minus_one_overflows():
    # HM 10.3.3: H'80000000 / -1 = +2^31 is outside the range: OVF, 6 states, and with
    # OVFIE = 0 the positive maximum in DVDNTL and DVDNT.
    chip, _ = bare()
    assert divide32(chip, 0x80000000, -1)[0] == 0x7FFFFFFF
    assert chip._read(0xFFFFFF04, 32) == 0x7FFFFFFF
    assert chip._read(0xFFFFFF08, 32) & 1


def test_divu_negative_by_negative_maximum_with_remainder_overflows():
    # HM 10.3.3's parenthesis, read literally: both negative, quotient H'7FFFFFFF and a
    # (negative) remainder.
    chip, _ = bare()
    quotient, _, ovf, states = divide64(chip, -0xFFFFFFFF, -2)
    assert (quotient, ovf, states) == (0x7FFFFFFF, 1, 6)
    quotient, remainder, ovf, _ = divide64(chip, -0xFFFFFFFE, -2)  # exact: no overflow
    assert (quotient, remainder, ovf) == (0x7FFFFFFF, 0, 0)


@pytest.mark.parametrize(
    "dividend, saturated",
    [(5, 0x7FFFFFFF), (0, 0x7FFFFFFF), (-5, 0x80000000), (0x80000000, 0x80000000)],
)
def test_divu_divide_by_zero_overflows_and_saturates_by_the_dividend_sign(dividend, saturated):
    # HM 10.3.3: a divisor of 0 overflows. Which saturated value is a HYPOTHESIS (the
    # dividend's sign; U13).
    chip, _ = bare()
    quotient, _ = divide32(chip, dividend, 0)
    assert quotient == saturated
    assert chip._read(0xFFFFFF08, 32) & 1


def test_divu_overflow_keeps_the_early_state_in_dvdnth():
    # Table 10.2: DVDNTH always holds the result at the overflow; DVDNTL too with
    # OVFIE = 1, else the saturated value. The early state is a HYPOTHESIS (U12).
    chip, _ = bare()
    high, low = early_state(0x10000000, 0, 2)
    assert divide64(chip, 1 << 60, 2) == (0x7FFFFFFF, high, 1, 6)
    assert divide64(chip, 1 << 60, 2, ovfie=True)[:2] == (low, high)


@pytest.mark.parametrize(
    "ovfie, level, taken", [(True, 9, True), (False, 9, False), (True, 0, False)]
)
def test_divu_overflow_requests_its_interrupt(ovfie, level, taken):
    # HM 10.3.3: OVF with OVFIE requests OVFI, at IPRA's DIVU level (0 masks it) with
    # VCRDIV's vector. The overflow itself is the last thing to touch a register.
    chip = make([0x0009] * 4).chip
    chip.sr = 0
    chip._write(0xFFFFFF0C, 32, 0x60)  # VCRDIV
    chip._write(0xFFFFFEE2, 16, level << 12)  # IPRA
    chip._write(0xFFFFFF08, 32, 2 if ovfie else 0)  # DVCR
    chip._write(0xFFFFFF00, 32, 0)  # DVSR
    chip._write(0xFFFFFF04, 32, 5)  # DVDNT: 5 / 0
    chip.step()
    assert ((chip.sr >> 4) & 15 == 9) == taken


#: (DVDNTH, DVDNTL, DVSR) -> (DVDNTH, DVDNTL with OVFIE = 1) after the overflow: the
#: values Ymir 0.4.1 and Mednafen 1.32.1 both gave a program that ran these divisions
#: (2026-12-19; OBSERVED, U12). The 2^31 / -1 case is not here: the
#: detectors do not overflow it, HM 10.3.3 does (a recorded split).
OVERFLOW_EARLY_STATES = [
    ((0x00000001, 0x00000000, 0x00000001), (0xFFFFFFFE, 0x00000004)),
    ((0x00000000, 0x80000000, 0x00000001), (0xFFFFFFFE, 0x00000002)),
    ((0x00000000, 0x00000005, 0x00000000), (0x00000000, 0x0000002F)),
    ((0xFFFFFFFF, 0xFFFFFFFB, 0x00000000), (0xFFFFFFFF, 0xFFFFFFD8)),
    ((0x12345678, 0x9ABCDEF0, 0x00000010), (0x91A2B2E4, 0xD5E6F787)),
    ((0x7FFFFFFF, 0xFFFFFFFF, 0x00000002), (0xFFFFFFEB, 0xFFFFFFFC)),
    ((0x80000000, 0x00000000, 0x00000003), (0x0000001E, 0x00000003)),
    ((0x00000010, 0x00000000, 0xFFFFFFF0), (0xFFFFFFE0, 0x00000003)),
    ((0xFFFFFFF0, 0x00000000, 0x00000010), (0xFFFFFFE0, 0x00000004)),
    ((0x0000000F, 0xFFFFFFFF, 0x0000000F), (0xFFFFFFE9, 0xFFFFFFFC)),
    ((0x00000000, 0x00000000, 0x00000000), (0x00000000, 0x00000007)),
]


@pytest.mark.parametrize("case, expected", OVERFLOW_EARLY_STATES)
def test_early_state_is_what_the_detectors_agree_on(case, expected):
    # U12 (OBSERVED, provisional; Saturn decision 7-37): three non-restoring steps. The
    # rule before (the PM 6.19 example-4 routine) gives DVDNTH 1 for the first case,
    # where YabauseUT's "DIV operations" reads FFFFFFFE.
    assert early_state(*case) == expected
    high, low, divisor = case
    chip, _ = bare()
    for address, value in ((0xFFFFFF08, 2), (0xFFFFFF00, divisor), (0xFFFFFF10, high),
                           (0xFFFFFF14, low)):  # fmt: skip
        chip._write(address, 32, value)
    assert (chip._read(0xFFFFFF10, 32), chip._read(0xFFFFFF14, 32)) == expected


def test_u14_mirrors_and_word_access():
    # U14 (OBSERVED, 2026-12-19): H'FFFFFF20-3F repeat H'FFFFFF00-1F; H'18 and H'1C are
    # words of their own that each division's end writes (remainder, quotient) and a
    # write stores without starting a division. A word access returns the matching half
    # of the longword (a recorded choice; the detectors differ, U14).
    chip, _ = bare()
    divide32(chip, 0x12345678, 1)
    assert chip._read(0xFFFFFF1C, 32) == 0x12345678
    assert chip._read(0xFFFFFF34, 32) == 0x12345678
    assert chip._read(0xFFFFFF16, 16) == 0x5678
    assert chip._read(0xFFFFFF14, 16) == 0x1234
    chip._write(0xFFFFFF1C, 32, 0x01020304)
    assert chip._read(0xFFFFFF1C, 32) == 0x01020304
    assert chip._read(0xFFFFFF14, 32) == 0x12345678
    assert not chip._read(0xFFFFFF08, 32) & 1  # no division started
    chip._write(0xFFFFFF20, 32, 0x10)  # DVSR through the repeat
    assert chip._read(0xFFFFFF00, 32) == 0x10


# -- the cache (HM chapter 8) ------------------------------------------------------------


def test_lru_selection_table_8_4():
    assert lru_victim(0) == 3  # after a purge: way 3, then 2, 1, 0 (HM 8.4.5)
    assert lru_victim(0b111000) == 0
    assert lru_victim(0b000110) == 1
    assert lru_victim(0b000001) == 2


def test_lru_order_after_a_purge_is_3_2_1_0():
    chip, _ = bare()
    cache = chip.cache
    for expected in (3, 2, 1, 0):
        way = cache.victim(0)
        assert way == expected
        cache.allocate(0x1000 * (expected + 1), way)


def test_miss_fills_four_longwords_requested_last():
    # HM 8.4.1, figure 8.4: from address + 4, wrapping, the requested longword last (C2).
    chip, log = bare()
    chip.cache.write_ccr(0x11)  # CP + CE
    chip._read(0x00001008, 32)
    fills = [entry for entry in log if entry[3] & FILL]
    assert [entry[1] for entry in fills] == [0x100C, 0x1000, 0x1004, 0x1008]
    assert fills[0][3] & FIRST and not any(e[3] & FIRST for e in fills[1:])


def test_hits_make_no_bus_cycle_but_reach_observe():
    seen = []
    chip, log = bare(observe=lambda a, w, k: seen.append((a, w, k)))
    chip.cache.write_ccr(0x11)
    chip._read(0x00002000, 16)
    count = len(log)
    assert chip._read(0x00002004, 32) == (0x2004 * 0x01010101) & 0xFFFFFFFF
    assert len(log) == count
    assert seen[-1] == (0x00002004, 32, HIT)


def test_write_through_updates_a_hit_line_and_never_allocates():
    chip, log = bare()
    chip.cache.write_ccr(0x11)
    chip._write(0x00003000, 32, 0xAABBCCDD)  # miss: no allocation (HM 8.4.2)
    assert chip.cache.lookup(0x00003000) < 0
    chip._read(0x00003000, 32)  # allocate
    chip._write(0x00003000, 16, 0x1122)
    assert chip._read(0x00003000, 16) == 0x1122  # from the line
    assert log[-1][0] == "w"  # the write went out


def test_cache_through_alias_never_caches():
    chip, log = bare()
    chip.cache.write_ccr(0x11)
    chip._read(0x20004000, 32)
    assert chip.cache.lookup(0x00004000) < 0
    assert log[-1][3] & THROUGH


def test_associative_purge_and_cp():
    chip, _ = bare()
    chip.cache.write_ccr(0x11)
    chip._read(0x00005000, 32)
    chip._write(0x40005000, 32, 0)  # HM 8.4.7
    assert chip.cache.lookup(0x00005000) < 0
    chip._read(0x00005000, 32)
    chip._write(0xFFFFFE92, 8, 0x11)  # CP: everything invalid, LRU 0 (HM 8.4.6)
    assert chip.cache.lookup(0x00005000) < 0
    assert chip._read(0xFFFFFE92, 8) == 0x01  # CP reads 0


def test_a_word_at_ccr_reads_it_twice_and_writes_its_lower_byte():
    # U16 (OBSERVED: Ymir 0.4.3 and Mednafen 1.32.1 gave these values for these accesses).
    chip, _ = bare()
    chip._write(0xFFFFFE92, 8, 0x41)
    assert chip._read(0xFFFFFE92, 16) == 0x4141
    assert chip._read(0xFFFFFE93, 8) == 0x41
    chip._write(0xFFFFFE93, 8, 0x00)  # a byte at FE93 writes nothing
    assert chip._read(0xFFFFFE92, 8) == 0x41
    chip._write(0xFFFFFE92, 16, 0x0100)
    assert chip._read(0xFFFFFE92, 8) == 0x00
    chip._write(0xFFFFFE92, 16, 0x0001)
    assert chip._read(0xFFFFFE92, 8) == 0x01
    # CP in the upper byte purges nothing; the game's MOV.W / OR #10h / MOV.W purges.
    chip._read(0x00005000, 32)
    chip._write(0xFFFFFE92, 16, 0x1001)
    assert chip.cache.lookup(0x00005000) >= 0
    chip._write(0xFFFFFE92, 16, chip._read(0xFFFFFE92, 16) | 0x10)
    assert chip.cache.lookup(0x00005000) < 0
    assert chip._read(0xFFFFFE92, 8) == 0x01


def test_address_array_shows_tag_lru_and_valid():
    # HM 8.4.9, figure 8.11; CCR.W selects the way.
    chip, _ = bare()
    chip.cache.write_ccr(0x11)
    chip._read(0x0000_7430, 32)  # entry 3, way 3 after the purge
    chip.cache.write_ccr(0xC1)  # W = 3
    value = chip._read(0x60000030, 32)
    assert value >> 10 == (0x7430 >> 10) and value & 4


def test_data_array_is_ram_with_the_cache_off():
    # HM 8.4.8: H'C0000000-H'C0000FFF, any size, cache bus only.
    chip, log = bare()
    chip._write(0xC0000123, 8, 0x5A)
    assert chip._read(0xC0000120, 32) & 0xFF == 0x5A  # big-endian: byte 3 is the low byte
    assert not log


def test_od_reads_without_replacing():
    chip, log = bare()
    chip.cache.write_ccr(0x15)  # CP, OD, CE
    chip._read(0x00006000, 32)
    assert chip.cache.lookup(0x00006000) < 0
    assert not log[-1][3] & FILL


def test_fetch_misses_fill_with_fetch_kind():
    h = make([0x0009, 0x0009])
    h.chip.cache.write_ccr(0x11)
    kinds = []
    original = h.chip.read
    h.chip.read = lambda a, w, k: kinds.append(k) or original(a, w, k)
    h.chip.step()
    assert kinds and all(k & FETCH and k & FILL for k in kinds)


# -- the bus state controller (HM chapter 7) ----------------------------------------------


def test_bsc_writes_need_the_a55a_key():
    # HM 7.1.4: only a longword write with H'A55A in the upper half is performed.
    chip, _ = bare()
    chip._write(0xFFFFFFE4, 32, 0x000000A8)
    assert chip._read(0xFFFFFFE4, 32) == 0xFC
    chip._write(0xFFFFFFE4, 32, 0xA55A00A8)
    assert chip._read(0xFFFFFFE4, 32) == 0xA8
    assert chip._read(0xFFFFFFE6, 16) == 0xA8


def test_longword_on_a_16_bit_area_is_two_cycles_high_word_first():
    # HM 7.4.1; the bus contract: the BSC splits into port-width cycles.
    chip, log = bare()
    chip._write(0xFFFFFFE4, 32, 0xA55A00A8)  # areas 1-3 16-bit (the 32X's setting)
    chip._write(0x26000010, 32, 0x11223344)
    cycles = [entry[1:4] for entry in log[-2:]]
    assert cycles == [(0x06000010, 16, 0x1122), (0x06000012, 16, 0x3344)]


def test_board_wait_states_lengthen_the_cycle():
    chip, _ = bare()

    def slow(address, width, kind):
        chip.wait += 5
        return 0

    chip.read = slow
    start = chip.clock
    chip._read(0x20000000, 32)
    # Reset WCR: area 0 long wait = 3 (BCR1.A0LW = 00, C22); 2 + 3 + 5 states, all of
    # them the access's (the MA or IF that makes it lasts its cycles, PM 7.2.3).
    assert chip.clock - start == 1 + 2 + 3 + 5  # after the read's extra state (HM 7.11.2)


def test_area0_long_wait_resets_to_three_waits():
    """C22 (provisional): BCR1.A0LW resets to 00, 3 waits (HM 7.2.1's A0LW table and the
    appendix mark 00 as the initial value; the bit diagram's H'03F0 says 11, 6 waits).
    Saturn decision 7-36: the slave's start from the boot ROM at reset waits. Fails on
    the rule before (H'03F0)."""
    for mode in ("master", "slave"):
        chip, _ = bare(mode=mode)
        assert chip._read(0xFFFFFFE0, 32) & 0x7FFF == 0x03C0
        assert chip.bsc.cycle_states[0] == 2 + 3
        assert chip.bsc.cycle_states[1] == 2 + 6  # A1LW keeps 11 (HM 7.2.1 agrees)


def test_master_bit_reads_the_mode_pin():
    assert bare(mode="slave")[0]._read(0xFFFFFFE0, 32) & 0x8000
    assert not bare()[0]._read(0xFFFFFFE0, 32) & 0x8000


# -- FRT (HM chapter 11) ------------------------------------------------------------------


def test_frt_compare_match_a_drives_ftoa_and_clears():
    levels = []
    chip, _ = bare(on_ftoa=lambda level, clock: levels.append((level, clock)))
    chip._write(0xFFFFFE17, 8, 0xE2)  # TOCR: OLVLA = 1, OCRA selected
    chip._write(0xFFFFFE14, 8, 0x00)
    chip._write(0xFFFFFE15, 8, 0x03)  # OCRA = 3 (through TEMP, upper byte first)
    chip._write(0xFFFFFE11, 8, 0x01)  # CCLRA
    chip.clock = 8 * 4  # four counts of φ/8
    chip._service_events()
    assert levels == [(1, 32)]  # the count after FRC = 3
    assert chip._read(0xFFFFFE11, 8) & 0x08  # OCFA
    assert chip._read(0xFFFFFE12, 8) == 0 and chip._read(0xFFFFFE13, 8) == 0


def test_frt_16_bit_read_goes_through_temp():
    chip, _ = bare()
    chip._write(0xFFFFFE12, 8, 0x12)
    chip._write(0xFFFFFE13, 8, 0x34)
    assert chip._read(0xFFFFFE12, 16) == 0x1234


@pytest.mark.parametrize("ocrs", [0x00, 0x10])
def test_ocr_reads_do_not_go_through_temp(ocrs):
    """HM 11.3: OCRA and OCRB are read directly, both bytes, and leave TEMP to the FRC
    access they fall inside. Fails on reads through TEMP (before 2026-12-23)."""
    chip, _ = bare()
    chip._write(0xFFFFFE16, 8, 2)  # φ/128: FRC stands still through the test
    chip._write(0xFFFFFE17, 8, 0xE0 | ocrs)
    chip._write(0xFFFFFE14, 16, 0x1234)
    chip._write(0xFFFFFE12, 16, 0xAB01)
    chip._read(0xFFFFFE12, 8)  # FRC's lower byte, 01h, goes to TEMP
    assert chip._read(0xFFFFFE15, 8) == 0x34
    assert chip._read(0xFFFFFE14, 8) == 0x12
    assert chip._read(0xFFFFFE13, 8) == 0x01  # still FRC's
    chip._write(0xFFFFFE12, 8, 0xAB)
    chip._read(0xFFFFFE14, 8)
    chip._write(0xFFFFFE13, 8, 0xCD)
    assert chip._read(0xFFFFFE12, 16) == 0xABCD


def test_frt_interrupt_through_ipr_and_vcr():
    chip, _ = bare()
    chip._write(0xFFFFFE60, 8, 0x05)  # IPRB: FRT level 5
    chip._write(0xFFFFFE67, 8, 0x50)  # VCRC.FOCV = H'50
    chip._write(0xFFFFFE10, 8, 0x08)  # OCIAE
    chip._write(0xFFFFFE14, 8, 0)
    chip._write(0xFFFFFE15, 8, 1)
    chip.clock = 16
    chip._service_events()
    assert (chip._onchip_level, chip._onchip_vector) == (5, 0x50)


# -- WDT (HM chapter 12) -------------------------------------------------------------------


def test_wdt_keyed_word_writes():
    chip, _ = bare()
    chip._write(0xFFFFFE80, 8, 0x55)  # a byte write is ignored
    chip._write(0xFFFFFE80, 16, 0xA525)  # WTCSR: TME, φ/1024 (CKS = 5)
    chip._write(0xFFFFFE80, 16, 0x5A42)  # WTCNT
    assert chip._read(0xFFFFFE81, 8) == 0x42
    assert chip._read(0xFFFFFE80, 8) & 0x27 == 0x25


def test_wtcnt_is_cleared_and_held_at_0_while_tme_is_0():
    """HM 12.2.1, 12.2.2: WTCNT is initialized when TME is cleared, and with TME = 0 it is
    at H'00 (so a write then does not stay: OBSERVED alike on Ymir and Mednafen, U16). Until
    2026-12-23 the count was kept and an interval timer started again had a short first
    interval."""
    chip, _ = bare()
    wtcnt = lambda: chip._read(0xFFFFFE81, 8)  # noqa: E731
    chip._write(0xFFFFFE80, 16, 0xA51F)  # TME 0
    chip._write(0xFFFFFE80, 16, 0x5A85)
    assert wtcnt() == 0
    chip._write(0xFFFFFE80, 16, 0xA53F)  # TME 1, φ/8192
    assert wtcnt() == 0
    chip._write(0xFFFFFE80, 16, 0x5A42)
    chip._write(0xFFFFFE80, 16, 0xA53F)  # TME stays 1: kept
    assert wtcnt() == 0x42
    chip._write(0xFFFFFE80, 16, 0xA51F)
    assert wtcnt() == 0
    chip._write(0xFFFFFE80, 16, 0xA53F)
    assert wtcnt() == 0
    assert chip.wdt.next_event() == 0x100 * 8192  # a whole interval


def test_wdt_interval_overflow_requests_iti():
    chip, _ = bare()
    chip._write(0xFFFFFEE3, 8, 0x30)  # IPRA.WDTIP = 3
    chip._write(0xFFFFFEE4, 8, 0x44)  # VCRWDT.WITV
    chip._write(0xFFFFFE80, 16, 0xA520)  # interval mode, TME, φ/2
    chip._write(0xFFFFFE80, 16, 0x5AFE)
    chip.clock += 4
    chip._service_events()
    assert chip._read(0xFFFFFE80, 8) & 0x80
    assert (chip._onchip_level, chip._onchip_vector) == (3, 0x44)


@pytest.mark.parametrize(("stop", "ovf"), [(0xA582, 0), (0xA5A2, 0x80), (0xA502, 0)])
def test_wdt_write_with_tme_off_clears_ovf(stop, ovf):
    """U16: A582h (TME off, OVF written as 1, WTCSR not read) clears OVF and ITI; A5A2h
    keeps them (OBSERVED on Ymir and Mednafen, by counting the ITI handler's entries)."""
    chip, _ = bare()
    chip._write(0xFFFFFEE3, 8, 0x30)  # IPRA.WDTIP = 3
    chip._write(0xFFFFFEE4, 8, 0x44)  # VCRWDT.WITV
    chip._write(0xFFFFFE80, 16, 0xA522)  # interval mode, TME, φ/128
    chip._write(0xFFFFFE80, 16, 0x5AFF)
    chip.clock += 128
    chip._service_events()
    assert chip._read(0xFFFFFE80, 8) & 0x80
    chip._write(0xFFFFFE80, 16, stop)
    chip._service_events()
    assert chip._read(0xFFFFFE80, 8) & 0x80 == ovf
    assert (chip._onchip_level != 0) == bool(ovf)


def test_rstcsr_write_keys():
    """HM 12.2.4, figure 12.3: H'5A writes RSTE and RSTS and leaves WOVF; H'A5 with H'00
    clears WOVF and leaves them (OBSERVED alike on Ymir and Mednafen, U16). Fails
    on the keys swapped (before 2026-12-23)."""
    chip, _ = bare()
    rstcsr = lambda: chip._read(0xFFFFFE83, 8)  # noqa: E731
    assert rstcsr() == 0x1F
    chip._write(0xFFFFFE82, 16, 0x5A60)
    assert rstcsr() == 0x7F
    chip._write(0xFFFFFE82, 16, 0xA500)
    assert rstcsr() == 0x7F
    chip._write(0xFFFFFE82, 16, 0x5A00)
    chip._write(0xFFFFFE82, 16, 0xA560)
    assert rstcsr() == 0x1F
    chip._write(0xFFFFFE80, 16, 0xA578)  # watchdog mode, TME, φ/2
    chip._write(0xFFFFFE80, 16, 0x5AFF)
    chip.clock += 4
    chip._service_events()
    assert rstcsr() == 0x9F  # WOVF
    chip._write(0xFFFFFE82, 16, 0x5A40)
    assert rstcsr() == 0xDF
    chip._write(0xFFFFFE82, 16, 0xA500)
    assert rstcsr() == 0x5F


@pytest.mark.parametrize("late", [4, 10_000])
def test_a_watchdog_overflow_with_rste_0_resets_the_timer(late):
    """HM 12.2.3, 12.4.5: WTCNT and WTCSR are reset, the chip is not (OBSERVED on Mednafen;
    Ymir counts on). One WDTOVF, however late the chip looks. Fails before 2026-12-23."""
    overflows = []
    chip, _ = bare(on_wdtovf=overflows.append)
    chip._write(0xFFFFFE80, 16, 0xA578)  # watchdog mode, TME, φ/2
    chip._write(0xFFFFFE80, 16, 0x5AFF)
    chip.clock += late
    for _ in range(20):
        chip._service_events()
        chip.clock += 1000
    assert len(overflows) == 1 and overflows[0] <= 4
    assert chip._read(0xFFFFFE80, 8) == 0x18
    assert chip._read(0xFFFFFE81, 8) == 0
    assert chip._read(0xFFFFFE83, 8) == 0x9F  # WOVF


# -- "read 1, then write 0" flags (U16) ---------------------------------------------------


def _set_ocfa(chip):
    chip._write(0xFFFFFE12, 16, 0)  # FRC
    chip.clock += 8 * 0x20
    chip._service_events()


def _set_te(chip):
    chip._write(0xFFFFFF88, 32, 1)  # TCR0
    chip._write(0xFFFFFF8C, 32, 0x5A01)
    chip.dmac.run()


def _set_ae(chip):
    chip._write(0xFFFFFF80, 32, 0x06001002)  # SAR0, misaligned for longwords
    chip._write(0xFFFFFF88, 32, 2)  # TCR0: AE stops it before the last, so TE stays 0
    chip._write(0xFFFFFF8C, 32, 0x5A01)
    chip.dmac.run()
    chip._address_error = chip._dma_address_error = False
    chip._write(0xFFFFFF80, 32, 0x06001000)


def _set_ovf(chip):
    chip._write(0xFFFFFE80, 16, 0x5AFF)
    chip.clock += 4
    chip._service_events()


def _set_wovf(chip):
    chip._write(0xFFFFFE80, 16, 0xA560)  # again each time: the overflow resets WTCSR
    _set_ovf(chip)


def _wtcsr0(chip):
    chip._write(0xFFFFFE80, 16, 0xA520)


def _wtcsr0_watchdog(chip):
    chip._write(0xFFFFFE82, 16, 0xA500)


@pytest.mark.parametrize(
    ("ready", "raise_flag", "register", "width", "bit", "clear"),
    [
        (lambda c: c._write(0xFFFFFE14, 16, 0x0010), _set_ocfa, 0xFFFFFE11, 8, 0x08,
         lambda c: c._write(0xFFFFFE11, 8, 0)),
        (lambda c: c._write(0xFFFFFFB0, 32, 1), _set_te, 0xFFFFFF8C, 32, 2,
         lambda c: c._write(0xFFFFFF8C, 32, 0x5A00)),
        (lambda c: c._write(0xFFFFFFB0, 32, 1), _set_ae, 0xFFFFFFB0, 32, 4,
         lambda c: (c._write(0xFFFFFF8C, 32, 0), c._write(0xFFFFFFB0, 32, 1))),
        (_wtcsr0, _set_ovf, 0xFFFFFE80, 8, 0x80, _wtcsr0),
        (lambda c: None, _set_wovf, 0xFFFFFE83, 8, 0x80, _wtcsr0_watchdog),
    ],
    ids=["OCFA", "TE", "AE", "OVF", "WOVF"],
)  # fmt: skip
def test_a_flag_clears_only_after_a_read_since_it_was_set(
    ready, raise_flag, register, width, bit, clear
):
    """HM 9.2.4, 9.2.7, 11.2.4, 12.2.2, 12.2.3. Before 2026-12-23 the second round's
    blind 0 cleared every one of them, and the first round's the WDT's two."""
    chip, _ = bare()
    chip._write(0xFFFFFF84, 32, 0x06002000)  # DAR0
    chip._write(0xFFFFFF80, 32, 0x06001000)  # SAR0
    ready(chip)
    holds = {0xFFFFFE11: lambda: chip.frt.ftcsr, 0xFFFFFF8C: lambda: chip.dmac.channels[0].chcr,
             0xFFFFFFB0: lambda: chip.dmac.dmaor, 0xFFFFFE80: lambda: chip.wdt.wtcsr,
             0xFFFFFE83: lambda: chip.wdt.rstcsr}[register]  # fmt: skip
    for _ in range(2):
        raise_flag(chip)
        assert holds() & bit
        clear(chip)
        assert holds() & bit  # unread: kept
        assert chip._read(register, width) & bit
        clear(chip)
        assert not holds() & bit
        # No read here: a read of 0 would end the old rule's stale read, and hide it.


def test_an_ssr_flag_clears_only_after_a_read_since_it_was_set():
    """HM 13.2.7: "cleared to 0 when software reads TDRE after it has been set to 1, then
    writes 0", RDRF the same. Before 2026-12-23 the first round's read served every later one."""
    chip, _ = bare()
    sent = []
    chip.on_txd = lambda byte, clock: sent.append(byte)
    ssr = 0xFFFFFE04
    chip._write(0xFFFFFE02, 8, 0x30)  # SCR: TE, RE
    for n in range(1, 4):
        chip._write(0xFFFFFE03, 8, n)  # TDR
        chip.sci.receive(n)
        chip._write(ssr, 8, 0)
        assert (len(sent), chip.sci.ssr & 0x40) == (n - 1, 0x40)  # unread: neither clears
        chip._read(ssr, 8)
        chip._write(ssr, 8, 0)
        assert (sent[-1], chip.sci.ssr & 0x60) == (n, 0)


def test_clearing_one_read_ssr_flag_keeps_the_other_armed():
    """HM 13.2.7: a read arms every flag that is 1 at it; a write of 0 clears the armed
    flags it names and leaves the other armed flags armed for a later write."""
    chip, _ = bare()
    sent = []
    chip.on_txd = lambda byte, clock: sent.append(byte)
    ssr = 0xFFFFFE04
    chip._write(0xFFFFFE02, 8, 0x30)  # SCR: TE, RE
    chip._write(0xFFFFFE03, 8, 0x55)  # TDR
    chip.sci.receive(0xAA)  # RDRF: SSR = C4h (TDRE, RDRF, TEND)
    assert chip._read(ssr, 8) == 0xC4  # arms TDRE, RDRF, TEND
    chip._write(ssr, 8, 0x40)  # write 0 to TDRE alone, 1 to the rest: sends 55h
    assert sent == [0x55] and chip.sci.ssr & 0x60 == 0x40  # RDRF kept; TDRE set again
    chip._write(ssr, 8, 0)  # RDRF was read as 1 and not cleared: it clears now
    assert chip.sci.ssr & 0x60 == 0 and chip.sci.ssr & 0x80  # TDRE set again is unarmed
    assert sent == [0x55]


def test_an_error_flag_needs_its_read_too():
    """HM 13.2.7: ORER (as FER and PER) clears only after being read as 1 and then
    written 0, as RDRF does."""
    chip, _ = bare()
    ssr = 0xFFFFFE04
    chip._write(0xFFFFFE02, 8, 0x10)  # SCR: RE
    chip.sci.receive(1)
    chip.sci.receive(2)  # RDRF was still set: ORER set, RDR kept
    assert chip.sci.ssr & 0x60 == 0x60 and chip.sci.rdr == 1
    chip._write(ssr, 8, 0)  # unread: nothing clears
    assert chip.sci.ssr & 0x60 == 0x60
    chip._read(ssr, 8)
    chip._write(ssr, 8, 0)
    assert chip.sci.ssr & 0x60 == 0


def test_a_read_of_rdr_arms_nothing():
    """HM 13.2.7: only a read of SSR arms its flags; a read of RDR alone (or of SCR and
    TDR beside it) arms nothing."""
    chip, _ = bare()
    sent = []
    chip.on_txd = lambda byte, clock: sent.append(byte)
    ssr, rdr = 0xFFFFFE04, 0xFFFFFE05
    chip._write(0xFFFFFE02, 8, 0x30)  # SCR: TE, RE
    chip._write(0xFFFFFE03, 8, 0x5A)  # TDR
    chip.sci.receive(0xA5)  # RDRF: SSR = C4h
    assert chip._read(rdr, 8) == 0xA5
    assert chip._read(0xFFFFFE02, 16) >> 8 == 0x30  # SCR and TDR: arms nothing either
    chip._write(ssr, 8, 0)
    assert chip.sci.ssr == 0xC4 and sent == []  # TDRE and RDRF unread: kept


def test_the_ssr_read_latch_crosses_the_save_state():
    """HM 13.2.7: the flags' read latch is in the save state: a state saved after the
    read, loaded into a fresh chip, lets a write of 0 clear; one saved unread does not."""
    chip, _ = bare()
    ssr = 0xFFFFFE04
    chip._write(0xFFFFFE02, 8, 0x30)  # SCR: TE, RE
    chip._write(0xFFFFFE03, 8, 0x5A)  # TDR
    chip.sci.receive(0xA5)  # RDRF: SSR = C4h
    unread = chip.capture_state()
    chip._read(ssr, 8)
    read = chip.capture_state()
    for state, clears in ((unread, False), (read, True)):
        other, _ = bare()
        sent = []
        other.on_txd = lambda byte, clock, out=sent: out.append(byte)
        other.restore_state(state)
        other._write(ssr, 8, 0)
        assert other.sci.ssr == (0x84 if clears else 0xC4)  # RDRF gone and TDRE set again
        assert (sent == [0x5A]) is clears


def test_the_read_flags_are_in_the_save_state():
    """OVF read as 1, then saved: the loaded chip's 0 clears it, as the original's."""
    chip, _ = bare()
    _wtcsr0(chip)
    _set_ovf(chip)
    unread = chip.capture_state()
    chip._read(0xFFFFFE80, 8)
    read = chip.capture_state()
    for state, left in ((unread, 0x80), (read, 0)):
        other, _ = bare()
        other.restore_state(state)
        _wtcsr0(other)
        assert other.wdt.wtcsr & 0x80 == left


# -- address errors on on-chip sizes (HM table 4.6) ---------------------------------------


@pytest.mark.parametrize(("address", "width"), [(0xFFFFFF00, 8), (0xFFFFFE10, 32)])
def test_wrong_size_on_chip_access_is_an_address_error(address, width):
    chip, _ = bare()
    chip._read(address, width)
    assert chip._address_error
