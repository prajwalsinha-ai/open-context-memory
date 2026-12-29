"""Parsers for bringing memories in: Markdown, JSON, CSV, plain text."""
import csv
import io
import json
import re

TYPES = {"decision", "note", "person", "customer", "file", "task", "fact"}


def parse_markdown(text, filename="note.md"):
    """One file can hold many memories split on ## headings, optional front matter."""
    meta = {}
    body = text or ""
    if body.startswith("---"):
        end = body.find("\n---", 3)
        if end != -1:
            for line in body[3:end].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip().lower()] = v.strip().strip("\"'")
            body = body[end + 4:]
    sections = re.split(r"\n(?=## )", body.strip())
    items = []
    for section in sections:
        section = section.strip()
        if not section:
            continue
        lines = section.splitlines()
        title = None
        if lines[0].startswith("#"):
            title = lines[0].lstrip("#").strip()
            lines = lines[1:]
        content = "\n".join(lines).strip()
        # drop our own export metadata lines so a round trip stays clean
        content = "\n".join(
            ln for ln in content.splitlines()
            if not re.match(r"^(Type|Saved by|Created|Updated|Tags|Engine): ", ln)).strip()
        if not title:
            title = meta.get("title") or filename
        if not content and len(sections) > 1:
            continue
        tags = [t.strip() for t in meta.get("tags", "").strip("[]").split(",") if t.strip()]
        items.append({
            "title": title[:200], "body": content or title,
            "type": meta.get("type") if meta.get("type") in TYPES else "note",
            "tags": tags, "saved_by": meta.get("saved_by") or meta.get("author"),
        })
    return items


def parse_json(text):
    data = json.loads(text)
    if isinstance(data, dict):
        rows = data.get("memories") or data.get("items") or [data]
    else:
        rows = data
    items = []
    for row in rows:
        if not isinstance(row, dict) or not (row.get("title") or row.get("body")):
            continue
        items.append({
            "title": str(row.get("title") or "Untitled")[:200],
            "body": str(row.get("body") or row.get("content") or ""),
            "type": row.get("type") if row.get("type") in TYPES else "note",
            "tags": row.get("tags") if isinstance(row.get("tags"), list) else [],
            "saved_by": row.get("saved_by") or row.get("author"),
            "tool": row.get("tool"),
        })
    return items


def parse_csv(text):
    reader = csv.DictReader(io.StringIO(text or ""))
    items = []
    for row in reader:
        low = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        if not (low.get("title") or low.get("body")):
            continue
        items.append({
            "title": (low.get("title") or "Untitled")[:200],
            "body": low.get("body") or low.get("content") or "",
            "type": low.get("type") if low.get("type") in TYPES else "note",
            "tags": [t.strip() for t in re.split(r"[;|]", low.get("tags", "")) if t.strip()],
            "saved_by": low.get("saved_by") or low.get("author"),
        })
    return items


def parse_any(filename, text):
    name = (filename or "").lower()
    if name.endswith(".json"):
        return parse_json(text)
    if name.endswith(".csv"):
        return parse_csv(text)
    if name.endswith((".md", ".markdown")):
        return parse_markdown(text, filename)
    title = (filename or "note").rsplit("/", 1)[-1]
    return [{"title": title, "body": text, "type": "file", "tags": []}]
