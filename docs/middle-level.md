<!-- SPDX-License-Identifier: MIT -->
# The middle timing level

`SH7604(..., timing="middle")` (2026-12-24, `src/sh2_python/middle.py`): the instruction level,
and three values that one instruction leaves the next. The default stays `"pipeline"`, the
specification of the chip's timing. **Middle is a better instruction level. It is not the
pipeline level, and no text may call it equal to it.**

**Why.** The Saturn boards run at the instruction level, where code that loads and stores is too
fast. *Loaded* (USA) hangs there. OBSERVED on saturn-python and scratch builds of saturn-rust-fast:
its slave CPU takes one interrupt for ever, because the master's write that raises it comes before
the slave has left V-blank, and its LOADING never ends. The master spaces that sequence with loops
of 3,000 turns that load and store (read in scratch), and at the instruction level the sequence
is 17 to 19 microseconds too short. At `"middle"` and `"pipeline"` its demo comes. That the loops are the whole cause is our reading, not a proof.
`"pipeline"` costs 34 to 87 % more CPU time in saturn-rust-fast.

**Evidence.** OBSERVED against our own pipeline level; and the loops that judge that level run
here too: 67 of the 68 MEASURED on one CPS-3 lie in the measured spread, with the same one
outside, and 32xspd's loop takes the 11 states MEASURED on a 32X (`tests/test_middle.py`). Nothing
else about hardware is claimed.

## What it carries, and what it cannot

| Stall (PM section 7) | Carried | Program | pipeline / middle / instruction, states |
| --- | --- | --- | --- |
| Load-use split (7.5) | yes | random loops in the cache | equal / equal / most differ |
| Access and longword fetch in one slot (7.4) | yes, for one-state fetches | the same | the same |
| Multiplier busy (7.7.2) | yes | the same | the same |
| `TRAPA` in cached code | yes | the same | the same |
| Fetch of several states under other slots (7.2.3) | no | two `TAS.B`, cache off, 3 waits | 34 / 29 / 27 |
| Words fetched ahead and held (7.4.2) | no | two `STS.L` with `ADD`, cache off, one-state memory | 10 / 12 / 9 |
| Fetch dropped after a taken branch (7.7.5) | no | `CLRMAC`, `BF`, cache off, 3 waits | 24 / 18 / 17 |
| The same, as a line fill | no | a taken `BT` at a line's last word | only the pipeline fills the next line |
| An exception's accesses in their own slots (7.7.7) | no | PC push to the handler's first store | 7 / 9 / 8 |
| A store over a word 2 or 3 instructions ahead | no | `MOV.W`, then `NOP`s | the pipeline runs the old word, the others the new one |

The cache-off rows are with `read_cycles=False` (the manual's one-state memory). Each row is a test.

**Random loops** (2 to 7 pieces of every kind, `TRAPA` among them; a scratch run, seed 7, 300 loops
a case, `read_cycles` on): none differs from the pipeline with fast or with slow data, cached or
through the cache-through mirror; the instruction level differs in 203 to 235. With the cache **off**
(seed 21, 100 loops, no `TRAPA`): middle differs in 72 with one-state memory and 88 with slow memory,
mean error 4.4 % and 8.0 % (instruction 80 and 89, 8.4 % and 10.0 %). It grows with the fetch's
waits: an independent review (2026-12-24) found a mean of 14 to 16 % with 7 waits on the fetch and none on
data. One loop there: `BF` to the next line, `ADD`, `DT`, `BF`: 39 pipeline, 23 middle, 23 instruction.

Earlier notes give `TRAPA` as a difference of one state. That was the pipeline's own fault, corrected
in `d95d35b` (a trap's third fetch in a slot already over).

**Where it can matter:** code outside the cache or through the mirror; two CPUs, or a CPU and a
counter, that meet within a few states; interrupts by the million. In ten Saturn scenes of 300 frames
nine ran no instruction from outside the cache, the tenth 1.0 % (master) and 0.5 % (slave).

## The carried values

They live in the pipeline's fields, so `ChipState.pipeline` holds them: `_p_mm_end`, `_p_lu_dest`,
`_p_lu_slot` (here 0 or 1). They are part of what makes two chips, or two turns of a loop, the same:
a transcription that recognises a repeated loop state must compare them (the multiplier's end as
states left). Leaving them out changes a Saturn's bus trace and hardly ever a picture, so the check is
a bus trace, loops skipped against loops run, with that fault put in.

`ChipState.timing` names the level (layout 4). `restore_state()` refuses a state with something in
flight from another level (`ValueError`).

## Discs (scratch saturn-rust-fast `eef0c09` with a prototype, 2026-12-24)

Forty discs, fixed before the runs (saturn-python's page has the rule), 18,000 frames, 20 pictures each:

| Against `"pipeline"` | instruction | middle | middle with both additions |
| --- | --- | --- | --- |
| pictures that differ, of 800 | 608 | 264 | 261 |
| discs with every picture equal, of 40 | 0 | 3 | 4 |

No disc is further from the pipeline at middle than at instruction. Loaded runs at middle, 7 of its 20
pictures not equal (17 at instruction, where it hangs): the same scenes a little shifted. The
prototype ran on the core before the read cycles.

Cost in saturn-rust-fast's prototype, CPU time above instruction, minima of five alternating rounds:

| Scene | middle | with both additions | pipeline |
| --- | --- | --- | --- |
| Virtua Fighter 2 | 5.3 % | 7.4 % | 34.0 % |
| Sega Rally | 3.9 % | 4.3 % | 42.7 % |
| Panzer Dragoon | 5.5 % | 7.0 % | 87.1 % |
| Albert Odyssey, village | 2.8 % | 4.3 % | 66.9 % |
| NiGHTS | 4.5 % | 4.6 % | 60.4 % |
| Virtua Fighter Remix | 5.1 % | 6.1 % | 73.9 % |

The two additions are in [not-kept.md](not-kept.md).
