# SPDX-License-Identifier: MIT
"""Rung 0: the FRT's input capture on FTI (request S1; HM 11.2.3-11.2.6, 11.4.4, 11.4.5, 11.5).

Every rule tested here is DOC except the timing of the capture within the drive clock,
which is the module's HYPOTHESIS (frt.py's docstring): an edge at state ``t`` is captured
at ``(t // 4 + 2) * 4``. The tests pin that choice so that a change to it is seen.
"""

import struct

from conftest import make

from sh2_python import SH7604

TIER, FTCSR, FRC_H, FRC_L, TCR, FICR_H, FICR_L = (
    0xFFFFFE10, 0xFFFFFE11, 0xFFFFFE12, 0xFFFFFE13, 0xFFFFFE16, 0xFFFFFE18, 0xFFFFFE19,
)  # fmt: skip
IPRB, VCRC = 0xFFFFFE60, 0xFFFFFE66
ICF = 0x80


def bare():
    return SH7604(lambda address, width, kind: 0, lambda address, width, value, kind: None)


def at(chip, clock):
    """Move the chip's clock to ``clock`` and make what fell due (a step boundary)."""
    chip.clock = clock
    chip._service_events()


def icr(chip):
    return (chip._read(FICR_H, 8) << 8) | chip._read(FICR_L, 8)


def test_falling_edge_by_default_captures_frc_and_sets_icf():
    chip = bare()
    chip.set_fti(1, 100)  # a rise: IEDG = 0 takes falls only (HM 11.2.6)
    at(chip, 200)
    assert not chip._read(FTCSR, 8) & ICF and icr(chip) == 0
    chip.set_fti(0, 210)  # captured at (210 // 4 + 2) * 4 = 216
    at(chip, 215)
    assert not chip._read(FTCSR, 8) & ICF
    at(chip, 216)
    assert chip._read(FTCSR, 8) & ICF
    assert icr(chip) == 216 // 8  # FRC at φ/8, counted from state 0


def test_rising_edge_with_iedg():
    chip = bare()
    chip._write(TCR, 8, 0x80)  # IEDG = 1
    chip.set_fti(1, 64)  # captured at 72
    chip.set_fti(0, 80)  # a fall: not selected
    at(chip, 400)
    assert chip._read(FTCSR, 8) & ICF and icr(chip) == 72 // 8


def test_fti_property_is_an_edge_at_the_chip_clock():
    chip = bare()
    chip.clock = 40
    chip.fti = 1
    chip.fti = 0  # a fall at 40: captured at 48
    assert chip.fti == 0
    at(chip, 48)
    assert chip._read(FTCSR, 8) & ICF and icr(chip) == 6


def test_icr_reads_through_temp():
    chip = bare()
    chip._write(FRC_H, 8, 0x12)
    chip._write(FRC_L, 8, 0xF0)  # FRC = H'12F0 from state 0
    chip.set_fti(1, 0)
    chip.set_fti(0, 0)  # captured at 8: FRC H'12F1
    at(chip, 100)
    assert chip._read(FICR_H, 8) == 0x12  # the lower byte goes to TEMP (HM 11.3)
    chip._write(FRC_H, 8, 0x55)  # TEMP is shared: a write to another register's upper byte
    assert chip._read(FICR_L, 8) == 0x55  # ... is what the lower read returns
    assert chip._read(FICR_H, 16) == 0x12F1


def test_capture_during_icr_upper_read_is_one_drive_clock_late():
    chip = bare()
    chip.set_fti(1, 0)
    chip.set_fti(0, 133)  # due at 140 (FRC 17); delayed, at 144 (FRC 18)
    chip.clock = 137  # inside the capture signal's drive clock, 136-139 (HM figure 11.9)
    assert chip._read(FICR_H, 8) == 0  # the old ICR
    at(chip, 143)
    assert not chip._read(FTCSR, 8) & ICF
    at(chip, 144)
    assert chip._read(FTCSR, 8) & ICF and icr(chip) == 18


def test_icr_read_before_the_capture_signal_does_not_delay():
    chip = bare()
    chip.set_fti(1, 0)
    chip.set_fti(0, 133)  # due at 140
    chip.clock = 135  # before the signal's drive clock
    chip._read(FICR_H, 8)
    at(chip, 140)
    assert chip._read(FTCSR, 8) & ICF and icr(chip) == 17


def test_icf_clears_only_after_being_read_as_1():
    chip = bare()
    chip.set_fti(1, 0)
    chip.set_fti(0, 0)
    chip.clock = 8
    chip._write(FTCSR, 8, 0x00)  # not read as 1 yet: stays (HM 11.2.5)
    assert chip._read(FTCSR, 8) & ICF
    chip._write(FTCSR, 8, 0x00)
    assert not chip._read(FTCSR, 8) & ICF


def test_icf_cannot_be_set_by_software():
    chip = bare()
    chip._write(FTCSR, 8, 0x80)
    assert not chip._read(FTCSR, 8) & ICF


def test_ici_is_requested_with_icie():
    chip = bare()
    chip._write(IPRB, 8, 0x07)  # FRTIP = 7
    chip._write(VCRC, 8, 0x41)  # FICV = H'41
    chip.set_fti(1, 0)
    chip.set_fti(0, 0)
    at(chip, 8)
    assert chip._read(FTCSR, 8) & ICF and chip._onchip_level == 0  # ICIE = 0
    chip._write(TIER, 8, 0x80)
    assert (chip._onchip_level, chip._onchip_vector) == (7, 0x41)


def test_each_selected_edge_is_captured_in_turn():
    chip = bare()
    chip.set_fti(1, 0)
    chip.set_fti(0, 0)  # due at 8
    chip.set_fti(1, 100)
    chip.set_fti(0, 102)  # due at 108 (FRC 13)
    at(chip, 50)
    assert icr(chip) == 1
    at(chip, 108)
    assert icr(chip) == 13


def test_narrow_pulse_is_captured():
    # HYPOTHESIS (frt.py): HM 11.2.3 asks for six φ or more; narrower is still captured.
    chip = bare()
    chip.set_fti(1, 0)
    chip.set_fti(0, 20)
    chip.set_fti(1, 21)
    at(chip, 40)
    assert chip._read(FTCSR, 8) & ICF


def test_reset_cancels_a_capture_in_flight_and_keeps_the_pin():
    chip = bare()
    chip.set_fti(1, 0)
    chip.set_fti(0, 10)  # due at 16
    chip.reset()
    at(chip, 100)
    assert not chip._read(FTCSR, 8) & ICF and chip.fti == 0


def test_undriven_pin_keeps_the_frt_as_it_was():
    chip = bare()
    assert chip.frt.internal() == (chip.frt._clock, 0, 0)
    assert chip.frt.next_event() == 0x10000 * 8  # the overflow, as before S1


def test_save_state_carries_the_pin_and_the_capture_in_flight():
    chip = bare()
    chip.set_fti(1, 0)
    chip.set_fti(0, 30)  # due at 36
    chip.clock = 32
    state = chip.capture_state()
    assert state.internal["frt"][2:] == (0, 36)
    fresh = bare()
    fresh.restore_state(state)
    assert fresh.fti == 0
    at(fresh, 36)
    assert fresh._read(FTCSR, 8) & ICF and icr(fresh) == 4
    # A layout-1 state (two integers, before S1) loads with the pin at 0, nothing due.
    old = bare()
    old.restore_state(state.__class__(internal={"frt": (32, 0)}, clock=32))
    assert old.frt._captures == [] and old.fti == 0


def test_s1_repro_a_sinit_write_takes_the_slaves_ici():
    """S1: the master's 16-bit write to SINIT pulses the slave's FTI (Saturn, DUAL 1.2).

    The board here is the test: the master's write callback drives the slave's pin at the
    master's clock (both chips count φ from the same start), a low pulse of six states.
    """
    handler, table = 0x06002000, 0x06004000
    # Slave: unmask (MOV #0,R0; LDC R0,SR), then wait (BRA $; NOP).
    wait = struct.pack(">HH", 0xAFFE, 0x0009)
    slave = make([0xE000, 0x400E, 0xAFFE, 0x0009], data={handler: wait})
    slave.chip.vbr = table
    slave.load(table + 0x41 * 4, struct.pack(">I", handler))
    slave.chip.set_fti(1, 0)  # the pin idles high (a low pulse: the falling edge captures)
    slave.chip._write(IPRB, 8, 0x07)
    slave.chip._write(VCRC, 8, 0x41)
    slave.chip._write(TIER, 8, 0x80)
    # Master: MOV.W R0,@R1 with R1 = SINIT (cache-through, H'21000000); then BRA $; NOP.
    master = make([0x2101, 0xAFFE, 0x0009])
    master.chip.R[0], master.chip.R[1] = 0x1234, 0x21000000
    edges = []
    passthrough = master.chip.write

    def board_write(address, width, value, kind):
        if 0x01000000 <= address & 0x1FFFFFFF < 0x01800000 and width == 16:
            t = master.chip.clock
            edges.append(t)
            slave.chip.set_fti(0, t)
            slave.chip.set_fti(1, t + 6)
        else:
            passthrough(address, width, value, kind)

    master.chip.write = board_write
    for _ in range(4):
        master.chip.step()
    assert len(edges) == 1
    due = (edges[0] // 4 + 2) * 4
    while slave.chip.clock < due + 40:
        slave.chip.step()
    assert slave.chip._read(FTCSR, 8) & ICF
    assert icr(slave.chip) == due // 8  # FRC at the capture (φ/8 from state 0)
    assert handler <= slave.chip.pc <= handler + 4  # ICI taken through VCRC.FICV
