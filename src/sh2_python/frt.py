# SPDX-License-Identifier: MIT
"""The 16-bit free-running timer (FRT): FRC, two output compares with FTOA/FTOB, input capture.

HM chapter 11. FRC counts φ/8, φ/32 or φ/128 (TCR.CKS1-0 = 00, 01, 10) or rising
edges on FTCI (11). On each count:

- if FRC equalled OCRA, compare match A: FTCSR.OCFA = 1, the FTOA pin takes TOCR.OLVLA,
  and with FTCSR.CCLRA = 1 FRC becomes H'0000 instead of counting on (HM 11.4.2,
  11.4.3; 11.4.6: "the compare match signal is generated in the last state in which the
  values matched (at the timing for updating the count value that matched the FRC)");
- likewise OCRB and OCFB, FTOB and OLVLB (no clear);
- if FRC was H'FFFF, it overflows to H'0000 and sets OVF (HM 11.4.7).

The CPU reaches FRC, OCRA/OCRB and FICR one byte at a time through the 8-bit TEMP
register, upper byte first (HM 11.3): writing the upper byte stores it in TEMP, writing
the lower byte writes both; reading the upper byte copies the lower into TEMP. OCRA and
OCRB are read directly, both bytes, and leave TEMP alone.

The 32X wires FTOA to IRL0 and its software "bumps" the FRT to toggle it (U17); the
board sees FTOA through ``on_ftoa(level, clock)``, called whenever the pin changes.

Time is lazy: the module remembers the clock it last caught up to and counts the
timer's input clocks since, jumping from event to event (a compare match, an
overflow), so a long gap costs a few operations, not one per count. The chip asks
:meth:`next_event` for the clock of the next flag change and calls :meth:`run_until`.

Input capture on FTI (request S1, for the Saturn's MINIT/SINIT): the board drives the
pin with ``chip.set_fti(level, clock)`` (or assigns ``chip.fti``, an edge at
``chip.clock``); the FRT keeps the level in :attr:`FRT.fti`. On the edge TCR.IEDG
selects (0, falling, the initial value; 1, rising: DOC, HM 11.2.6), FRC is copied to ICR
and FTCSR.ICF is set on the same clock (DOC: HM 11.2.3, 11.4.5 and figure 11.10), and
with TIER.ICIE the FRT requests ICI at VCRC.FICV (DOC: HM 11.2.4, 11.5 table 11.3).
ICR (FICR) reads through TEMP like FRC (DOC: HM 11.3). The capture is timed on the
timer drive clock, φ/4 (DOC: HM 11.7 note 1; figures 11.8-11.10 draw the capture
signal on it), at the granularity of the rest of this module:

- HYPOTHESIS (the figures give no states): the drive clock's edges fall on the φ states
  that are multiples of 4 (the phase the φ/8 count already assumes); the pin is sampled
  on the first drive-clock edge after the pin's edge, the capture signal lasts one drive
  clock (figure 11.8), and ICF and ICR change at its end (figure 11.10), so an edge at
  state ``t`` is captured at ``(t // 4 + 2) * 4``: 5 to 8 states later. A count of FRC
  at that same state comes first (ICR takes the counted value). What would settle it: a
  Saturn (or any SH7604 board) with FTI on a signal of known timing, reading ICR
  against FRC at φ/8 over many phases of the edge.
- DOC (HM 11.4.4, figure 11.9): when the capture signal comes while ICR's upper byte is
  being read, the capture is delayed by one drive clock. HYPOTHESIS for the window: this
  core makes an on-chip access in one state, so "while" is an upper-byte read of ICR at
  a state inside the capture signal's drive clock (``c - 4 <= read < c`` for a capture
  due at ``c``); the capture moves to ``c + 4``.
- DOC (HM 11.2.3): the input pulse must be at least six φ wide to be captured reliably.
  HYPOTHESIS: a narrower pulse is captured all the same (the model has no synchroniser
  to miss it); the Saturn's write-strobe width is saturn-python's question (its U list).
- HYPOTHESIS: IEDG is read at the pin's edge (a TCR write between the edge and the
  capture does not cancel it); every selected edge is captured in turn, each at its own
  clock; an edge given at a clock the FRT has already counted past (the board let this
  chip run ahead of the writer) is captured when the FRT next catches up, with the FRC
  of that moment; a reset cancels captures in flight (ICR is H'0000 after a reset, HM
  11.2.3) and leaves the pin's level, which is the board's.

Not modelled yet (rung 5): the external clock FTCI (the pin exists as ``chip.ftci`` but
is not sampled), module standby.
"""

from sh2_python._module import Module, Register

DIVIDERS = (8, 32, 128, 0)  # TCR.CKS1-0; 0 = external clock (FTCI)
NEVER = 1 << 62

ICF, OCFA, OCFB, OVF, CCLRA = 0x80, 0x08, 0x04, 0x02, 0x01


class FRT(Module):
    NAME = "frt"
    REGISTERS = (
        Register(0xFFFFFE10, "TIER", 8, 0x01),
        Register(0xFFFFFE11, "FTCSR", 8, 0x00),
        Register(0xFFFFFE12, "FRC", 16, 0x0000),
        Register(0xFFFFFE14, "OCRA", 16, 0xFFFF),
        Register(0xFFFFFE14, "OCRB", 16, 0xFFFF),
        Register(0xFFFFFE16, "TCR", 8, 0x00),
        Register(0xFFFFFE17, "TOCR", 8, 0xE0),
        Register(0xFFFFFE18, "FICR", 16, 0x0000),
    )

    def __init__(self, chip: object) -> None:
        super().__init__(chip)
        #: The FTI pin's level, as the board last drove it (0 until it does: the core's
        #: choice; a board sets its idle level with ``chip.set_fti`` before reset).
        self.fti = 0
        self.reset()

    def reset(self) -> None:
        self.tier = 0x01
        self.ftcsr = 0
        self.frc = 0
        self.ocra = self.ocrb = 0xFFFF
        self.tcr = 0
        self.tocr = 0xE0
        self.icr = 0
        self.temp = 0
        # FTOA's level from reset to the first compare match A: 0. For the chip HM says
        # so (DOC: HM 11.2.2, "After a reset, FTOA and FTOB output 0 until the first
        # compare match occurs"; appendix A table A.1, FTOA L in both resets; HM 11.7
        # note 6: unreliable at power-on until the oscillator settles). HYPOTHESIS for the
        # 32X, the machine that reads it (decision B6, 2026-11-25): the 32X ties FTOA to
        # /IRL0, and 19 early titles (Gnu Sierra, Golf betas 2-10, Motocross betas 1-7,
        # Doom betas 2 and 4) run at interrupt mask 0 with FTOA low and stall in an
        # endless level-1 interrupt. Their dev units may have differed (another SH-2
        # revision, U20, or another tie); no 32X is at hand to probe. Kept at the
        # manual's 0 (docs/validation.md, "The FTOA reset level").
        self.ftoa = 0
        self.ftob = 0
        self._flags_read = 0  # FTCSR as last read: a flag clears only after being read as 1
        self._clock = getattr(self.chip, "clock", 0)
        #: The φ states at which captures are due, in order (edges seen, not yet captured).
        self._captures: list[int] = []

    def standby(self) -> None:
        """Standby mode: "all registers" initialized (DOC: HM table 14.3; FTCSR "is
        initialized to H'00 by a reset, in standby mode", HM 11.2.4). The FTOA and FTOB
        pins keep their levels (DOC: HM 14.2.1, SBYCR.HIZ = 0 "Pin state retained in
        standby mode"; HIZ = 1, high impedance, is not modelled)."""
        ftoa, ftob = self.ftoa, self.ftob
        self.reset()
        self.ftoa, self.ftob = ftoa, ftob

    # -- counting ---------------------------------------------------------------

    @property
    def divider(self) -> int:
        return DIVIDERS[self.tcr & 3]

    def run_until(self, clock: int) -> None:
        """Count every timer input clock up to ``clock`` (φ states since reset), and make
        the input captures due by then, each at its own clock."""
        captures = self._captures
        while captures and captures[0] <= clock:
            at = captures.pop(0)
            if at > self._clock:
                self._count(at)
            self._capture()
        self._count(clock)

    def _count(self, clock: int) -> None:
        div = self.divider
        last = self._clock
        self._clock = clock
        if not div or clock <= last:
            return
        ticks = clock // div - last // div
        while ticks > 0:
            frc = self.frc
            # Counts until FRC equals each target; the count after that is the event.
            k = min((self.ocra - frc) & 0xFFFF, (self.ocrb - frc) & 0xFFFF, 0xFFFF - frc)
            if ticks <= k:
                self.frc = (frc + ticks) & 0xFFFF
                return
            frc += k
            ticks -= k + 1
            self.frc = frc
            when = (clock // div - ticks) * div  # the clock of this event's count
            self._event_count(when)

    def _event_count(self, when: int) -> None:
        frc = self.frc
        flags = 0
        nxt = (frc + 1) & 0xFFFF
        if frc == self.ocra:
            flags |= OCFA
            self._set_ftoa((self.tocr >> 1) & 1, when)
            if self.ftcsr & CCLRA:
                nxt = 0
        if frc == self.ocrb:
            flags |= OCFB
            self._set_ftob(self.tocr & 1, when)
        if frc == 0xFFFF and nxt == 0:
            flags |= OVF
        self.frc = nxt
        if flags & ~self.ftcsr:
            self.ftcsr |= flags
            self.chip.intc.update()

    def _set_ftoa(self, level: int, when: int) -> None:
        if level != self.ftoa:
            self.ftoa = level
            callback = self.chip.on_ftoa
            if callback is not None:
                callback(level, when)

    def _set_ftob(self, level: int, when: int) -> None:
        if level != self.ftob:
            self.ftob = level
            callback = self.chip.on_ftob
            if callback is not None:
                callback(level, when)

    def next_event(self) -> int:
        """The clock of the next count that sets a flag or changes a pin, or of the next
        input capture, or NEVER."""
        div = self.divider
        if not div:
            return self._captures[0] if self._captures else NEVER
        frc = self.frc
        k = min((self.ocra - frc) & 0xFFFF, (self.ocrb - frc) & 0xFFFF, 0xFFFF - frc)
        when = (self._clock // div + k + 1) * div
        if self._captures and self._captures[0] < when:
            return self._captures[0]
        return when

    # -- input capture (HM 11.2.3, 11.4.4, 11.4.5) ----------------------------------------

    def drive_fti(self, level: int, clock: int) -> None:
        """The board drives FTI to ``level`` at ``clock`` (this chip's φ states).

        The edge TCR.IEDG selects schedules a capture (module docstring: when, and what
        is HYPOTHESIS); the chip is rescheduled so the capture, and ICI, are seen at the
        boundary where they fall due.
        """
        level &= 1
        if level == self.fti:
            return
        self.fti = level
        if level != self.tcr >> 7:  # IEDG = 0 captures a fall, 1 a rise (DOC: HM 11.2.6)
            return
        at = (clock // 4 + 2) * 4  # HYPOTHESIS: sampled, then one drive clock (φ/4) later
        captures = self._captures
        if captures and captures[-1] >= at:
            at = captures[-1] + 4  # HYPOTHESIS: one capture per drive clock, in order
        captures.append(at)
        self.chip._reschedule()

    def _capture(self) -> None:
        """FRC to ICR and ICF set, on the same clock (DOC: HM 11.4.5, figure 11.10)."""
        self.icr = self.frc
        if not self.ftcsr & ICF:
            self.ftcsr |= ICF
            self.chip.intc.update()

    # -- interrupts (HM 11.5, table 11.3) -------------------------------------------

    def requests(self, intc: object) -> list[tuple[int, int]]:
        level = intc.level("frt")
        if not level:
            return []
        out = []
        tier, ftcsr = self.tier, self.ftcsr
        if tier & 0x80 and ftcsr & ICF:
            out.append((level, intc.vector(0xFFFFFE66)))  # ICI: VCRC.FICV
        if (tier & 0x08 and ftcsr & OCFA) or (tier & 0x04 and ftcsr & OCFB):
            out.append((level, intc.vector(0xFFFFFE67)))  # OCI: VCRC.FOCV
        if tier & 0x02 and ftcsr & OVF:
            out.append((level, intc.vector(0xFFFFFE68)))  # OVI: VCRD.FOVV
        return out

    # -- registers (HM 11.2, 11.3) ------------------------------------------------------

    def read8(self, address: int) -> int:
        self.run_until(self.chip.clock)
        if address == 0xFFFFFE10:
            return self.tier
        if address == 0xFFFFFE11:
            self._flags_read = self.ftcsr
            return self.ftcsr
        if address == 0xFFFFFE18 and self._captures:
            # DOC (HM 11.4.4, figure 11.9): a capture signal during the ICR upper-byte
            # read delays the capture one drive clock. HYPOTHESIS: the window is the
            # signal's drive clock, c - 4 <= read < c (module docstring).
            clock = self.chip.clock
            self._captures = [c + 4 if c - 4 <= clock < c else c for c in self._captures]
            self.chip._reschedule()
        if address in (0xFFFFFE12, 0xFFFFFE18):
            word = self.frc if address == 0xFFFFFE12 else self.icr
            self.temp = word & 0xFF
            return word >> 8
        if address in (0xFFFFFE13, 0xFFFFFE19):
            return self.temp
        if address in (0xFFFFFE14, 0xFFFFFE15):
            # DOC: HM 11.3: "When reading OCRA and OCRB, however, both upper and
            # lower-byte data is transferred directly to the CPU without passing through
            # TEMP" (TEMP keeps what it held). Until 2026-12-23 they were read as FRC is.
            word = self.ocrb if self.tocr & 0x10 else self.ocra
            return word & 0xFF if address & 1 else word >> 8
        if address == 0xFFFFFE16:
            return self.tcr
        if address == 0xFFFFFE17:
            return self.tocr
        return 0

    def write8(self, address: int, value: int) -> None:
        self.run_until(self.chip.clock)
        if address == 0xFFFFFE10:
            # ICIE (7), OCIAE (3), OCIBE (2), OVIE (1); bit 0 reads 1 (initial H'01).
            self.tier = (value & 0x8E) | 0x01
            self.chip.intc.update()
        elif address == 0xFFFFFE11:
            # Flags clear only where 0 is written after the flag was read as 1; CCLRA
            # is an ordinary read/write bit (table 11.2 note 1).
            cleared = ~value & self._flags_read & (ICF | OCFA | OCFB | OVF)
            self.ftcsr = (self.ftcsr & ~cleared & ~CCLRA) | (value & CCLRA)
            # A flag set again must be read again (DOC: HM 11.2.4, "read 1, then write 0").
            # Until 2026-12-23 one read let every later 0 through.
            self._flags_read &= ~cleared
            self.chip.intc.update()
        elif address in (0xFFFFFE12, 0xFFFFFE14):
            self.temp = value
        elif address == 0xFFFFFE13:
            self.frc = (self.temp << 8) | value
        elif address == 0xFFFFFE15:
            if self.tocr & 0x10:
                self.ocrb = (self.temp << 8) | value
            else:
                self.ocra = (self.temp << 8) | value
        elif address == 0xFFFFFE16:
            # IEDG (7), CKS1-0 (1-0); bits 6-2 read 0 (HM 11.2.6). A new clock source
            # starts counting from the current clock.
            self.tcr = value & 0x83
        elif address == 0xFFFFFE17:
            # Bits 7-5 read 1, bits 3-2 read 0 (HM 11.2.7).
            self.tocr = (value & 0x13) | 0xE0
        self.chip._reschedule()

    def state(self) -> dict[str, int]:
        return {
            "TIER": self.tier,
            "FTCSR": self.ftcsr,
            "FRC": self.frc,
            "OCRA": self.ocra,
            "OCRB": self.ocrb,
            "TCR": self.tcr,
            "TOCR": self.tocr,
            "FICR": self.icr,
            "TEMP": self.temp,
            "FTOA": self.ftoa,
            "FTOB": self.ftob,
        }

    def load_state(self, values: dict[str, int]) -> None:
        self.tier = values["TIER"]
        self.ftcsr = values["FTCSR"]
        self.frc = values["FRC"]
        self.ocra = values["OCRA"]
        self.ocrb = values["OCRB"]
        self.tcr = values["TCR"]
        self.tocr = values["TOCR"]
        self.icr = values["FICR"]
        self.temp = values["TEMP"]
        self.ftoa = values["FTOA"]
        self.ftob = values["FTOB"]
        self._clock = self.chip.clock

    def internal(self) -> tuple[int, ...]:
        """The clock FRC was last counted to, FTCSR as last read, the FTI pin's level and
        the clocks of the captures in flight (layout 2, S1; layout 1 was the first two)."""
        return (self._clock, self._flags_read, self.fti, *self._captures)

    def load_internal(self, values: tuple[int, ...]) -> None:
        # A layout-1 state (before S1) has no pin and no capture: FTI at 0, none due.
        self._clock, self._flags_read = values[0], values[1]
        self.fti = values[2] if len(values) > 2 else 0
        self._captures = list(values[3:])


__all__ = ["FRT"]
