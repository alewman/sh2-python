# SPDX-License-Identifier: MIT
"""The instruction timing level: each instruction costs its table states, no stage scheduler.

The chip's default timing is the **pipeline** level (``pipeline.py``): PM section 7's stage
scheduler, every slot placed and timed. This module is the second, coarser level a board may
choose instead (``SH7604(..., timing="instruction")``), for hosts that need speed more than
the pipeline's fine timing (the family's charter, axis B: "instruction: results and
instruction-level timing"). It is a model of its own, judged against the pipeline level by
the board that chooses it, not a faster way to run the pipeline (docs/timing.md, "The
instruction level").

**The rule** (DOC: PM table 7.2 and table A.50, the SH-2 column; the counting of PM 7.3).
An instruction starts at ``t0``, the clock when the previous one ended, and lasts

- its execution states from PM table 7.2 (``pipeline.CLASSES[...].states``: the minimum, with
  one-state memory and no contention), plus 2 for a taken ``BT``/``BF`` and 1 for a taken
  ``BT/S``/``BF/S`` (PM table A.50: 3/1 and 2/1; ``pipeline.TAKEN_EXTRA``);
- plus, for each of its memory accesses, the states that access took beyond one (a cache hit
  or an on-chip register costs nothing extra; an external cycle its BSC states and the
  board's WAIT; a line fill its whole burst; a store the wait for the write buffer);
- plus, when its opcode is in a longword not yet fetched, that fetch's states beyond one;
- or, if longer, the time its accesses took back to back (the fetch, then the data accesses,
  each starting where the last ended). That happens only when two or more of them leave the
  chip: on one-state external memory a load fetched from the bus lasts 2, as the pipeline
  level's IF/MA split makes it (PM 7.4.1); a cache hit or an on-chip access takes no time
  here, so code run from the cache meets the table exactly.

An exception sequence lasts the states PM figures 7.95-7.97 draw from its first EX to the
handler's (``pipeline.EXCEPTIONS``: 9 for an interrupt or address error, 8 for an illegal
instruction) plus its accesses' extra states, the same way.

The accesses themselves are the pipeline level's, unchanged: the same bus cycles through the
same cache, BSC, write buffer, refresh and DMAC, in the same order, each at the clock the
instruction has reached (the fetch first, then the data accesses in the handler's order). Only
when they happen and how long the instruction lasts differ. **Not modelled at this level**
(each a difference from the pipeline level, which models it): the overrun fetches of taken
branches and exceptions (U11: those bus cycles and line fills are not made), IF/MA slot
splits (PM 7.4) beyond the back-to-back rule above (a cache-hit fetch never splits here),
load-use stalls (PM 7.5), the multiplier's ``mm`` states and the MA they
extend (PM 7.7.2), and every slot-level placement of a cycle inside its instruction.

**Evidence.** The table is DOC. Whether the SH-2 behaves like this is not the claim: it does
not (the pipeline level is the specification of the chip's timing, and the only hardware
numbers, DN's and 32xspd's, need its splits and ``mm`` states). The claim is narrower: on PM's
own one-state, contention-free case the two levels agree instruction for instruction
(tests/test_instruction.py), and elsewhere this level runs faster than the chip by what the
list above leaves out (HYPOTHESIS for any given program; the board that chooses it measures
the divergence).

**The machinery.** The handlers are the pipeline level's; the only hooks they reach are
``_ma_next`` (one per data access, as ``_read``/``_write`` call it) and ``_exception``. The
chip's constructor binds :meth:`_step_instruction`, :meth:`_ma_next_instruction` and
:meth:`_exception_instruction` over ``step``, ``_ma_next`` and ``_exception`` on the instance
when ``timing="instruction"``; with the default the pipeline level's methods run untouched.
The fetched longword is kept as the pipeline keeps it (``_fl0``/``_fv0``), so a state saved at
one level holds the same fields (a state does not move between levels: ``ChipState`` says
nothing of the level).
"""

from sh2_python._core import VECTOR_ADDRESS_ERROR, VECTOR_DMA_ADDRESS_ERROR, VECTOR_SLOT_ILLEGAL
from sh2_python.pipeline import KIND_COND, KIND_COND_DELAYED, Plan


class InstructionMixin:
    """The instruction timing level (module docstring); mixed into the chip beside the
    pipeline, used only when the constructor's ``timing`` is ``"instruction"``."""

    clock: int
    _states: list[int]
    _exception_states: dict[str, int]

    def _instruction_reset(self) -> None:
        """The level's own two values; they are back to these at every step boundary."""
        #: The clock at which the instruction's open access started (-1: none open).
        self._i_open = -1
        #: The states the instruction's accesses took beyond one each, so far.
        self._i_extra = 0

    def _step_instruction(self) -> int:
        """``step()`` at the instruction level: one instruction or exception sequence.

        The same order of checks as the pipeline level's ``step`` (_core.py), with each
        instruction timed by the rule of the module docstring.
        """
        start = self.clock
        if self.pc != self._p_pc:
            # The host moved the PC: the longword fetched last may not be this code's.
            self._fl0 = self._fl1 = -1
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
                self._exception(VECTOR_ADDRESS_ERROR, self.pc, -1, "address_error")
                self._p_pc = self.pc
                return self.clock - start
            if self._dma_address_error:
                # As the pipeline level (_core.py): HM 4.1, 4.3.2, 14.3.2.
                self._dma_address_error = False
                self.sleeping = False
                self._exception(VECTOR_DMA_ADDRESS_ERROR, self.pc, -1, "address_error")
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
            pc = self.pc
            if pc & 1 or pc >= 0xFFFFFE00:
                # HM table 4.6, 4.3.2: nothing executed; the saved PC is that address.
                self._exception(VECTOR_ADDRESS_ERROR, pc, -1, "address_error")
                self._p_pc = self.pc
                return self.clock - start
            t0 = self.clock
            op = self._fetch_instruction(pc)
            self.pc = pc + 2
            plan = self._plans[op]
            self._p_ma_left = len(plan.mas)
            self._table[op](self, op)
            states = self._states[op]
            kind = plan.kind
            if kind == KIND_COND:
                if self.pc != pc + 2:
                    states += 2  # BT/BF taken: 3 states (PM table A.50)
            elif kind == KIND_COND_DELAYED and self.delay_target >= 0:
                states += 1  # BT/S, BF/S taken: 2 states (PM table A.50)
            self._retire_instruction(states, t0)
            self._no_interrupt = self._blocks_interrupt[op]
            if self.sleeping and self.power.sbycr & 0x80:
                self._enter_standby()  # as the pipeline level (_core.py)
        else:
            # The delay slot (HM 4.6.1: no interrupt or address error between it and its
            # branch).
            pc = self.pc
            t0 = self.clock
            op = self._fetch_instruction(pc)
            self.delay_target = -1
            if self._slot_illegal[op]:
                # HM 4.5.3: decoded in the slot; the saved PC is the branch target.
                self._exception(VECTOR_SLOT_ILLEGAL, target, -1, "illegal")
                self._p_pc = self.pc
                return self.clock - start
            self.pc = target
            plan = self._plans[op]
            self._p_ma_left = len(plan.mas)
            self._table[op](self, op)
            self._retire_instruction(self._states[op], t0)
            self._no_interrupt = self._blocks_interrupt[op]
        self._p_pc = self.pc
        return self.clock - start

    def _fetch_instruction(self, pc: int) -> int:
        """The opcode at ``pc``: from the longword fetched last, or one longword fetch now
        (through the cache and the bus, PM 7.4.2: fetches are longwords), whose states
        beyond one the instruction pays."""
        line = pc & 0xFFFFFFFC
        if line == self._fl0:
            value = self._fv0
        else:
            before = self.clock
            value = self._read_fetch(line)
            took = self.clock - before
            if took > 1:
                self._i_extra += took - 1
            self._fl1, self._fv1 = self._fl0, self._fv0
            self._fl0, self._fv0 = line, value
        return (value & 0xFFFF) if pc & 2 else (value >> 16)

    def _ma_next_instruction(self) -> None:
        """``_ma_next`` at the instruction level: close the open access, open the next."""
        if self._i_open >= 0:
            took = self.clock - self._i_open
            if took > 1:
                self._i_extra += took - 1
        self._i_open = self.clock
        self._p_ma_left -= 1

    def _retire_instruction(self, states: int, t0: int) -> None:
        """The instruction ends at ``t0`` + its states + its accesses' extra states, or
        where its last access left the clock if that is later."""
        self._p_ma_left = 0
        if self._i_open >= 0:
            took = self.clock - self._i_open
            if took > 1:
                self._i_extra += took - 1
            self._i_open = -1
        end = t0 + states + self._i_extra
        self._i_extra = 0
        if end > self.clock:
            self.clock = end

    def _exception_instruction(
        self, vector: int, saved_pc: int, level: int, sequence: str, external: int = -1
    ) -> None:
        """``_exception`` at the instruction level: the two pushes and the vector read
        (``_enter``) at the clock reached, then the sequence's states (PM figures
        7.95-7.97). The handler's first fetch is its own instruction's."""
        plan: Plan = self._exception_plans[sequence]
        t0 = self.clock
        self._p_ma_left = len(plan.mas)
        self._enter(vector, saved_pc, level, external)
        self._retire_instruction(self._exception_states[sequence], t0)
        self._fl0 = self._fl1 = -1


__all__ = ["InstructionMixin"]
