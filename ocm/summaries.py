"""Extractive summaries and digests. No model call, sources always named."""
from collections import Counter, defaultdict
from datetime import datetime

from .text import tokens


def period_key(created_iso, period):
    day = created_iso[:10]
    if period == "month":
        return day[:7]
    if period == "week":
        d = datetime.fromisoformat(created_iso)
        return f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}"
    if period == "year":
        return day[:4]
    return day


def group_summaries(rows, period="day"):
    groups = defaultdict(list)
    for r in rows:
        groups[period_key(r["created"], period)].append(r)
    out = []
    for key in sorted(groups, reverse=True):
        v = groups[key]
        by_type = Counter(m["type"] for m in v)
        out.append({
            "period": key, "count": len(v),
            "by_type": dict(by_type),
            "people": sorted({m["saved_by"] for m in v}),
            "tools": sorted({m["tool"] for m in v}),
            "titles": [m["title"] for m in v],
            "text": "; ".join(
                f"{m['type']}: {m['title']} (by {m['saved_by']} via {m['tool']})" for m in v),
        })
    return out


def top_terms(rows, limit=12):
    counts = Counter()
    for r in rows:
        counts.update(set(tokens(r["title"] + " " + r["body"])))
    return [{"term": t, "memories": c} for t, c in counts.most_common(limit)]


def digest(engine, rows):
    """What a person or agent needs first: decisions, open tasks, people, recent."""
    decisions = [r for r in rows if r["type"] == "decision"]
    tasks = [r for r in rows if r["type"] == "task" and not r.get("archived")]
    people = [r for r in rows if r["type"] in ("person", "customer")]
    pinned = [r for r in rows if r.get("pinned")]
    brief = lambda r: {"id": r["id"], "title": r["title"], "type": r["type"],
                       "saved_by": r["saved_by"], "tool": r["tool"], "updated": r["updated"]}
    lines = [f"{engine['name']}: {engine.get('purpose') or ''}",
             f"{len(rows)} memories, {len(decisions)} decisions, {len(tasks)} open tasks."]
    for label, group in (("Pinned", pinned), ("Decisions", decisions[:8]),
                         ("Open tasks", tasks[:8]), ("People", people[:8])):
        if group:
            lines.append(label + ": " + "; ".join(r["title"] for r in group))
    return {
        "engine": engine["name"], "purpose": engine.get("purpose"),
        "total_memories": len(rows),
        "pinned": [brief(r) for r in pinned],
        "decisions": [brief(r) for r in decisions[:20]],
        "open_tasks": [brief(r) for r in tasks[:20]],
        "people": [brief(r) for r in people[:20]],
        "recent": [brief(r) for r in rows[:10]],
        "top_terms": top_terms(rows),
        "text": "\n".join(lines),
    }
