"""
Near-duplicate detection within a company (across sources).

The same role is often posted once per city (e.g. 26% of one Lever board had identical
descriptions) or mirrored on another source (RemoteOK reposts ATS jobs). Postings are
grouped when their descriptions are near-identical (MinHash Jaccard estimate) and their
titles are similar, and never across seniority levels (an internship and a senior role can
share almost all of their text). Each group gets dup_group_id = job_uid of its canonical posting;
only canonical postings are searchable, and eval labels apply to the whole group.
"""
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Sequence

import numpy as np

NUM_PERM = 128
SHINGLE_WORDS = 5
DESCRIPTION_THRESHOLD = 0.9   # estimated Jaccard of description shingles
TITLE_THRESHOLD = 0.5         # Jaccard of title tokens
_PRIME = np.uint64(4294967311)  # smallest prime > 2**32
_rng = np.random.RandomState(1234)
_A = _rng.randint(1, 2 ** 31 - 1, size=NUM_PERM).astype(np.uint64)
_B = _rng.randint(0, 2 ** 31 - 1, size=NUM_PERM).astype(np.uint64)

# Lower rank wins canonical status: prefer ATS sources (richer data) over aggregators.
SOURCE_PRIORITY = {'greenhouse': 0, 'lever': 0, 'ashby': 0, 'remoteok': 1}

_COMPANY_SUFFIX = re.compile(r'\b(inc|llc|ltd|limited|corp|corporation|co|gmbh|plc|technologies|labs)\b\.?')


def company_key(company: str) -> str:
    key = _COMPANY_SUFFIX.sub(' ', (company or '').lower())
    return re.sub(r'[^a-z0-9]+', '', key)


def title_tokens(title: str) -> set:
    t = re.sub(r'\([^)]*\)|\[[^\]]*\]', ' ', (title or '').lower())
    return set(re.findall(r'[a-z0-9+#]+', t))


def _tokens(text: str, drop: set) -> List[str]:
    return [t for t in re.findall(r'[a-z0-9+#]+', (text or '').lower()) if t not in drop]


def minhash_signature(text: str, drop_tokens: Sequence[str] = ()) -> np.ndarray:
    tokens = _tokens(text, set(drop_tokens))
    if len(tokens) < SHINGLE_WORDS:
        shingles = {' '.join(tokens)}
    else:
        shingles = {' '.join(tokens[i:i + SHINGLE_WORDS]) for i in range(len(tokens) - SHINGLE_WORDS + 1)}
    hashes = np.array(
        [int.from_bytes(hashlib.blake2b(s.encode(), digest_size=4).digest(), 'little') for s in shingles],
        dtype=np.uint64,
    )
    # Universal hashing (a*x + b) mod p per permutation; values stay below 2**63.
    return ((np.outer(hashes, _A) + _B) % _PRIME).min(axis=0)


@dataclass
class DedupCandidate:
    job_uid: str
    source: str
    title: str
    description_text: str
    locations: List[str]
    first_seen_at: Optional[datetime] = None
    source_posted_at: Optional[datetime] = None
    seniority: Optional[str] = None


def _location_tokens(locations: List[str]) -> List[str]:
    return [t for loc in locations for t in re.findall(r'[a-z0-9]+', loc.lower())]


def _title_similarity(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / max(1, len(a | b))


def group_duplicates(candidates: List[DedupCandidate]) -> Dict[str, str]:
    """Return {job_uid: dup_group_id} for all candidates (singletons map to themselves)."""
    n = len(candidates)
    if n == 0:
        return {}
    sigs = np.stack([minhash_signature(c.description_text, _location_tokens(c.locations)) for c in candidates])
    titles = [title_tokens(c.title) for c in candidates]

    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n - 1):
        sims = (sigs[i + 1:] == sigs[i]).mean(axis=1)
        for offset in np.nonzero(sims >= DESCRIPTION_THRESHOLD)[0]:
            j = i + 1 + int(offset)
            if candidates[i].seniority != candidates[j].seniority:
                continue
            if _title_similarity(titles[i], titles[j]) >= TITLE_THRESHOLD:
                parent[find(j)] = find(i)

    groups: Dict[int, List[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    far_future = datetime.max
    result: Dict[str, str] = {}
    for members in groups.values():
        canonical = min(
            members,
            key=lambda k: (
                SOURCE_PRIORITY.get(candidates[k].source, 2),
                (candidates[k].first_seen_at or far_future).replace(tzinfo=None),
                candidates[k].job_uid,
            ),
        )
        for k in members:
            result[candidates[k].job_uid] = candidates[canonical].job_uid
    return result
