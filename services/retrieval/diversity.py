"""Per-company diversity cap for the top of a ranking (Phase 2, experiment 4). Pure functions."""
from typing import Callable, Dict, List, Sequence, TypeVar

T = TypeVar('T')


def cap_per_company(items: Sequence[T], company_of: Callable[[T], str], cap: int = 2, top: int = 10) -> List[T]:
    """Fill positions 1..top in rank order, skipping an item whose company already has `cap` items in the top;
    skipped items keep their relative order and follow after the top (merged with the rest of the ranking in
    original order). If fewer than `top` items qualify, the highest-ranked skipped items fill the gap."""
    chosen: List[T] = []
    counts: Dict[str, int] = {}
    chosen_idx = set()
    for i, it in enumerate(items):
        if len(chosen) >= top:
            break
        c = company_of(it)
        if counts.get(c, 0) < cap:
            counts[c] = counts.get(c, 0) + 1
            chosen.append(it)
            chosen_idx.add(i)
    rest = [it for i, it in enumerate(items) if i not in chosen_idx]
    return chosen + rest
