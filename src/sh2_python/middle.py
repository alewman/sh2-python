# SPDX-License-Identifier: MIT
"""The middle timing level: the instruction level, and what one instruction leaves the next.

A board chooses it with ``SH7604(..., timing="middle")``. The instruction level
(``instruction.py``) counts each instruction by itself, so code that loads, stores and
multiplies runs faster than at the **pipeline** level (``pipeline.py``), the chip's
specification. This level carries three values from one instruction to the next and with them
charges the stalls that a stage scheduler makes in code run from the cache. It is a better
instruction level. It is **not** the pipeline level and must not be called equal to it.

**What is carried** (in the pipeline's own fields, so a saved state holds them):

- ``_p_lu_slot``: 1 when the last instruction's last MA lies in this instruction's EX slot;
- ``_p_lu_dest``: the register that MA loads (a mask, 0 for none);
- ``_p_mm_end``: the clock at which the multiplier is free.

**The rule**, on top of the instruction level's. The first three are DOC, by the pipeline
level's reading of the sections named (docs/timing.md). The last three say how this level
places states without a slot table; no manual says them: OBSERVED against the pipeline level.

- One state before EX when the last MA is in EX's slot and that slot splits: EX uses the
  loaded register (PM 7.5), or a new longword is fetched in it (PM 7.4). A longword is new at
  an instruction on a longword boundary, or in a delay slot whose branch goes to the second
  half of one; an instruction that holds the next one's ID (``stall``) has no such fetch.
- One state inside an instruction of several slots whose own MA meets such a fetch (PM 7.4).
- An MA that needs the multiplier lasts until the running ``mm`` ends (PM 7.7.2).
- OBSERVED: ``MAC`` takes its slots (2) and pays its splits by the rules above. Table 7.2
  gives 3; that the third is one split is our reading.
- OBSERVED: every access is made at its own MA slot, counted from EX, and the instruction
  ends its states after EX: the clock may step back over an access that runs on in the next
  slot, as the pipeline's cursor does.
- OBSERVED: a fetch's first state lies under an earlier instruction's slots; its others are
  this one's.

**Left out**, as at the instruction level: the words fetched and dropped after a taken branch,
``TRAPA`` or an exception (PM 7.7.5, 7.7.7: their bus cycles and line fills are not made), a
fetch of several states under other instructions' slots, words fetched ahead (a store over the
next two or three instructions is seen at once), an exception's accesses in their own slots.
docs/middle-level.md has each with a program and its count, and two additions tried and not
kept.

**Evidence.** OBSERVED against our own pipeline level, which meets 67 of 68 loops MEASURED on
one CPS-3 and one MEASURED on a 32X; those loops meet this level directly too
(tests/test_middle.py). No other claim about hardware.

**The machinery.** As the instruction level's: the constructor binds :meth:`_step_middle`,
:meth:`_ma_next_middle` and :meth:`_exception_middle` over ``step``, ``_ma_next`` and
``_exception`` on the instance. The other two levels do not reach this module.
"""

from sh2_python._core import VECTOR_ADDRESS_ERROR, VECTOR_DMA_ADDRESS_ERROR, VECTOR_SLOT_ILLEGAL
from sh2_python.pipeline import KIND_COND, KIND_COND_DELAYED, KIND_PLAIN, Plan


class MiddleMixin:
    """The middle timing level (module docstring), used only when the constructor's
    ``timing`` is ``"middle"``."""

    clock: int

    def _middle_reset(self) -> None:
        """The level's own two values, for one instruction; neither is read across steps."""
        #: The plan of the instruction whose handler runs; None outside one and in an
        #: exception sequence, whose accesses follow the instruction level's rule.
        self._m_plan: Plan | None = None
        #: The slot in which the instruction's own MA meets the fetch of a new longword, or -1.
        self._m_split = -1

    def _step_middle(self) -> int:
        """``step()`` at the middle level: one instruction or exception sequence.

        The same order of checks as the other levels' (_core.py, instruction.py).
        """
        start = self.clock
        pc = self.pc
        if pc != self._p_pc:
            # The host moved the PC: nothing fetched or in flight belongs to this code.
            self._fl0 = self._fl1 = -1
            self._p_lu_slot = 0
        if start >= self._next_event:
            self._service_events()
        if self.dmac.active:
            if self.nmi != self._nmi_seen:
                self._nmi_edge()  # NMIF stops the channels (HM 9.2.7)
            self.dmac.run()  # its cycles hold the bus: the instruction starts after them
        target = self.delay_target
        if target < 0:
            if self._address_error:
                self._address_error = False
                self._exception(VECTOR_ADDRESS_ERROR, pc, -1, "address_error")
                self._p_pc = self.pc
                return self.clock - start
            if self._dma_address_error:
                # As the pipeline level (_core.py): HM 4.1, 4.3.2, 14.3.2.
                self._dma_address_error = False
                self.sleeping = False
                self._exception(VECTOR_DMA_ADDRESS_ERROR, pc, -1, "address_error")
                self._p_pc = self.pc
                return self.clock - start
            if self.nmi != self._nmi_seen:
                self._nmi_edge()
            if not self._no_interrupt and self._interrupt_due():
                self._take_interrupt()
                self._p_pc = self.pc
                return self.clock - start
            self._no_interrupt = False
            if self.sleeping:
                # SLEEP (HM 14.3.1): idle in short slices so the board can raise IRL.
                self.clock += min(max(self._next_event - self.clock, 1), 16)
                return self.clock - start
            if pc & 1 or pc >= 0xFFFFFE00:
                # HM table 4.6, 4.3.2: nothing executed; the saved PC is that address.
                self._exception(VECTOR_ADDRESS_ERROR, pc, -1, "address_error")
                self._p_pc = self.pc
                return self.clock - start

        line = pc & 0xFFFFFFFC
        if line == self._fl0:
            value = self._fv0
        else:
            before = self.clock
            value = self._read_fetch(line)
            if self.clock > before:
                self.clock -= 1  # its first state is under an earlier instruction's slot
            self._fl1, self._fv1 = self._fl0, self._fv0
            self._fl0, self._fv0 = line, value
        op = (value & 0xFFFF) if pc & 2 else (value >> 16)
        plan = self._plans[op]
        kind = plan.kind
        stall = plan.stall
        # Is a longword fetched in this instruction's EX slot (PM 7.4.2: every second one)?
        new = target & 2 if target >= 0 else not pc & 2
        if self._p_lu_slot == 1 and (
            self._uses[op] & self._p_lu_dest  # PM 7.5
            or (new and stall == 0)  # PM 7.4
        ):
            self.clock += 1
        ex = self._p_ex = self.clock
        if target >= 0:
            # The delay slot (HM 4.6.1: no interrupt or address error between it and its
            # branch).
            self.delay_target = -1
            if self._slot_illegal[op]:
                # HM 4.5.3: decoded in the slot; the saved PC is the branch target.
                self._exception(VECTOR_SLOT_ILLEGAL, target, -1, "illegal")
                self._p_pc = self.pc
                return self.clock - start
            self.pc = target
        else:
            self.pc = pc + 2
        plain = kind == KIND_PLAIN
        self._m_plan = plan
        self._m_split = stall if new and stall and plain else -1
        self._p_ma_i = 0
        self._p_ma_left = len(plan.mas)
        self._table[op](self, op)
        while self._p_ma_left:
            self._ma_next_middle()  # an MA with no data access: the multiplier's, a fault's
        if self._i_open >= 0:
            self._ma_close_middle()
        states = 1 + stall if plain else self._states[op]
        if target < 0:
            if kind == KIND_COND:
                if self.pc != pc + 2:
                    states += 2  # BT/BF taken: 3 states (PM table A.50)
            elif kind == KIND_COND_DELAYED and self.delay_target >= 0:
                states += 1  # BT/S, BF/S taken: 2 states (PM table A.50)
        self.clock = ex + states + self._i_extra
        self._i_extra = 0
        self._m_plan = None
        mas = plan.mas
        self._p_lu_slot = 1 if mas and mas[-1] == 1 + stall else 0
        self._p_lu_dest = self._load_dest[op]
        self._no_interrupt = self._blocks_interrupt[op]
        if target < 0 and self.sleeping and self.power.sbycr & 0x80:
            self._enter_standby()  # as the pipeline level (_core.py)
        self._p_pc = self.pc
        return self.clock - start

    def _ma_next_middle(self) -> None:
        """``_ma_next`` at this level: close the open MA, open the next in its own slot."""
        plan = self._m_plan
        if plan is None:
            self._ma_next_instruction()
            return
        if self._i_open >= 0:
            self._ma_close_middle()
        slot = plan.mas[self._p_ma_i]
        self._p_ma_i += 1
        self._p_ma_left -= 1
        self.clock = self._i_open = self._p_ex + slot + self._i_extra

    def _ma_close_middle(self) -> None:
        """Fix the open MA's states: its access's, or the wait for the multiplier."""
        plan = self._m_plan
        index = self._p_ma_i - 1
        opened = self._i_open
        took = max(self.clock - opened, 1)
        if index == plan.mul:
            # PM 7.7.2: extended until the running mm ends; then its own begins.
            took = max(took, self._p_mm_end - opened)
            if plan.mm:
                self._p_mm_end = opened + took + plan.mm
        self._i_extra += took - 1
        if plan.mas[index] == self._m_split:
            self._i_extra += 1  # PM 7.4: a longword's fetch in the same slot
        self._i_open = -1

    def _exception_middle(
        self, vector: int, saved_pc: int, level: int, sequence: str, external: int = -1
    ) -> None:
        """``_exception`` at this level: the instruction level's sequence, and nothing of the
        instruction before it left for the handler's first. docs/middle-level.md has the
        accesses in PM figure 7.95's own slots, tried and not kept."""
        self._exception_instruction(vector, saved_pc, level, sequence, external)
        self._p_lu_slot = 0


__all__ = ["MiddleMixin"]
