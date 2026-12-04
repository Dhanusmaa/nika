"""Deterministic history-based POT range predictor for the @mazes source.

Each completed round contributes one point of evidence to every number inside
its winning range. Scores are smoothed across adjacent numbers and recent
submitted picks receive a repeat penalty. This is a heuristic, not a guarantee
for random outcomes.
"""
from __future__ import annotations

DECAY = 1.0
WIDTH_WEIGHT = False
REPEAT_PENALTY = 0.6
REPEAT_WINDOW = 3
LOW, HIGH = 1, 100

# User-supplied 39-round @mazes snapshot, oldest to newest.
SEED_RANGES = [
    (43, 91), (20, 70), (31, 51), (77, 97), (46, 94), (39, 67),
    (1, 25), (49, 59), (19, 45), (56, 76), (9, 27), (24, 50),
    (1, 11), (56, 86), (31, 49), (42, 80), (73, 83), (77, 95),
    (1, 26), (50, 92), (4, 14), (56, 72), (35, 75), (1, 29),
    (67, 97), (1, 16), (23, 41), (17, 47), (43, 61), (51, 75),
    (39, 75), (86, 100), (1, 39), (70, 100), (29, 51), (16, 54),
    (1, 16), (86, 100), (72, 100),
]


def _clean_rounds(rounds):
    clean = []
    for item in rounds:
        try:
            lo, hi = sorted((int(item[0]), int(item[1])))
            sent = item[2] if len(item) > 2 else None
            sent = int(sent) if sent is not None else None
        except (TypeError, ValueError, IndexError):
            continue
        if LOW <= lo <= hi <= HIGH:
            clean.append((lo, hi, sent if sent is not None and LOW <= sent <= HIGH else None))
    return clean


def score_numbers(rounds, decay=DECAY):
    """Return smoothed range-coverage scores for numbers 1..100."""
    rounds = _clean_rounds(rounds)
    scores = {n: 0.0 for n in range(LOW, HIGH + 1)}
    for age, (lo, hi, _sent) in enumerate(reversed(rounds)):
        weight = float(decay) ** age
        width = (hi - lo + 1) if WIDTH_WEIGHT else 1
        for number in range(lo, hi + 1):
            scores[number] += weight / width

    smooth = {}
    for number in scores:
        neighbors = [scores[n] for n in (number - 1, number, number + 1) if LOW <= n <= HIGH]
        smooth[number] = sum(neighbors) / len(neighbors)
    return smooth


def predict_pot(rounds, decay=DECAY, repeat_penalty=REPEAT_PENALTY):
    """Pick one number from oldest-to-newest (lo, hi, sent) rounds."""
    rounds = _clean_rounds(rounds)
    if len(rounds) < 5:
        return 50
    scores = score_numbers(rounds, decay)
    recent_sent = [r[2] for r in rounds[-REPEAT_WINDOW:] if r[2] is not None]
    for number in recent_sent:
        scores[number] *= repeat_penalty
    return max(scores, key=lambda n: (scores[n], -abs(n - 50)))


def backtest(rounds, warmup=10, decay=DECAY):
    """Walk-forward test. Input can be (lo, hi) or (lo, hi, sent) pairs."""
    clean = _clean_rounds(rounds)
    hits = 0
    baseline = 0.0
    tested = 0
    generated_picks = []
    for index in range(max(5, int(warmup)), len(clean)):
        past = []
        for j, (lo, hi, sent) in enumerate(clean[:index]):
            used_pick = sent if sent is not None else (
                generated_picks[j] if j < len(generated_picks) else 50
            )
            past.append((lo, hi, used_pick))
        pick = predict_pot(past, decay=decay)
        generated_picks.append(pick)
        lo, hi, _sent = clean[index]
        hits += int(lo <= pick <= hi)
        baseline += (hi - lo + 1) / (HIGH - LOW + 1)
        tested += 1
    return {
        "tested": tested,
        "hits": hits,
        "hit_rate": round(hits / tested, 3) if tested else 0.0,
        "random_baseline": round(baseline / tested, 3) if tested else 0.0,
    }


if __name__ == "__main__":
    seed = [(lo, hi, None) for lo, hi in SEED_RANGES]
    print(backtest(seed))
    print("next pick:", predict_pot(seed))
