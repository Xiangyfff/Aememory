from collections import defaultdict

import numpy as np

from ..providers.embeddings import INDEX_VERSION


def rank_candidates(rows, query, query_vector, minimum_score, structured, lexical, short):
    semantic = {}
    for key, row in rows.items():
        aliases = row["aliases"].casefold().split("、")
        if (row["title"] and row["title"].casefold() in query.casefold()) or any(
            len(alias) >= 2 and alias in query.casefold() for alias in aliases
        ):
            lexical[key] = lexical.get(key, 0) + 5
        elif any(word in row["summary"].casefold() for word in short):
            lexical.setdefault(key, 0.001)
        if query_vector is not None and row["model"] == INDEX_VERSION and row["vector"]:
            vector = np.frombuffer(row["vector"], dtype="<f4")
            if vector.shape == query_vector.shape:
                score = float(np.dot(vector, query_vector))
                if score >= minimum_score:
                    semantic[key] = score
    ranked = defaultdict(float)
    for scores in (lexical, semantic):
        for position, key in enumerate(sorted(scores, key=scores.get, reverse=True)[:12], 1):
            ranked[key] += 1 / (30 + position)
    keys = sorted(ranked, key=lambda key: (-ranked[key], -lexical.get(key, 0), key))
    if not keys and structured:
        keys = sorted(rows, key=lambda key: rows[key]["updated_at"], reverse=True)
    return keys[:2]
