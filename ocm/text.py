"""Text helpers: tokenising, light stemming, synonyms, snippets, chunking."""
import re

STOP = set(
    "the a an and or of to in is are was were for on with what did we do does how when who "
    "it its this that these those be been being have has had will would can could should "
    "i you he she they my your our their me him her them us at by from as into about".split()
)

SYNONYMS = {
    "db": ["database"], "database": ["db", "postgres", "sqlite", "mysql"],
    "postgres": ["database"], "sqlite": ["database"],
    "retry": ["retries", "reattempt"], "retries": ["retry"],
    "pay": ["payment", "billing"], "payment": ["pay", "billing", "charge"],
    "billing": ["payment", "invoice"], "invoice": ["billing"],
    "deploy": ["release", "ship", "launch"], "release": ["deploy", "ship"],
    "ship": ["deploy", "release"], "bug": ["error", "failure", "broken"],
    "error": ["bug", "failure"], "auth": ["login", "authentication", "password"],
    "login": ["auth", "authentication"], "password": ["auth", "credential"],
    "customer": ["client", "user"], "client": ["customer"],
    "price": ["pricing", "cost"], "pricing": ["price", "cost"],
    "meeting": ["call", "sync"], "deadline": ["due", "date"],
    "task": ["todo", "action"], "todo": ["task"],
    "ai": ["agent", "llm", "model"], "agent": ["ai", "llm"],
    "memory": ["context", "recall"], "context": ["memory"],
}


def stem(word):
    """Very light suffix stripping so retries/retrying/retry meet."""
    w = word
    for suffix, repl in (("ies", "y"), ("ing", ""), ("edly", ""), ("ed", ""),
                         ("es", ""), ("s", "")):
        if len(w) > 4 and w.endswith(suffix):
            w = w[: -len(suffix)] + repl
            break
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    return w


def raw_tokens(text):
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def tokens(text, stemmed=True):
    out = []
    for t in raw_tokens(text):
        if t in STOP or len(t) <= 1:
            continue
        out.append(stem(t) if stemmed else t)
    return out


def expand_query(query):
    """Query terms plus synonym stems, originals weighted higher by caller order."""
    base = tokens(query)
    extra = []
    for t in raw_tokens(query):
        for syn in SYNONYMS.get(t, []):
            s = stem(syn)
            if s not in base and s not in extra:
                extra.append(s)
    return base, extra


def parse_query(query):
    """Support "exact phrase", -excluded, type:decision, tag:x, by:name."""
    phrases = re.findall(r'"([^"]+)"', query or "")
    rest = re.sub(r'"[^"]+"', " ", query or "")
    excluded, filters, terms = [], {}, []
    for part in rest.split():
        if part.startswith("-") and len(part) > 1:
            excluded.extend(tokens(part[1:]))
        elif ":" in part and part.split(":", 1)[0] in ("type", "tag", "by", "tool", "engine"):
            k, v = part.split(":", 1)
            filters[k] = v.lower()
        else:
            terms.append(part)
    return {"terms": " ".join(terms), "phrases": phrases,
            "excluded": excluded, "filters": filters}


def snippet(body, query, width=220):
    body = " ".join((body or "").split())
    if len(body) <= width:
        return body
    q = set(raw_tokens(query))
    best, best_hits = 0, -1
    for i in range(0, max(1, len(body) - width), 40):
        window = body[i:i + width].lower()
        hits = sum(1 for t in q if t in window)
        if hits > best_hits:
            best, best_hits = i, hits
    out = body[best:best + width]
    return ("..." if best else "") + out + ("..." if best + width < len(body) else "")


def chunk_text(text, size=1200, overlap=150):
    text = (text or "").strip()
    if len(text) <= size:
        return [text] if text else []
    chunks, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = text.rfind("\n", start + size // 2, end)
            if cut == -1:
                cut = text.rfind(". ", start + size // 2, end)
            if cut > start:
                end = cut + 1
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return [c for c in chunks if c]


def slugify(title):
    return re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-") or "memory"
