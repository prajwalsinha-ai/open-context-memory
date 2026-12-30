# MCP

Stdio server for Claude Code, Cursor and anything that speaks MCP:

```bash
pip install git+https://github.com/prajwalsinha-ai/open-context-memory.git
claude mcp add open-context-memory -- open-context-memory --db /path/to/memory.db mcp
```

Tools: `list_engines`, `create_engine`, `save_memory`, `search_memory`,
`ask_memory`, `get_brief`, `get_digest`, `get_summary`, `get_memory`,
`edit_memory`, `list_memories`, `linked_memories`, `similar_memories`,
`memory_history`, `pin_memory`, `import_text`, `stats`.

A good agent loop: call `get_brief` at session start, `search_memory` before
deciding, `save_memory` when a decision, fact, person or task is settled.
Titles should be stable, because saving the same title merges instead of
duplicating.
