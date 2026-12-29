# Search and embeddings

Search is hybrid. BM25 keyword ranking carries most of the weight, cosine
similarity over embedding vectors carries the rest, pinned and important
memories get a small boost. Synonyms expand common terms, so a search for
"db" can find the Postgres decision. Light stemming means retries and retry
meet.

By default embeddings come from a deterministic local hashing embedder over
words, character n-grams and word pairs. No download, no key, works offline,
and near-duplicate detection uses the same vectors. It is not a neural model,
so it will not match meaning the way a real embedding model does.

To use a real model, point it at any OpenAI-compatible embeddings endpoint:

```bash
export OCM_EMBEDDING_URL=https://api.openai.com/v1/embeddings
export OCM_EMBEDDING_MODEL=text-embedding-3-small
export OCM_EMBEDDING_KEY=...
python app.py reindex
```

If the endpoint fails, saving falls back to the local embedder instead of
erroring. Reindex after switching providers so every vector comes from the
same space.
