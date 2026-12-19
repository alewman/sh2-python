# SPDX-License-Identifier: MIT
"""Standby mode initializes some on-chip modules (DOC: HM 14.4.1, table 14.3; U18).

SLEEP with SBYCR.SBY = 1: the FRT and the SCI "all registers", the DMAC's CHCR0, CHCR1 and
DMAOR, WTCSR bits 7-5 and RSTCSR; the rest kept. SLEEP with SBY = 0 (sleep mode) keeps
every register (HM 14.3.1: "the on-chip peripheral modules continue to run"). Saturn
decision 7-43: *Battle Stations* reaches the boot ROM's clock change routine with the
master's FRT input capture flag set; the routine enters standby, then enables the input
capture interrupt.
"""

from conftest import make

TIER, FTCSR, OCRA_H, TCR, TOCR = 0xFFFFFE10, 0xFFFFFE11, 0xFFFFFE14, 0xFFFFFE16, 0xFFFFFE17
SBYCR, IPRB, VCRC = 0xFFFFFE91, 0xFFFFFE60, 0xFFFFFE66
SAR0, CHCR0, DRCR0, DMAOR = 0xFFFFFF80, 0xFFFFFF8C, 0xFFFFFE71, 0xFFFFFFB0
WTCSR, SMR, BRR = 0xFFFFFE80, 0xFFFFFE00, 0xFFFFFE01
SLEEP, NOP = 0x001B, 0x0009


def _prepared(sby: int):
    h = make([SLEEP, NOP, NOP])
    chip = h.chip
    chip.sr = 0xF0  # every interrupt but NMI masked
    chip.set_fti(1, 0)
    chip.set_fti(0, 8)  # a fall: ICF (HM 11.2.4)
    chip.clock = 40
    chip._service_events()
    assert chip._read(FTCSR, 8) & 0x80
    chip._write(TCR, 8, 0x01)
    chip._write(TOCR, 8, 0xE3)
    chip._write(SAR0, 32, 0x06001000)
    chip._write(CHCR0, 32, 0x5E00)  # DE = 0: no transfer
    chip._write(DRCR0, 8, 2)
    chip._write(DMAOR, 32, 8)  # PR
    chip._write(WTCSR, 16, 0xA563)  # WT/IT 1, TME 1, CKS 3
    chip._write(SMR, 8, 0x30)
    chip._write(BRR, 8, 0x10)
    chip._write(SBYCR, 8, sby)
    chip.step()  # SLEEP
    assert chip.sleeping
    return chip


def test_standby_initializes_the_frt_the_sci_and_dmac_control():
    chip = _prepared(0x80)
    assert chip._read(FTCSR, 8) == 0  # ICF cleared
    assert chip._read(TIER, 8) == 0x01 and chip._read(TCR, 8) == 0
    assert chip._read(TOCR, 8) == 0xE0
    assert chip._read(CHCR0, 32) == 0 and chip._read(DMAOR, 32) == 0
    assert chip._read(SAR0, 32) == 0x06001000 and chip._read(DRCR0, 8) == 2  # kept
    assert chip._read(WTCSR, 8) & 0xE0 == 0 and chip._read(WTCSR, 8) & 7 == 3
    assert chip._read(SMR, 8) == 0 and chip._read(BRR, 8) == 0xFF
    assert chip._read(SBYCR, 8) == 0x80  # kept


def test_sleep_mode_keeps_them():
    chip = _prepared(0x00)
    assert chip._read(FTCSR, 8) & 0x80
    assert chip._read(TCR, 8) == 1 and chip._read(TOCR, 8) == 0xE3
    assert chip._read(CHCR0, 32) == 0x5E00 and chip._read(DMAOR, 32) == 8
    assert chip._read(SMR, 8) == 0x30


def test_no_input_capture_interrupt_after_standby():
    # The boot ROM's order: standby, then ICIE with the FRT at level 15 (OBSERVED, a trace
    # of the board on Battle Stations): no ICI is pending, the ICF having been cleared.
    chip = _prepared(0x80)
    chip._write(IPRB, 16, 0x0F00)
    chip._write(VCRC, 16, 0x6400)
    chip._write(TIER, 8, 0x81)
    chip.sr = 0
    chip.intc.update()
    assert chip._onchip_level == 0
