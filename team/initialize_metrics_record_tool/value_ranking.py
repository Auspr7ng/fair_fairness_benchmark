"""Combine repeated evidence and rank candidate values per metric."""

import math
from collections import defaultdict


def _rank_values(evidence, weights, with_sources=False):
    """Aggregate support without letting duplicated snippets dominate.

    Returns {metric: [(value, score), ...]} best first; with ``with_sources``
    each entry also carries the strongest single piece of evidence.
    """
    grouped = defaultdict(dict)
    best = {}
    for item in evidence:
        if item.score <= 0:
            continue
        key = (item.metric, item.value)
        contexts = grouped[key]
        contexts[item.context] = max(contexts.get(item.context, 0), item.score)
        if key not in best or item.score > best[key].score:
            best[key] = item
    ranked = defaultdict(list)
    for (metric, value), contexts in grouped.items():
        scores = sorted(contexts.values(), reverse=True)
        # Repetition contributes sublinearly and is discounted by evidence strength.
        support = sum(min(score / max(scores[0], 1), 1) for score in scores[1:])
        score = scores[0] + weights['repeat_support'] * math.log1p(support)
        entry = (value, score, best[(metric, value)]) if with_sources else (value, score)
        ranked[metric].append(entry)
    for values in ranked.values():
        values.sort(key=lambda item: (-item[1], item[0]))
    return ranked
