from __future__ import annotations

import random

import pytest

from app.draw import DrawError, generate_pairs, is_single_loop


@pytest.mark.parametrize("n", [3, 5, 40, 200])
def test_every_draw_is_a_single_loop_with_no_self_or_swaps(n: int) -> None:
    ids = list(range(1, n + 1))
    for seed in range(200):
        pairs = generate_pairs(ids, rng=random.Random(seed))
        assert sorted(pairs) == ids
        assert sorted(pairs.values()) == ids
        assert all(g != r for g, r in pairs.items())
        assert all(pairs[r] != g for g, r in pairs.items()), "mutual swap found"
        assert is_single_loop(pairs)


def test_exclusions_are_respected_in_both_directions() -> None:
    ids = list(range(1, 41))
    blocked = [(1, 2), (3, 4), (5, 6), (7, 8), (1, 9)]
    for seed in range(200):
        pairs = generate_pairs(ids, blocked, rng=random.Random(seed))
        for a, b in blocked:
            assert pairs[a] != b and pairs[b] != a


def test_draw_is_actually_random() -> None:
    ids = list(range(1, 41))
    first_receivers = {generate_pairs(ids, rng=random.Random(s))[1] for s in range(300)}
    assert len(first_receivers) > 30


def test_impossible_exclusions_raise() -> None:
    with pytest.raises(DrawError):
        generate_pairs([1, 2, 3], [(1, 2), (2, 3)], max_attempts=500)


@pytest.mark.parametrize("ids", [[], [1], [1, 2]])
def test_too_few_people(ids: list[int]) -> None:
    with pytest.raises(DrawError):
        generate_pairs(ids)


def test_duplicates_rejected() -> None:
    with pytest.raises(DrawError):
        generate_pairs([1, 2, 2, 3])
