# SPDX-License-Identifier: MIT
"""The watchdog timer (WDT): an 8-bit counter used as a watchdog or an interval timer.

HM chapter 12. WTCNT counts the clock WTCSR.CKS2-0 selects (φ/2 up to φ/8192) while
WTCSR.TME = 1. On overflow (H'FF -> H'00): in interval-timer mode (WT/IT = 0) WTCSR.OVF
is set and the ITI interrupt requested; in watchdog mode (WT/IT = 1) RSTCSR.WOVF is set,
the WDTOVF pin pulses, and with RSTCSR.RSTE = 1 the chip resets itself; with RSTE = 0 only
WTCSR and WTCNT are reset, which stops the timer.

Registers (HM 12.2, U16): WTCSR and WTCNT read at H'FFFFFE80 and H'FFFFFE81 but are
written only by a **word** write to H'FFFFFE80 whose upper byte is H'A5 (WTCSR) or
H'5A (WTCNT); RSTCSR reads at H'FFFFFE83 and is written by a word write to H'FFFFFE82:
H'5A to write RSTE/RSTS, H'A5 with a lower byte of H'00 to clear WOVF (HM 12.2.4,
figure 12.3).

Rungs 0-2 model the counter, the flags, ITI, and ``on_wdtovf``; the self-reset in
watchdog mode is reported through ``on_wdtovf`` but does not reset the chip yet (a
later rung, with HM 12.3.2's timing).
"""

from sh2_python._module import Module, Register

DIVIDERS = (2, 64, 128, 256, 512, 1024, 4096, 8192)  # WTCSR.CKS2-0 (HM 12.2.2)
NEVER = 1 << 62


class WDT(Module):
    NAME = "wdt"
    REGISTERS = (
        Register(0xFFFFFE80, "WTCSR", 8, 0x18),
        Register(0xFFFFFE81, "WTCNT", 8, 0x00),
        Register(0xFFFFFE83, "RSTCSR", 8, 0x1F),
    )

    def __init__(self, chip: object) -> None:
        super().__init__(chip)
        self.reset()

    def reset(self) -> None:
        self.wtcsr = 0x18
        self.wtcnt = 0
        self.rstcsr = 0x1F
        # The flags as read since they were last set: 0 written clears only those.
        self._ovf_read = self._wovf_read = 0
        self._clock = getattr(self.chip, "clock", 0)

    def standby(self) -> None:
        """Standby mode: WTCSR bits 7-5 (OVF, WT/IT, TME) and RSTCSR initialized, WTCSR's
        CKS2-0 and WTCNT kept (DOC: HM table 14.3, HM 12.2.2). The count after an NMI that
        times the oscillator's settling (HM 12.3.3) is not modelled: the NMI is taken at
        once."""
        self.run_until(self.chip.clock)
        self.wtcsr &= 0x1F
        self.rstcsr = 0x1F
        self._ovf_read = self._wovf_read = 0

    def run_until(self, clock: int) -> None:
        last = self._clock
        self._clock = clock
        if not self.wtcsr & 0x20 or clock <= last:  # TME
            return
        div = DIVIDERS[self.wtcsr & 7]
        ticks = clock // div - last // div
        total = self.wtcnt + ticks
        if total <= 0xFF:
            self.wtcnt = total
            return
        self.wtcnt = total & 0xFF
        when = (last // div + (0x100 - (total - ticks))) * div
        if self.wtcsr & 0x40:  # watchdog mode
            self.rstcsr |= 0x80  # WOVF
            if not self.rstcsr & 0x40:
                # RSTE = 0. DOC: HM 12.2.3, "LSI not reset internally, but WTCNT and WTCSR
                # reset within WDT" (12.4.5 says it again): the timer stops after one
                # overflow. Until 2026-12-23 it ran on (U16).
                self.wtcsr = 0x18
                self.wtcnt = 0
                self._ovf_read = 0
            if self.chip.on_wdtovf is not None:
                self.chip.on_wdtovf(when)
        else:
            self.wtcsr |= 0x80  # OVF: interval timer
            self.chip.intc.update()

    def next_event(self) -> int:
        if not self.wtcsr & 0x20:
            return NEVER
        div = DIVIDERS[self.wtcsr & 7]
        return (self._clock // div + (0x100 - self.wtcnt)) * div

    def requests(self, intc: object) -> list[tuple[int, int]]:
        # ITI: interval-timer overflow (HM 12.3.2), level IPRA.WDTIP, vector VCRWDT.WITV.
        level = intc.level("wdt")
        if level and self.wtcsr & 0x80 and not self.wtcsr & 0x40:
            return [(level, intc.vector(0xFFFFFEE4))]
        return []

    def read8(self, address: int) -> int:
        self.run_until(self.chip.clock)
        if address == 0xFFFFFE80:
            self._ovf_read = self.wtcsr & 0x80
            return self.wtcsr
        if address == 0xFFFFFE81:
            return self.wtcnt
        if address == 0xFFFFFE83:
            self._wovf_read = self.rstcsr & 0x80
            return self.rstcsr
        # H'FFFFFE82: HM 12.2 lists no register read there (RSTCSR reads at H'FFFFFE83).
        # HYPOTHESIS (own choice): 0, like the core's other undocumented reads.
        return 0

    def write(self, address: int, width: int, value: int) -> None:
        # Byte and longword writes are ignored: only the keyed word writes reach the
        # registers (HM 12.2.4, "cannot be written by byte or longword transfer").
        if width != 16:
            return
        self.run_until(self.chip.clock)
        key, data = value >> 8, value & 0xFF
        if address == 0xFFFFFE80:
            if key == 0xA5:
                # OVF can only be cleared, by 0 written after it was read as 1 (DOC: HM
                # 12.2.2, "Cleared by reading OVF, then writing 0 in OVF"; U16); bits 4-3
                # read 1. Until 2026-12-23 any write of 0 cleared it.
                ovf = self.wtcsr & 0x80
                if not data & 0x80 and self._ovf_read:
                    ovf = 0
                self.wtcsr = (data & 0x67) | 0x18 | ovf
                if not data & 0x20:
                    # A write with TME = 0 clears OVF too, whatever bit 7 says (U16):
                    # OBSERVED on Ymir 0.4.1 and Mednafen 1.32.1 (an ITI handler that
                    # writes A582h leaves WTCSR 1Ah and is entered once; one that writes
                    # A5A2h keeps OVF and is entered again at each RTE); VR Golf '97's ITI
                    # handler writes A582h without reading WTCSR and storms without it. HM 12.2.2
                    # names only the read-1-write-0 clear: HYPOTHESIS for the chip.
                    self.wtcsr &= 0x7F
                    # DOC: HM 12.2.1 (WTCNT is initialized "when the TME bit is cleared
                    # to 0") and 12.2.2 bit 5 (TME = 0: "WTCNT is initialized to H'00 and
                    # count-up stops").
                    self.wtcnt = 0
                self._ovf_read &= self.wtcsr
                self.chip.intc.update()
            elif key == 0x5A and self.wtcsr & 0x20:
                # While TME = 0 the counter is held at H'00, so a WTCNT write then does
                # not stay: the reading of HM 12.2.2 above that Ymir 0.4.3 and Mednafen
                # 1.32.1 both follow (OBSERVED, U16); HYPOTHESIS for the chip.
                self.wtcnt = data
        elif address == 0xFFFFFE82:
            # DOC: HM 12.2.4 and figure 12.3: H'5A writes RSTE and RSTS and leaves WOVF,
            # H'A5 with H'00 clears WOVF and leaves them (U16; OBSERVED alike on two
            # emulators). Until 2026-12-23 the two keys were swapped here.
            if key == 0x5A:
                self.rstcsr = (self.rstcsr & 0x80) | (data & 0x60) | 0x1F
            elif key == 0xA5 and data == 0 and self._wovf_read:
                # DOC: HM 12.2.3, "Cleared by reading WOVF, then writing 0 in WOVF".
                self.rstcsr &= 0x7F
                self._wovf_read = 0
        self.chip._reschedule()

    def state(self) -> dict[str, int]:
        return {"WTCSR": self.wtcsr, "WTCNT": self.wtcnt, "RSTCSR": self.rstcsr}

    def load_state(self, values: dict[str, int]) -> None:
        self.wtcsr = values["WTCSR"]
        self.wtcnt = values["WTCNT"]
        self.rstcsr = values["RSTCSR"]
        self._clock = self.chip.clock

    def internal(self) -> tuple[int, ...]:
        """The clock WTCNT was last counted to, and OVF and WOVF as read (they clear only
        after a read of 1)."""
        return (self._clock, self._ovf_read, self._wovf_read)

    def load_internal(self, values: tuple[int, ...]) -> None:
        self._clock, self._ovf_read, self._wovf_read = values


__all__ = ["WDT"]
