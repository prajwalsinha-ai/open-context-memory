"""Embeddings, optional and dependency free by default.

Default provider is a deterministic hashing embedder over word and character
n-grams. It is not a neural model, but it gives stable vectors, cosine
similarity and near-duplicate detection with zero setup, and it makes the
hybrid search work offline.

Set OCM_EMBEDDING_URL, OCM_EMBEDDING_MODEL and OCM_EMBEDDING_KEY to use any
OpenAI-compatible /embeddings endpoint instead. If that call fails the local
embedder is used, so saving a memory never breaks because a provider is down.
"""
import hashlib
import json
import math
import os
import urllib.request

from .text import tokens, raw_tokens

DIM = 256


def _hash_bucket(feature, dim=DIM):
    h = hashlib.sha256(feature.encode()).digest()
    bucket = int.from_bytes(h[:4], "little") % dim
    sign = 1.0 if h[4] % 2 == 0 else -1.0
    return bucket, sign


def local_embed(text, dim=DIM):
    vec = [0.0] * dim
    words = tokens(text)
    for w in words:
        b, s = _hash_bucket("w:" + w, dim)
        vec[b] += s * 1.0
        for n in (3, 4):
            padded = f"#{w}#"
            for i in range(len(padded) - n + 1):
                b, s = _hash_bucket(f"c{n}:" + padded[i:i + n], dim)
                vec[b] += s * 0.35
    for a, bword in zip(words, words[1:]):
        b, s = _hash_bucket(f"b:{a} {bword}", dim)
        vec[b] += s * 0.6
    return normalize(vec)


def normalize(vec):
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def remote_embed(text):
    url = os.environ.get("OCM_EMBEDDING_URL")
    if not url:
        return None
    payload = json.dumps({
        "model": os.environ.get("OCM_EMBEDDING_MODEL", "text-embedding-3-small"),
        "input": text[:8000],
    }).encode()
    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("Content-Type", "application/json")
    key = os.environ.get("OCM_EMBEDDING_KEY")
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read())
    vec = data["data"][0]["embedding"]
    return normalize([float(v) for v in vec])


def embed(text):
    """Return (vector, provider_name). Never raises."""
    try:
        vec = remote_embed(text)
        if vec:
            return vec, "remote"
    except Exception:
        pass
    return local_embed(text), "local-hash"


def provider_info():
    if os.environ.get("OCM_EMBEDDING_URL"):
        return {"provider": "remote",
                "model": os.environ.get("OCM_EMBEDDING_MODEL", "text-embedding-3-small"),
                "fallback": "local-hash"}
    return {"provider": "local-hash", "dim": DIM,
            "note": "deterministic word and character n-gram hashing, no model download"}
