# SPDX-License-Identifier: MIT
"""Standby at the instruction timing level: SLEEP outside a slot with SBYCR.SBY set enters it
(instruction.py), as test_standby.py checks at the pipeline level (U18, HM table 14.3)."""

import pytest
from conftest import make

TCR, TOCR, DMAOR, SBYCR = 0xFFFFFE16, 0xFFFFFE17, 0xFFFFFFB0, 0xFFFFFE91
SLEEP, NOP, BRA = 0x001B, 0x0009, 0xA001


@pytest.mark.parametrize("timing", ["pipeline", "instruction"])
@pytest.mark.parametrize(
    ("words", "steps", "sby", "want"),
    [
        ([SLEEP, NOP, NOP], 1, 0x80, (0, 0xE0, 0)),
        ([SLEEP, NOP, NOP], 1, 0x00, (1, 0xE3, 8)),
        # SLEEP in a slot does not enter it: the model's rule, not a claim about the chip.
        ([BRA, SLEEP, NOP, NOP], 2, 0x80, (1, 0xE3, 8)),
    ],
)
def test_sleep_enters_standby_at_both_levels(timing, words, steps, sby, want):
    chip = make(words, timing=timing).chip
    chip.sr = 0xF0
    chip._write(TCR, 8, 0x01)
    chip._write(TOCR, 8, 0xE3)
    chip._write(DMAOR, 32, 8)
    chip._write(SBYCR, 8, sby)
    for _ in range(steps):
        chip.step()
    assert chip.sleeping
    assert (chip._read(TCR, 8), chip._read(TOCR, 8), chip._read(DMAOR, 32)) == want
