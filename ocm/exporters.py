"""Render memories out as Markdown, CSV or JSON that opens without this tool."""
import csv
import io
import json


def memory_markdown(m):
    tags = ", ".join(m.get("tags") or [])
    return (f"# {m['title']}\n\nType: {m['type']}\nEngine: {m.get('engine', '')}\n"
            f"Saved by: {m['saved_by']} via {m['tool']}\nCreated: {m['created']}\n"
            f"Updated: {m['updated']}\nTags: {tags}\n\n{m['body']}\n")


def memories_csv(rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "engine", "type", "title", "body", "tags",
                     "saved_by", "tool", "created", "updated", "pinned"])
    for m in rows:
        writer.writerow([m["id"], m.get("engine", ""), m["type"], m["title"], m["body"],
                         ";".join(m.get("tags") or []), m["saved_by"], m["tool"],
                         m["created"], m["updated"], int(bool(m.get("pinned")))])
    return buf.getvalue()


def memories_json(engine, rows, history=None, links=None):
    return json.dumps({
        "format": "open-context-memory/2",
        "engine": engine,
        "memories": rows,
        "history": history or [],
        "links": links or [],
    }, indent=2)


def engine_markdown(engine, rows):
    parts = [f"# {engine['name']}\n\n{engine.get('purpose') or ''}\n"]
    for m in rows:
        parts.append(memory_markdown(m))
    return "\n---\n\n".join(parts)
