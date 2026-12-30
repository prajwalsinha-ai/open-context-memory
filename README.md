# open-context-memory

[![Listed in ToolIndex](https://toolindex.org/badges/toolindex.svg)](https://toolindex.org/)

One memory for your AI agents and your team, self hosted and open source.

Every AI tool starts from nothing. Claude Code forgets what Cursor decided, ChatGPT does not know what your team agreed yesterday, and you explain the same project again in every session. This gives all of them one shared memory: agents save what matters as they work, the next session reads a brief and picks up where the last one stopped, and your team reads the same memory in a web UI.

This is an original implementation inspired by the public idea of shared agent memory. It is not affiliated with any hosted service, and no code or branding was copied.

## How it works

An engine is a memory with a purpose. Say in a sentence what it is for, one per project, client or team. Agents read the purpose to decide what belongs there, and walls between engines keep clients apart.

Memories are typed: decision, note, person, customer, task, fact or file. Each one shows who saved it, with which tool, and keeps its full history, so you can see how a decision changed and revert it. Saving the same title again merges into the existing memory instead of creating a duplicate, and saving something very close to an existing memory warns you about the near duplicate. Related memories link to each other by shared terms and by meaning. Memories can be pinned, archived, tagged and given an importance from 1 to 5.

At session start an agent asks for a brief: the engine purpose, pinned memories, decisions, open tasks and what changed since its last visit. A digest rolls the same things up for a person. Daily summaries roll into weekly, monthly and yearly ones.

## Search

Search is hybrid. BM25 keyword ranking carries most of the weight, cosine similarity over embedding vectors carries the rest, and pinned or important memories get a small boost. Synonyms expand common terms, so searching for "db" can find the Postgres decision. Query syntax works too:

```
"grouped invoices" -old type:decision tag:billing by:Jon
```

Embeddings work offline by default through a deterministic local hashing embedder, no download and no key. To use a real embedding model, point it at any OpenAI-compatible endpoint and reindex:

```bash
export OCM_EMBEDDING_URL=https://api.openai.com/v1/embeddings
export OCM_EMBEDDING_MODEL=text-embedding-3-small
export OCM_EMBEDDING_KEY=...
python app.py reindex
```

Ask answers in plain words, names its sources and reports a confidence score. It is extractive, it returns the matching memories rather than generating prose with a model.

## Run it

No dependencies. Python 3.10 or newer, standard library only, SQLite storage.

```bash
python app.py demo
python app.py serve --port 8765
```

Open http://localhost:8765 for the web UI: stats, engines, save and pin memories, ask, search, brief, digest, import a file, export in four formats.

## Connect your agents

MCP over stdio, for Claude Code, Cursor and anything that speaks MCP:

```bash
pip install git+https://github.com/prajwalsinha-ai/open-context-memory.git
claude mcp add open-context-memory -- open-context-memory --db /path/to/memory.db mcp
```

17 tools: `list_engines`, `create_engine`, `save_memory`, `search_memory`, `ask_memory`, `get_brief`, `get_digest`, `get_summary`, `get_memory`, `edit_memory`, `list_memories`, `linked_memories`, `similar_memories`, `memory_history`, `pin_memory`, `import_text`, `stats`. See [docs/mcp.md](docs/mcp.md).

Or plain HTTP, full reference in [docs/api.md](docs/api.md):

```bash
curl -X POST localhost:8765/api/engines -d '{"name":"Invoicing","purpose":"Code, customers and decisions"}'
curl -X POST localhost:8765/api/memories -d '{"engine":"Invoicing","title":"Retry cards three times","body":"Never retry a stolen card.","type":"decision","saved_by":"Jon","tool":"Cursor","tags":["billing"]}'
curl "localhost:8765/api/search?q=db+choice"
curl "localhost:8765/api/ask?q=card+retries"
curl "localhost:8765/api/brief?engine=Invoicing"
curl "localhost:8765/api/export?engine=Invoicing&format=zip" -o export.zip
```

## Access control

People get roles per engine: viewer reads, member saves and edits, admin deletes memories and manages members and connections, owner deletes the engine. Users register with a password, stored with PBKDF2, and log in for a session token.

Agent connections get an API key scoped to chosen engines, each read only or read and save, with optional expiry and rotation. Keys are stored hashed and shown once. Send a key as the `X-Api-Key` header, or a session as `Authorization: Bearer <token>`. Scoped callers only see their engines.

Without a key the server runs in local mode for your own machine. Before exposing it to a network, require auth:

```bash
python app.py serve --port 8765 --require-auth
# or: OCM_REQUIRE_AUTH=1 python app.py serve
```

## Your data

Import Markdown with front matter and `##` sections, JSON, CSV, plain text, or a whole ZIP. Export any engine as a ZIP of Markdown, JSON and CSV that opens without this tool, or as a single Markdown, CSV or JSON file. A ZIP export imports back with types, tags and pinned state intact. Backup and restore the whole database:

```bash
python app.py backup memory-backup.db
python app.py --db restored.db restore memory-backup.db
```

Delete an engine and it is gone. Everything lives in one SQLite file you own. Sample files to import live in [examples/](examples/).

## CLI

```bash
python app.py create-engine Invoicing "Code, customers and decisions"
python app.py save Invoicing "Use Postgres" "For reporting queries" --type decision --by Jon --tool "Claude Code" --tags database --pin
python app.py search "which db did we pick"
python app.py ask "What database do we use?"
python app.py brief Invoicing
python app.py digest Invoicing
python app.py summary Invoicing --period week
python app.py stats
python app.py import Invoicing examples/decisions.md
python app.py export Invoicing --out export.zip
python app.py create-user priya "a long password"
python app.py create-connection Cursor "Invoicing:write,Personal:read"
python app.py health
```

## Layout

- `engine.py` core engine: engines, memories, history, links, users, keys, backup
- `app.py` CLI, HTTP API, MCP transport
- `ocm/text.py` tokenising, stemming, synonyms, query syntax, chunking
- `ocm/embeddings.py` local hashing embedder plus optional remote provider
- `ocm/search.py` hybrid BM25 and vector ranking
- `ocm/auth.py` password hashing, sessions, role matrix
- `ocm/importers.py` and `ocm/exporters.py` Markdown, JSON, CSV in and out
- `ocm/summaries.py` period summaries, digest, top terms
- `ocm/mcp_tools.py` the 17 MCP tools, `ocm/ui.py` the web UI

## Honest limits

The default embedder is deterministic hashing over words and character n-grams, not a neural model, so meaning matching is approximate until you plug in a real embedding endpoint. Ask is extractive and summaries are assembled from what was saved, neither is written by an LLM. There is no hosted sign in, billing or multi tenant isolation; this is one self hosted instance for you and your team, so run it behind your own TLS if you expose it. File import keeps text formats, binary files in a ZIP are skipped and reported.

## Tests

```bash
python -m pytest -v
```

80 tests cover save, search, synonyms, query syntax, embeddings, ask, brief, digest, summaries, duplicate merging, near duplicates, history and revert, links and graph neighbours, move and copy, pin and archive, roles, users and sessions, scoped keys with expiry and rotation, Markdown, JSON and CSV import, ZIP round trip restore, backup and restore, the MCP tools, the HTTP API with key and session auth, the UI, and the CLI.
