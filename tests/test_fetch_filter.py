# SPDX-License-Identifier: MIT
"""Request S2: the fetch filter (docs/requests.md), asked for by cps3-python.

CPS-3's cartridge CPU decrypts instruction words by address between its cache and its
decoder (cps3-python docs/sh2-core.md). The core offers ``chip.fetch_filter(address,
longword) -> longword``: applied to every fetched instruction longword, after the cache,
the bus or the data array, with the full fetch address; never to data reads, vector reads
or DMAC cycles; no time of its own. These tests use a made-up address-dependent mask, not
the cartridge's cipher (that is the board's).
"""

import struct

import pytest
from conftest import STACK, make

from sh2_python import SH7604
from sh2_python.harness import Harness

M32 = 0xFFFFFFFF


def mask(address: int) -> int:
    """A test transform that depends on the longword's full address only."""
    return ((address * 0x9E3779B1) ^ (address >> 7) ^ 0x5A5AA5A5) & M32


def encrypt(words: list[int], at: int) -> bytes:
    """``words`` as stored for a filter that XORs ``mask(address)`` per longword."""
    if len(words) % 2:
        words = [*words, 0x0009]
    out = b""
    for i in range(0, len(words), 2):
        plain = (words[i] << 16) | words[i + 1]
        out += struct.pack(">I", plain ^ mask(at + 2 * i))
    return out


def xor_filter(seen: list[int] | None = None):
    def fetch_filter(address: int, value: int) -> int:
        if seen is not None:
            seen.append(address)
        return value ^ mask(address)

    return fetch_filter


ADD_PROGRAM = [0xE005, 0x7003, 0x7003, 0xAFFE, 0x0009]  # MOV #5,R0; ADD #3,R0 x2; BRA $; NOP


def encrypted_harness(at: int, *, timing: str = "pipeline", ccr: int = 0, seen=None):
    image = struct.pack(">II", at, STACK)
    h = Harness(image, timing=timing)
    h.load(at, encrypt(ADD_PROGRAM, at))
    h.chip.fetch_filter = xor_filter(seen)
    h.chip.reset()
    if ccr:
        h.chip.cache.write_ccr(ccr)
    return h


def steps(chip: SH7604, n: int) -> None:
    for _ in range(n):
        chip.step()


@pytest.mark.parametrize("timing", ["pipeline", "instruction"])
@pytest.mark.parametrize(("at", "ccr"), [(0x06000000, 0), (0x06000000, 0x01), (0x26000000, 0x01)])
def test_encrypted_code_runs_through_the_filter(timing, at, ccr):
    seen: list[int] = []
    h = encrypted_harness(at, timing=timing, ccr=ccr, seen=seen)
    steps(h.chip, 6)
    assert h.chip.R[0] == 11
    # The full fetch address, partition bits kept: cached and cache-through differ.
    assert seen and all(a & 0xE0000000 == at & 0xE0000000 for a in seen)
    assert all(a & 3 == 0 for a in seen)


def test_without_the_filter_the_same_bytes_do_not_run():
    h = encrypted_harness(0x06000000)
    h.chip.fetch_filter = None
    steps(h.chip, 3)
    assert h.chip.R[0] != 11


def test_vectors_and_data_reads_are_not_filtered():
    # Every fetch is XORed with a constant; the reset vectors (read through _read32) and
    # the data longword the program loads stay plain.
    key = 0xA5A5A5A5
    at = 0x06000000
    words = [0xD001, 0xAFFE, 0x0009, 0x0009]  # MOV.L @(4,PC),R0; BRA $; NOP; NOP
    stored = b"".join(struct.pack(">I", ((words[i] << 16) | words[i + 1]) ^ key) for i in (0, 2))
    h = Harness(struct.pack(">II", at, STACK))
    h.load(at, stored + struct.pack(">I", 0x12345678))
    h.chip.fetch_filter = lambda address, value: value ^ key
    h.chip.reset()
    assert h.chip.pc == at and h.chip.R[15] == STACK
    steps(h.chip, 2)
    assert h.chip.R[0] == 0x12345678


def test_code_in_the_cache_data_array_is_keyed_by_its_c0000000_address():
    # A plain launcher in area 3 jumps to H'C0000000, where the routine is stored
    # encrypted for its own data-array address (cps3-python, sh2-core.md: the cartridge's
    # data-array row). The filter decrypts only the data array here.
    launcher = [0xD101, 0x412B, 0x0009, 0x0009]  # MOV.L @(4,PC),R1; JMP @R1; NOP; pad
    h = make(launcher, data={0x06000008: struct.pack(">I", 0xC0000000)})
    routine = encrypt(ADD_PROGRAM, 0xC0000000)
    for offset in range(0, len(routine), 4):
        h.chip._write(0xC0000000 + offset, 32, int.from_bytes(routine[offset : offset + 4], "big"))
    seen: list[int] = []

    def data_array_only(address: int, value: int) -> int:
        if address >> 29 == 6:
            seen.append(address)
            return value ^ mask(address)
        return value

    h.chip.fetch_filter = data_array_only
    steps(h.chip, 8)
    assert h.chip.R[0] == 11
    assert seen and all(0xC0000000 <= a < 0xC0001000 for a in seen)
    # A data read of the same longword returns what is stored.
    assert h.chip._read(0xC0000000, 32) == int.from_bytes(routine[:4], "big")


@pytest.mark.parametrize("timing", ["pipeline", "instruction"])
@pytest.mark.parametrize("ccr", [0, 0x01])
def test_an_identity_filter_changes_no_cycle(timing, ccr):
    runs = []
    for fetch_filter in (None, lambda address, value: value):
        h = make(ADD_PROGRAM, timing=timing)
        if ccr:
            h.chip.cache.write_ccr(ccr)
        log = []
        original = h.chip.read
        chip = h.chip
        chip.read = lambda a, w, k, original=original, log=log, chip=chip: (
            log.append((a, w, k, chip.clock)) or original(a, w, k)
        )
        h.chip.fetch_filter = fetch_filter
        steps(h.chip, 6)
        runs.append((log, h.chip.clock, list(h.chip.R), h.chip.pc))
    assert runs[0] == runs[1]


def test_the_filter_is_not_in_a_save_state():
    h = encrypted_harness(0x06000000)
    steps(h.chip, 2)
    state = h.chip.capture_state()
    fresh = Harness(b"").chip
    fresh.restore_state(state)
    assert fresh.fetch_filter is None


def test_constructor_takes_the_filter_and_checks_it():
    chip = SH7604(lambda a, w, k: 0, lambda a, w, v, k: None, fetch_filter=lambda a, v: v)
    assert callable(chip.fetch_filter)
    with pytest.raises(TypeError):
        SH7604(lambda a, w, k: 0, lambda a, w, v, k: None, fetch_filter=3)
