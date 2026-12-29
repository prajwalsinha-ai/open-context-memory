"""Hybrid ranking: BM25 over words plus cosine over embedding vectors."""
import math
from collections import Counter

from .embeddings import cosine, embed
from .text import tokens, expand_query, parse_query, snippet


def bm25_scores(docs, query):
    base, extra = expand_query(query)
    weighted = [(t, 1.0) for t in base] + [(t, 0.45) for t in extra]
    if not docs or not weighted:
        return {}
    doc_tokens = [tokens(d["title"] + " " + d["title"] + " " + d["body"] + " " +
                         " ".join(d.get("tags") or [])) for d in docs]
    avg = sum(len(t) for t in doc_tokens) / len(doc_tokens) or 1
    df = Counter()
    for t in doc_tokens:
        df.update(set(t))
    scores = {}
    for d, t in zip(docs, doc_tokens):
        tf = Counter(t)
        score = 0.0
        for term, weight in weighted:
            if term in tf:
                idf = math.log(1 + (len(docs) - df[term] + 0.5) / (df[term] + 0.5))
                score += weight * idf * tf[term] * 2.2 / (
                    tf[term] + 1.2 * (0.25 + 0.75 * len(t) / avg))
        if score > 0:
            scores[d["id"]] = score
    return scores


def hybrid_search(docs, query, limit=10, vectors=None, now_iso=None):
    """docs: memory dicts. vectors: {memory_id: vector}. Returns ranked dicts."""
    parsed = parse_query(query)
    terms = parsed["terms"] or query
    keyword = bm25_scores(docs, terms)
    qvec, _ = embed(terms + " " + " ".join(parsed["phrases"]))
    max_kw = max(keyword.values()) if keyword else 1.0
    out = []
    for d in docs:
        haystack = (d["title"] + " " + d["body"]).lower()
        if any(p.lower() not in haystack for p in parsed["phrases"]):
            continue
        doc_toks = set(tokens(d["title"] + " " + d["body"]))
        if any(x in doc_toks for x in parsed["excluded"]):
            continue
        kw = keyword.get(d["id"], 0.0) / max_kw
        vec_score = 0.0
        if vectors and d["id"] in vectors:
            vec_score = max(0.0, cosine(qvec, vectors[d["id"]]))
        if kw == 0 and vec_score < 0.18 and not parsed["phrases"]:
            continue
        score = 0.72 * kw + 0.28 * vec_score
        if d.get("pinned"):
            score *= 1.15
        importance = d.get("importance") or 3
        score *= 0.9 + 0.05 * importance
        if parsed["phrases"]:
            score += 0.25
        out.append({**d, "score": round(score, 4),
                    "keyword_score": round(kw, 4),
                    "vector_score": round(vec_score, 4),
                    "snippet": snippet(d["body"], terms)})
    out.sort(key=lambda x: (-x["score"], x.get("updated") or ""))
    # stable secondary: newest first within equal score handled by sort above roughly
    return out[:limit], parsed
