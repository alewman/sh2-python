# SPDX-License-Identifier: MIT
"""Save states that load into a fresh chip and continue identically, and DMA address errors.

The methodology's save-state gate: save at step N, load the state into a **new**
:class:`SH7604` on the same memory, run M more steps, and compare every bus cycle (address,
width, kind, the state it starts at), every step's states and the final ``ChipState``
with a run that was never interrupted. Restoring into the same chip (tests/test_cpu.py)
cannot see what ``ChipState`` leaves out, because the chip keeps it (sh2-rust's request
R1: the cache's lines, the SDRAM banks, the refresh). DMA address errors are sh2-rust's
request R2 (HM 4.3, 9.2.7, 9.3.8).
"""

import dataclasses
import itertools
import random

import pytest
from conftest import make

from benchmarks import harness_speed
from sh2_python import SH7604
from sh2_python.bus import FETCH
from sh2_python.harness import Harness

BCR1, BCR2, WCR, MCR = 0xFFFFFFE0, 0xFFFFFFE4, 0xFFFFFFE8, 0xFFFFFFEC
RTCSR, RTCOR = 0xFFFFFFF0, 0xFFFFFFF8
CCR = 0xFFFFFE92
SAR0, DAR0, TCR0, CHCR0 = 0xFFFFFF80, 0xFFFFFF84, 0xFFFFFF88, 0xFFFFFF8C
SAR1, DAR1, TCR1, CHCR1 = 0xFFFFFF90, 0xFFFFFF94, 0xFFFFFF98, 0xFFFFFF9C
DMAOR = 0xFFFFFFB0
LOOP_END = 0x11A  # harness_speed's BRA $: the runs below jump back to its start


def _setup(chip, *, cache, bus, modules):
    if bus == "32x":
        # The 32X's boot ROMs' BSC (tests/test_sdram.py): CS3 SDRAM, 16-bit areas, CAS
        # latency 2, bank active, refresh every 89 counts of CKIO / 4.
        for address, value in ((BCR1, 0x0001), (BCR2, 0x00A8), (WCR, 0x0055), (MCR, 0x0AB8)):
            chip._write(address, 32, 0xA55A0000 | value)
        chip._write(RTCOR, 32, 0xA55A0059)
        chip._write(RTCSR, 32, 0xA55A0008)
    else:
        chip._write(WCR, 32, 0xA55A0000)  # no waits
    if modules:
        chip._write(0xFFFFFE12, 8, 0x00)  # FRT: OCRA through TEMP, H'0040, with CCLRA
        chip._write(0xFFFFFE14, 8, 0x00)
        chip._write(0xFFFFFE15, 8, 0x40)
        chip._write(0xFFFFFE11, 8, 0x01)
        chip._write(0xFFFFFE80, 16, 0xA520)  # WDT: interval timer, TME, phi / 2
        # DMA channel 0: auto request, cycle steal, longwords H'06001000 -> H'06003000.
        chip._write(SAR0, 32, 0x06001000)
        chip._write(DAR0, 32, 0x06003000)
        chip._write(TCR0, 32, 0x4000)
        chip._write(CHCR0, 32, 0x5A01)
        chip._write(DMAOR, 32, 1)
    if cache:
        chip._write(CCR, 8, 0x01)


def _new(cache, bus, modules):
    options = {"area0_width": 16} if bus == "32x" else {}
    harness = Harness(harness_speed.program(), **options)
    harness.chip.reset()
    _setup(harness.chip, cache=cache, bus=bus, modules=modules)
    return harness


def _traced(harness):
    """Log every callback of ``harness``'s chip (with the state it starts at)."""
    chip, log = harness.chip, []
    read, write = harness.read, harness.write

    def traced_read(address, width, kind):
        log.append(("r", address, width, kind, chip.clock))
        return read(address, width, kind)

    def traced_write(address, width, value, kind):
        log.append(("w", address, width, value, kind, chip.clock))
        write(address, width, value, kind)

    chip.read, chip.write = traced_read, traced_write
    return log


def _run(chip, steps):
    out = []
    for _ in range(steps):
        if chip.pc == LOOP_END:
            chip.pc = 0x100
        out.append(chip.step())
    return out


#: Attributes that only live inside one access or one callback (set before they are
#: read): the MA being closed (pipeline.py ``_ma_next``/``_ma_close``) and the states of
#: the SDRAM callback last made (``cycle_states``, a callback's own, bsc.py docstring), and the
#: width of the access a callback belongs to.
_SCRATCH = {"_p_ma_t0", "_p_ma_is_mul", "access_width", "cycle_states", "_cycle_states"}


def _attributes(obj, path, out):
    names = set(getattr(obj, "__dict__", {}))
    for klass in type(obj).__mro__:
        names |= set(getattr(klass, "__slots__", ()))
    for name in sorted(names - _SCRATCH):
        value = getattr(obj, name, None)
        if name == "chip" or (callable(value) and not hasattr(value, "NAME")):
            continue
        if hasattr(value, "NAME") or type(value).__name__ == "Channel":
            _attributes(value, f"{path}.{name}", out)
        elif isinstance(value, tuple) and value and type(value[0]).__name__ == "Channel":
            for i, channel in enumerate(value):
                _attributes(channel, f"{path}.{name}[{i}]", out)
        elif isinstance(value, (int, bool, list, dict, bytes, bytearray, type(None))):
            out[f"{path}.{name}"] = bytes(value) if isinstance(value, bytearray) else value


def _everything(chip):
    out = {}
    _attributes(chip, "chip", out)
    for module in chip.modules:
        _attributes(module, module.NAME, out)
    out.pop("chip._onchip", None)  # the address -> module map: the same modules
    return out


CASES = [
    ("cache-off", False, "plain", False),
    ("cache-on", True, "plain", False),
    ("32x-cache-off", False, "32x", False),
    ("32x-cache-on", True, "32x", False),
    ("32x-cache-on-modules", True, "32x", True),
    ("modules", False, "plain", True),
]


@pytest.mark.parametrize(
    ("cache", "bus", "modules"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_a_state_loaded_into_a_fresh_chip_continues_identically(cache, bus, modules):
    # Save at N, restore into a new chip on a copy of the memory, run M more; the
    # uninterrupted run is the judge.
    first, second = 1000, 400
    original = _new(cache, bus, modules)
    _run(original.chip, first)
    saved = original.chip.capture_state()
    fresh = Harness(harness_speed.program(), **({"area0_width": 16} if bus == "32x" else {}))
    fresh.low[:], fresh.high[:] = original.low, original.high
    fresh.chip.restore_state(saved)
    assert _everything(fresh.chip) == _everything(original.chip)
    log_a, log_b = _traced(original), _traced(fresh)
    assert _run(fresh.chip, second) == _run(original.chip, second)
    assert log_b == log_a
    assert log_a or (cache and not modules)  # the cached loop runs from its lines alone
    assert fresh.chip.capture_state() == original.chip.capture_state()
    assert fresh.high == original.high


@pytest.mark.parametrize("cache", [False, True], ids=["cache-off", "cache-on"])
def test_a_refresh_request_due_at_the_step_boundary_is_in_the_state(cache):
    # A refresh request that fell due by the end of a step (``refresh_at <= clock``) is
    # made at the next step's start (``_service_events``). The registers alone give the
    # next match after it (``_schedule_refresh``), so the state must carry ``refresh_at``
    # (OBSERVED: saturn-rust's Virtua Fighter 2 round trip at frame 3,900, the master's
    # request falling at the frame's last step end, 2026-12-17).
    original = _new(cache, "32x", False)
    if not cache:
        # The loop is periodic: at 89 counts none of its steps ends on a request (one did
        # until the reads had their extra state, 2026-12-24); at 91 one does.
        original.chip._write(RTCOR, 32, 0xA55A005B)
    for _ in range(20000):
        _run(original.chip, 1)
        if original.chip.bsc.refresh_at <= original.chip.clock:
            break
    assert original.chip.bsc.refresh_at <= original.chip.clock
    saved = original.chip.capture_state()
    fresh = Harness(harness_speed.program(), area0_width=16)
    fresh.low[:], fresh.high[:] = original.low, original.high
    fresh.chip.restore_state(saved)
    assert fresh.chip.bsc.refresh_at == original.chip.bsc.refresh_at
    assert _everything(fresh.chip) == _everything(original.chip)
    log_a, log_b = _traced(original), _traced(fresh)
    assert _run(fresh.chip, 400) == _run(original.chip, 400)
    assert log_b == log_a
    assert fresh.chip.capture_state() == original.chip.capture_state()


def test_the_cache_contents_are_in_the_state():
    # sh2-rust R1's repro: with the cache on, 200 steps took 267 states continuously and
    # 295 after a fresh-chip restore (every hit missed).
    original = _new(True, "plain", False)
    _run(original.chip, 1000)
    saved = original.chip.capture_state()
    assert len(saved.internal["cache"]) == 4096 + 256 + 256 + 64
    fresh = Harness(harness_speed.program())
    fresh.low[:], fresh.high[:] = original.low, original.high
    fresh.chip.restore_state(saved)
    assert sum(_run(fresh.chip, 200)) == sum(_run(original.chip, 200)) == 267


def test_a_state_built_by_hand_keeps_what_the_chip_holds():
    # No ``internal`` (a state built by hand): the cache keeps its lines.
    original = _new(True, "plain", False)
    _run(original.chip, 1000)
    saved = original.chip.capture_state()
    lines = list(original.chip.cache.valid)
    original.chip.restore_state(type(saved)(r=saved.r, pc=saved.pc, clock=saved.clock))
    assert original.chip.cache.valid == lines


@pytest.mark.parametrize(
    "stale", ["buffered write", "purge behind it", "multiplier", "refresh", "bank"]
)
def test_a_state_built_by_hand_drops_the_clocks_of_what_was_in_flight(stale):
    # A state without ``pipeline`` and ``internal`` says nothing was in flight. Until
    # 2026-12-24 the chip kept the ends of its own last accesses, and a state from an
    # earlier clock then waited for them.
    chip = _new(False, "32x", False).chip
    late = 1_000_000
    early = type(chip.state)(pc=0x100, clock=5000, modules=chip.state.modules)
    if stale == "buffered write":
        chip._wb_end = late
    elif stale == "purge behind it":
        chip._ccr_at, chip._ccr_value = late, 0x11
    elif stale == "multiplier":
        chip._p_mm_end = late
    elif stale == "refresh":
        chip._refresh_end, chip._bsc_due = late, 0
    else:
        chip.bsc._ready[3][:] = chip.bsc._pre_ok[3][:] = [late, late]
    chip.restore_state(early)
    assert chip._ccr_at == 0
    chip._read(0x26000000, 32)
    chip.R[1] = 0x06000000
    for _ in range(8):  # harness_speed's program; it multiplies
        chip.step()
    assert chip._p_mm_end < late and chip.clock < 6000


# -- DMA address errors (HM table 4.6, 9.2.7, 9.3.8; sh2-rust R2) ---------------------------------


def _dma_chip(sar, dar, tcr, chcr, *, sar1=None):
    vectors = {}

    def read(address, width, kind):
        return vectors.get(address, 0)

    log = []

    def write(address, width, value, kind):
        log.append((address, width, value, kind))

    chip = SH7604(read, write)
    chip.pc = 0x06000000
    chip.R[15] = 0x06008000
    vectors[0x28] = 0x06000400  # vector 10, VBR = 0
    chip._write(SAR0, 32, sar)
    chip._write(DAR0, 32, dar)
    chip._write(TCR0, 32, tcr)
    chip._write(CHCR0, 32, chcr)
    if sar1 is not None:
        chip._write(SAR1, 32, sar1)
        chip._write(DAR1, 32, 0x06001100)
        chip._write(TCR1, 32, 4)
        chip._write(CHCR1, 32, 0x5A01)
    chip._write(DMAOR, 32, 1)
    return chip, log


def test_an_unaligned_longword_from_the_data_array_is_a_dma_address_error():
    # R2's repro raised IndexError from step(). The transfer ends (it was the last, so
    # TE = 1), DMAOR.AE is set, and the CPU takes vector 10 with the next PC saved.
    chip, log = _dma_chip(0xC0000FFE, 0x06001000, 1, 0x0A01)
    chip.step()
    assert chip.dmac.dmaor == 0x5  # AE, DME
    channel = chip.dmac.channels[0]
    assert channel.chcr & 2 and channel.tcr == 0
    assert channel.sar == 0xC0000FFE and channel.dar == 0x06001000  # SM = DM = fixed
    assert chip.pc == 0x06000400
    # HYPOTHESIS: the faulting read makes no cycle and gives 0 to the write.
    assert log[0] == (0x06001000, 32, 0, log[0][3])
    assert log[1:] == [
        (0x06007FFC, 32, chip.capture_state().sr, log[1][3]),
        (0x06007FF8, 32, 0x06000000, log[2][3]),
    ]  # the exception's pushes: SR, then the saved PC (HM 4.3.2)


def test_a_dma_address_error_stops_both_channels_and_counts_its_transfer():
    # Burst, four longwords from a misaligned source: one transfer, then the halt (HM
    # 9.3.8): SAR, DAR and TCR updated by it, TE = 0 (not the last), channel 1 stopped.
    chip, log = _dma_chip(0x06001002, 0x06001200, 4, 0x5A11, sar1=0x06001000)
    chip.step()
    ch0, ch1 = chip.dmac.channels
    assert (ch0.sar, ch0.dar, ch0.tcr, ch0.chcr & 2) == (0x06001006, 0x06001204, 3, 0)
    assert ch1.tcr == 4 and not ch1.chcr & 2  # never started
    assert chip.dmac.dmaor & 4 and not chip.dmac.active
    assert log[0][:3] == (0x06001200, 32, 0)
    assert chip.pc == 0x06000400


def test_a_word_at_3_mod_4_in_a_longword_module_and_a_misaligned_destination():
    # R2's second path (LongwordModule.read's negative shift) is an odd word address:
    # an address error, no access. A misaligned destination is not written either.
    chip, log = _dma_chip(0xFFFFFF03, 0x06001000, 1, 0x0601)  # word, auto request
    chip.step()
    assert chip.dmac.dmaor & 4 and chip.pc == 0x06000400
    chip, log = _dma_chip(0x06001000, 0x06001002, 1, 0x0A01)
    chip.step()
    assert chip.dmac.dmaor & 4 and all(entry[0] != 0x06001002 for entry in log)


@pytest.mark.parametrize(
    ("tcr", "units", "written"), [(4, 1, 4), (8, 2, 8), (1, 1, 1), (6, 2, 6), (0x49E, 296, 0x49E)]
)
def test_a_16_byte_count_not_a_multiple_of_4_ends_inside_the_unit(tcr, units, written):
    """U25 (Saturn decision 7-42, provisional): each long word of a 16-byte unit takes 1
    off TCR and the transfer ends at 0, the rest of the unit unwritten (HM figure 9.2;
    Mednafen 1.32.1, with Ymir 0.4.3 writing the whole unit: a split). SAR steps 16 a unit
    read, DAR 4 a long word written. Fails on the rule before (4 a unit, tested at the
    unit's end: a count of 1, 6 or 49Eh steps over 0 and runs on)."""
    chip, log = _dma_chip(0x06010000, 0x06020000, tcr, 0x5E11)  # burst, 16-byte, +/+
    chip.step()
    channel = chip.dmac.channels[0]
    assert channel.tcr == 0 and channel.chcr & 2
    assert channel.sar == 0x06010000 + 16 * units
    assert channel.dar == 0x06020000 + 4 * written
    assert [entry[0] for entry in log if entry[0] >= 0x06020000] == [
        0x06020000 + 4 * i for i in range(written)
    ]


def test_ae_blocks_transfers_until_read_as_1_and_written_0():
    chip, _ = _dma_chip(0x06001002, 0x06001200, 4, 0x5A01)
    chip.step()
    chip._write(DMAOR, 32, 1)  # not read yet: AE stays
    assert chip.dmac.dmaor & 4 and not chip.dmac.active
    assert chip._read(DMAOR, 32) & 4
    chip._write(DMAOR, 32, 1)
    assert not chip.dmac.dmaor & 4 and chip.dmac.active  # DE still 1: it restarts


@pytest.mark.parametrize("timing", ["pipeline", "instruction"])
@pytest.mark.parametrize("edge", ["with a transfer running", "with the DMAC idle"])
def test_an_nmi_sets_nmif_and_stops_the_dmac(edge, timing):
    """HM 9.2.7, 9.3.8, 9.5 note 3: NMIF set by an NMI, the DMAC running or not; no channel
    transfers until it is read as 1 and written 0; SAR, DAR and TCR stand where the last
    transfer left them. OBSERVED for the idle case on Mednafen 1.32.1 (Ymir 0.4.3 leaves
    NMIF 0). Fails before 2026-12-23: NMIF was never set."""
    ram = {}

    def read(address, width, kind):
        if address == 0x2C:
            return 0x06000400  # vector 11
        return 0x00090009 & ((1 << width) - 1)  # NOP

    def write(address, width, value, kind):
        ram[address] = value

    chip = SH7604(read, write, timing=timing)
    chip.pc = 0x06000100
    chip.R[15] = 0x06008000
    if edge == "with the DMAC idle":
        chip.nmi = 0
        chip.step()
        assert chip.dmac.dmaor == 2
    for address, value in ((SAR0, 0x06001000), (DAR0, 0x06001200), (TCR0, 4), (DMAOR, 1)):
        chip._write(address, 32, value)
    chip._write(CHCR0, 32, 0x5A01)  # longwords, auto-request, cycle steal
    if edge == "with a transfer running":
        chip.step()
        assert chip._read(TCR0, 32) == 3
        chip.nmi = 0
    for _ in range(10):
        chip.step()
    left = 3 if edge == "with a transfer running" else 4
    assert chip._read(TCR0, 32) == left  # none after the NMI
    chip._write(DMAOR, 32, 1)  # NMIF not read as 1 yet: kept
    chip.step()
    assert chip._read(TCR0, 32) == left
    assert chip._read(DMAOR, 32) == 3
    chip._write(DMAOR, 32, 1)
    for _ in range(6):
        chip.step()
    assert chip._read(TCR0, 32) == 0 and chip._read(CHCR0, 32) & 2


def test_the_nmi_that_ends_standby_leaves_nmif_0():
    """HM table 14.3: DMAOR is initialized in standby (U16; HYPOTHESIS for the edge that
    ends it)."""
    chip = SH7604(lambda a, w, k: 0x001B001B & ((1 << w) - 1), lambda *a: None)  # SLEEP
    chip.pc = 0x06000100
    chip.R[15] = 0x06008000
    chip._write(DMAOR, 32, 1)
    chip._write(0xFFFFFE91, 8, 0x80)  # SBYCR.SBY
    chip.step()
    assert chip.sleeping
    chip.nmi = 0
    chip.step()
    assert not chip.sleeping and chip.dmac.dmaor == 0


def test_a_dma_address_error_waits_for_the_delay_slot_and_ends_sleep():
    # HM 4.6.1: no address error between a delayed branch and its slot.
    h = make([0xA002, 0x0009, 0x0009, 0x0009, 0x0009])  # BRA +4; NOP (slot)
    chip = h.chip
    h.load(0x28, (0x06000100).to_bytes(4, "big"))
    chip.step()  # the BRA: its slot runs next
    for address, value in ((SAR0, 0x06001002), (DAR0, 0x06001200), (TCR0, 2), (CHCR0, 0x5A01)):
        chip._write(address, 32, value)
    chip._write(DMAOR, 32, 1)
    chip.step()  # the transfer faults; the slot still runs
    assert chip.dmac.dmaor & 4 and chip.pc == 0x06000008
    chip.step()
    assert chip.pc == 0x06000100 and chip.R[15] == 0x06008000 - 8
    assert int.from_bytes(h.high[0x7FFC - 4 : 0x7FFC], "big") == 0x06000008  # saved PC
    # SLEEP (HM 14.3.2): a DMA address error ends it.
    h = make([0x001B, 0x0009])  # SLEEP
    chip = h.chip
    h.load(0x28, (0x06000100).to_bytes(4, "big"))
    chip.step()
    chip.step()
    assert chip.sleeping
    for address, value in ((SAR0, 0x06001002), (DAR0, 0x06001200), (TCR0, 2), (CHCR0, 0x5A01)):
        chip._write(address, 32, value)
    chip._write(DMAOR, 32, 1)
    chip.step()
    assert not chip.sleeping and chip.pc == 0x06000100


def test_a_pending_dma_address_error_is_in_the_state():
    chip, _ = _dma_chip(0x06001002, 0x06001200, 4, 0x5A01)
    chip._write(0xFFFFFFE8, 32, 0xA55A0000)
    chip.delay_target = 0x06000010  # as if the next step were a delay slot
    chip._pipeline_restart()
    chip.step()
    saved = chip.capture_state()
    assert saved.dma_address_error
    other, _ = _dma_chip(0, 0, 0, 0)
    other.restore_state(saved)
    assert other._dma_address_error


# -- a state of another layout ----------------------------------------------------------


def _unversioned(state):
    """``state`` as a pickle from before ``ChipState.version`` loads: the slot is unset."""
    old = object.__new__(type(state))
    for item in dataclasses.fields(state):
        if item.name != "version":
            object.__setattr__(old, item.name, getattr(state, item.name))
    return old


@pytest.mark.parametrize("age", ["another number", "no number"])
def test_a_state_of_another_layout_is_refused_before_anything_is_written(age):
    """What ``internal`` holds has no names, so a state from before the watchdog's two read
    latches (2026-12-23) cannot be read. Fails before ``version``: the registers and every
    module were written, then the watchdog's one value did not unpack."""
    original = _new(True, "32x", True)
    _run(original.chip, 1000)
    saved = original.chip.capture_state()
    internal = {**saved.internal, "wdt": saved.internal["wdt"][:1]}
    old = dataclasses.replace(saved, internal=internal)
    old = _unversioned(old) if age == "no number" else dataclasses.replace(old, version=1)
    fresh = _new(True, "32x", True)
    before = fresh.chip.capture_state()
    with pytest.raises(ValueError, match="layout 1, this core reads 3"):
        fresh.chip.restore_state(old)
    assert fresh.chip.capture_state() == before != saved


# -- the per-step capture (the debugger's and the trace's) ----------------------------------------


def test_the_per_step_capture_is_the_save_state_without_internal():
    original = _new(True, "32x", True)
    _run(original.chip, 1000)
    full = original.chip.capture_state()
    light = original.chip.capture_state(internal=False)
    assert light.internal == {} and full.internal["cache"] and full.internal["bsc"]
    assert light == dataclasses.replace(full, internal={})
    assert original.chip.state == full  # ``chip.state`` is the save state


def test_the_save_state_still_round_trips_the_cache():
    # The full capture after a fresh-chip load equals the one saved, cache lines included,
    # and the light capture would not carry them (a fresh chip's lines are invalid).
    original = _new(True, "plain", False)
    _run(original.chip, 1000)
    saved = original.chip.capture_state()
    fresh = Harness(harness_speed.program())
    fresh.low[:], fresh.high[:] = original.low, original.high
    fresh.chip.restore_state(saved)
    assert fresh.chip.capture_state() == saved
    assert fresh.chip.cache.valid == original.chip.cache.valid
    assert sum(_run(fresh.chip, 200)) == sum(_run(original.chip, 200)) == 267
    blank = Harness(harness_speed.program())
    blank.chip.restore_state(original.chip.capture_state(internal=False))
    assert blank.chip.cache.valid != original.chip.cache.valid


# -- random programs across a save -----------------------------------------------------


def _random_word(rng):
    """An instruction: loads and stores mostly, with branches, multiplies, TRAPA and words
    that are no instruction (both exception sequences that fetch past themselves)."""
    n, m, low = rng.randrange(14) << 8, rng.randrange(14) << 4, rng.randrange(64)
    return rng.choice(
        (
            0x6002 | n | m,
            0x6000 | n | m,
            0x6006 | n | m,
            0x2002 | n | m,
            0x2001 | n | m,
            0x2006 | n | m,
            0x401B | n,
            0xD000 | n | low,
            0x000F | n | m,
            0x0007 | n | m,
            0xA000 | low,
            0x8900 | low,
            0x8F00 | low,
            0xC300 | low,
            0xFFFF,
            0x7004 | n,
        )
    )


def _random_chip(seed):
    """A chip on a board and a program drawn from ``seed``, and the board's log."""
    rng = random.Random(seed)
    words = [_random_word(rng) for _ in range(0x800)]
    waits = [rng.choice((0, 0, 1, 3)) for _ in range(8)]
    memory, log = {}, []
    options = {"mode": rng.choice(("master", "master", "slave"))}

    def attach(chip):
        def read(address, width, kind):
            log.append(("r", address, width, kind, chip.clock))
            chip.wait += waits[address >> 4 & 7]
            at = address & 0x1FFFFFFC
            if at < 0x400 and not kind & FETCH:
                value = 0x06000000 | at << 2  # the vector table: handlers in the program
            else:
                value = words[at >> 1 & 0x7FF] << 16 | words[(at >> 1 & 0x7FF) + 1]
            value = memory.get(at, value) >> (32 - width - 8 * (address & 3))
            return value & ((1 << width) - 1)

        def write(address, width, value, kind):
            log.append(("w", address, width, value, kind, chip.clock))
            chip.wait += waits[address >> 4 & 7]
            if width == 32 and address & 0x1FFFFFFF >= 0x07000000:
                memory[address & 0x1FFFFFFC] = value

        chip.read, chip.write = read, write
        return chip

    chip = attach(SH7604(lambda *a: 0, lambda *a: None, **options))
    for address, value in ((BCR1, rng.choice((0, 1))), (WCR, rng.getrandbits(16)), (MCR, 0x0AB8)):
        chip._write(address, 32, 0xA55A0000 | value)
    chip._write(CCR, 8, rng.choice((0x00, 0x01, 0x01, 0x09)))
    for n in range(16):
        chip.R[n] = rng.choice((0x04000000, 0x07000000, 0x27000000)) | rng.randrange(0x400) << 2
    chip.vbr, chip.pc = 0, 0x06000000 | rng.randrange(0x200) << 2
    return chip, log, lambda: attach(SH7604(lambda *a: 0, lambda *a: None, **options))


@pytest.mark.parametrize("seed", range(40))
def test_a_random_program_goes_on_the_same_from_a_state(seed):
    # The state's gate on programs nobody chose (a reader's fuzz, 2026-12-24, found what the
    # chosen one cannot: a fetch of TRAPA's left in a slot that was over, which came out 64
    # slots later in the chip that ran on and never in the one that took the state).
    steps, cut = 300, random.Random(seed ^ 0x5A5A).randrange(1, 200)
    runs = []
    for save in (False, True):
        chip, log, fresh = _random_chip(seed)
        for n in range(steps):
            if save and n == cut:
                saved = chip.capture_state()
                chip = fresh()
                chip.restore_state(saved)
            log.append(("s", chip.step(), chip.clock, chip.pc))
        runs.append((log, chip.capture_state()))
    assert runs[0] == runs[1]
    assert sum(entry[0] != "s" for entry in runs[0][0]) > 100


@pytest.mark.parametrize("word", [0xC320, 0xFFFF], ids=["TRAPA", "no instruction"])
def test_a_trap_fetches_the_third_instruction_in_its_own_slot(word):
    # PM figures 7.93 and 7.97: the third instruction's IF stands beside the first EX, before
    # the pushes. From the pipeline's first day until 2026-12-24 it was put in that slot after
    # the sequence had left it: missing here, and made at some later time out of nowhere.
    log = []

    def read(address, width, kind):
        log.append(("r", address))
        if address < 0x400:
            return 0x2000  # every vector
        return word << 16 | 0x0009 if address == 0x1000 else 0x00090009

    chip = SH7604(read, lambda address, *rest: log.append(("w", address)))
    chip.R[15], chip.pc = 0x4000, 0x1000
    chip._pipeline_restart()
    for _ in range(100):  # the trap at 4n, then the handler's NOPs
        chip.step()
    fetches = [entry[1] for entry in log if entry[0] == "r" and entry[1] >= 0x400]
    assert fetches[:4] == [0x1000, 0x1004, 0x2000, 0x2004]
    assert all(b - a == 4 for a, b in itertools.pairwise(fetches[2:]))
    assert log.index(("r", 0x1004)) < log.index(("w", 0x3FFC))
