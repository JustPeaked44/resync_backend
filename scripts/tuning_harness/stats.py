"""Small statistics for the harness (no scipy needed): bootstrap interval, Spearman, quadratic weighted kappa."""
import random
from typing import List, Optional, Sequence, Tuple

BOOT_SEED = 20261212
BOOT_ROUNDS = 1000


def rate(flags: Sequence[bool]) -> Optional[float]:
    return sum(flags) / len(flags) if flags else None


def bootstrap_ci(flags: Sequence[bool], rounds: int = BOOT_ROUNDS, seed: int = BOOT_SEED) -> Tuple[Optional[float], Optional[float]]:
    """95% percentile bootstrap interval of a rate (resampling the cases with replacement, fixed seed)."""
    flags = list(flags)
    if not flags:
        return None, None
    rng = random.Random(seed)
    n = len(flags)
    means = sorted(sum(flags[rng.randrange(n)] for _ in range(n)) / n for _ in range(rounds))
    return means[int(0.025 * rounds)], means[int(0.975 * rounds) - 1]


def _ranks(values: Sequence[float]) -> List[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(x: Sequence[float], y: Sequence[float]) -> Optional[float]:
    if len(x) != len(y) or len(x) < 3:
        return None
    rx, ry = _ranks(x), _ranks(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else None


def qwk(a: Sequence[int], b: Sequence[int], low: Optional[int] = None, high: Optional[int] = None) -> Optional[float]:
    """Quadratic weighted kappa between two integer ratings of the same items."""
    if len(a) != len(b) or not a:
        return None
    low = min(min(a), min(b)) if low is None else low
    high = max(max(a), max(b)) if high is None else high
    k = high - low + 1
    if k < 2:
        return None
    observed = [[0.0] * k for _ in range(k)]
    for x, y in zip(a, b):
        observed[x - low][y - low] += 1
    row = [sum(r) for r in observed]
    col = [sum(observed[i][j] for i in range(k)) for j in range(k)]
    n = len(a)
    num = den = 0.0
    for i in range(k):
        for j in range(k):
            w = (i - j) ** 2 / (k - 1) ** 2
            num += w * observed[i][j]
            den += w * row[i] * col[j] / n
    return 1 - num / den if den else None
