<!-- SPDX-License-Identifier: MIT -->
# Tried and not kept

Changes that were built, measured and left out, with the numbers, so that nobody tries them again
without a new reason.

## Two additions to the middle level (2026-12-24)

[middle-level.md](middle-level.md) has the level and the test. Both follow the manual; the reason
against them is that together they bring nothing on discs and cost time. The two were only judged
together there. Provisional (the coordinator's decision, 2026-12-24).

1. **The fetch dropped after a taken `BT`, `BF`, `BT/S`, `BF/S`** (PM 7.7.5, figures 7.78 and 7.80).
   For it: `CLRMAC`, `BF` with the cache off and 3 waits takes the pipeline's 24 states (18 without);
   five blocks in one cache set, each with a taken `BT` at a line's last word, 117.6 states against the
   pipeline's 117.3 (102.6 without). Against it: with one-state memory the mean error over 150 random
   loops rose from 2.8 to 3.1 %, while with slow memory it fell from 7.0 to 3.6 %.
2. **An exception's accesses in PM figure 7.95's slots** (pushes in 2 and 3, the vector in 5, counted
   from the first EX). An interrupt cost 16.39 states on the mean, 16.56 without, the pipeline 16.38.
   A constant of 2 states taken off the entry was wrong (14.56): it fitted a measurement that began at
   the push.

| Both together | without | with |
| --- | --- | --- |
| pictures not equal to the pipeline's, 40 discs, 800 pictures | 264 | 261 |
| discs nearer to it with them, further from it | | 12, 13 |
| CPU time above the instruction level, six scenes | 2.8 to 5.5 % | 4.3 to 7.4 % |

These numbers are of the core before the read cycles (`c34d20e`) and its trap fix, by scratch
prototypes. A reason to try again: a game whose hot code misses the cache around taken branches.
