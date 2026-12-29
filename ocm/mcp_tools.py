"""MCP tool definitions and dispatch. Transport lives in app.py."""

def _tool(name, description, properties, required=None):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": required or []}}


S = {"type": "string"}
TOOLS = [
    _tool("list_engines", "List memory engines, purposes and counts", {}),
    _tool("create_engine", "Create an engine with a purpose",
          {"name": S, "purpose": S, "owner": S}, ["name", "purpose"]),
    _tool("save_memory", "Save a typed memory. Same title merges instead of duplicating",
          {"engine": S, "title": S, "body": S, "type": S, "saved_by": S,
           "tags": {"type": "array", "items": S},
           "importance": {"type": "integer"}}, ["engine", "title", "body"]),
    _tool("search_memory", "Hybrid keyword and meaning search. Supports type: tag: by: -word and \"phrases\"",
          {"query": S, "engine": S, "limit": {"type": "integer"}}, ["query"]),
    _tool("ask_memory", "Ask a question, answer names its sources",
          {"question": S, "engine": S}, ["question"]),
    _tool("get_brief", "Session brief: purpose, pinned, decisions, open tasks, recent changes",
          {"engine": S, "since": S}, ["engine"]),
    _tool("get_digest", "Digest: decisions, open tasks, people, top terms",
          {"engine": S}, ["engine"]),
    _tool("get_summary", "Daily, weekly or monthly summary",
          {"engine": S, "period": S}, ["engine"]),
    _tool("get_memory", "Read one memory by id", {"id": {"type": "integer"}}, ["id"]),
    _tool("edit_memory", "Edit a memory body, history is kept",
          {"id": {"type": "integer"}, "body": S, "actor": S}, ["id", "body"]),
    _tool("list_memories", "List recent memories, optionally one engine or type",
          {"engine": S, "type": S, "limit": {"type": "integer"}}),
    _tool("linked_memories", "Memories linked to this one and why",
          {"id": {"type": "integer"}}, ["id"]),
    _tool("similar_memories", "Closest memories by meaning",
          {"id": {"type": "integer"}, "limit": {"type": "integer"}}, ["id"]),
    _tool("memory_history", "Full edit history of a memory",
          {"id": {"type": "integer"}}, ["id"]),
    _tool("pin_memory", "Pin or archive a memory",
          {"id": {"type": "integer"}, "pinned": {"type": "boolean"},
           "archived": {"type": "boolean"}}, ["id"]),
    _tool("import_text", "Import Markdown, JSON, CSV or text into an engine",
          {"engine": S, "filename": S, "text": S, "saved_by": S},
          ["engine", "filename", "text"]),
    _tool("stats", "Counts by type, tool and person, plus embedding provider",
          {"engine": S}),
]


def call_tool(eng, name, a):
    a = a or {}
    if name == "list_engines":
        return eng.list_engines()
    if name == "create_engine":
        return eng.create_engine(a["name"], a["purpose"], a.get("owner", "agent"))
    if name == "save_memory":
        return eng.save(a["engine"], a["title"], a["body"], a.get("type", "note"),
                        a.get("saved_by", "agent"), "mcp", tags=a.get("tags"),
                        importance=a.get("importance", 3))
    if name == "search_memory":
        return eng.search(a["query"], a.get("engine"), limit=a.get("limit", 10))
    if name == "ask_memory":
        return eng.ask(a["question"], a.get("engine"))
    if name == "get_brief":
        return eng.brief(a["engine"], a.get("since"))
    if name == "get_digest":
        return eng.digest(a["engine"])
    if name == "get_summary":
        return eng.summary(a["engine"], a.get("period", "day"))
    if name == "get_memory":
        return eng.get_memory(a["id"])
    if name == "edit_memory":
        return eng.edit(a["id"], a["body"], a.get("actor", "agent"), "mcp")
    if name == "list_memories":
        return eng.list_memories(a.get("engine"), limit=a.get("limit", 50),
                                 type=a.get("type"))
    if name == "linked_memories":
        return eng.linked(a["id"])
    if name == "similar_memories":
        return eng.similar(a["id"], limit=a.get("limit", 5))
    if name == "memory_history":
        return eng.history(a["id"])
    if name == "pin_memory":
        return eng.set_flags(a["id"], pinned=a.get("pinned"),
                             archived=a.get("archived"), actor="agent", tool="mcp")
    if name == "import_text":
        return eng.import_text(a["engine"], a["filename"], a["text"],
                               saved_by=a.get("saved_by", "agent"), tool="mcp import")
    if name == "stats":
        return eng.stats(a.get("engine"))
    raise ValueError(f"unknown tool {name}")
