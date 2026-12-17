"""Pairing algorithm.

Everyone is placed in one random loop (A gives to B, B to C, ... last gives to A).
A single loop guarantees:
  * nobody draws themselves,
  * no two people simply swap (A->B and B->A) once there are 3 or more players,
  * no small closed groups, so the whole company is mixed together.

Shuffling the list and linking neighbours produces a uniformly random single loop,
equivalent to Sattolo's algorithm. Exclusions are handled by rejection sampling.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Sequence

MIN_PARTICIPANTS = 3


class DrawError(ValueError):
    """Raised when a valid set of pairs cannot be produced."""


def generate_pairs(
    participant_ids: Sequence[int],
    exclusions: Iterable[tuple[int, int]] = (),
    *,
    rng: random.Random | None = None,
    max_attempts: int = 20_000,
) -> dict[int, int]:
    """Return a mapping of giver id to receiver id forming a single loop."""
    ids = list(dict.fromkeys(participant_ids))
    if len(ids) != len(participant_ids):
        raise DrawError("Participant list contains duplicates.")
    if len(ids) < MIN_PARTICIPANTS:
        raise DrawError(f"At least {MIN_PARTICIPANTS} participants are needed for a fair draw.")

    blocked = {frozenset(pair) for pair in exclusions}
    rng = rng or random.SystemRandom()
    n = len(ids)

    for _ in range(max_attempts):
        order = ids[:]
        rng.shuffle(order)
        pairs = {order[i]: order[(i + 1) % n] for i in range(n)}
        if not blocked or all(frozenset((g, r)) not in blocked for g, r in pairs.items()):
            return pairs

    raise DrawError(
        "Could not find a draw that respects every exclusion. Remove a few exclusions and try again."
    )


def is_single_loop(pairs: dict[int, int]) -> bool:
    """True when following giver to receiver visits every participant exactly once before returning."""
    if not pairs:
        return False
    start = next(iter(pairs))
    seen, current = set(), start
    while current not in seen:
        seen.add(current)
        current = pairs[current]
    return current == start and len(seen) == len(pairs)
