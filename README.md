# open-context-memory

[![Listed in ToolIndex](https://toolindex.org/badges/toolindex.svg)](https://toolindex.org/)

One memory for your AI agents and your team, self hosted and open source.

Every AI tool starts from nothing. Claude Code forgets what Cursor decided, ChatGPT does not know what your team agreed yesterday, and you explain the same project again in every session. This gives all of them one shared memory: agents save what matters as they work, the next session reads a brief and picks up where the last one stopped, and your team reads the same memory in a web UI.

This is an original implementation inspired by the public idea of shared agent memory. It is not affiliated with any hosted service, and no code or branding was copied.

## How it works

An engine is a memory with a purpose. Say in a sentence what it is for, one per project, client or team. Agents read the purpose to decide what belongs there, and walls between engines keep clients apart.

Memories are typed: decision, note, person, customer, task, fact or file. Each one shows who saved it, with which tool, and keeps its full history. Saving the same title again merges into the existing memory instead of creating a duplicate. Related memories link to each other by shared terms.

At session start an agent asks for a brief: the engine purpose, recent memories, and what changed since its last visit. Search ranks by relevance and names the engine every result came from. Ask answers in plain words and names its sources. Daily summaries roll into weekly and monthly ones.

## Run it

No dependencies. Python 3.10 or newer, standard library only, SQLite storage.

```bash
python app.py demo
python app.py serve --port 8765
```

Open http://localhost:8765 for the web UI: create engines, save memories, ask questions.

## Connect your agents

MCP over stdio, for Claude Code, Cursor and anything that speaks MCP:

```bash
claude mcp add open-context-memory -- python /path/to/app.py --db /path/to/memory.db mcp
```

Tools: `list_engines`, `save_memory`, `search_memory`, `ask_memory`, `get_brief`.

Or plain HTTP:

```bash
curl -X POST localhost:8765/api/engines -d '{"name":"Invoicing","purpose":"Code, customers and decisions"}'
curl -X POST localhost:8765/api/memories -d '{"engine":"Invoicing","title":"Retry cards three times","body":"Never retry a stolen card.","type":"decision","saved_by":"Jon","tool":"Cursor"}'
curl "localhost:8765/api/ask?q=card+retries"
curl "localhost:8765/api/brief?engine=Invoicing"
curl "localhost:8765/api/export?engine=Invoicing" -o export.zip
```

## Access control

People get roles per engine: owner, admin, member, viewer. Agent connections get an API key scoped to chosen engines, each read only or read and save. Keys are stored hashed, shown once, and can be revoked. Send a key as the `X-Api-Key` header. Without a key the server runs in local mode for your own machine, so put it behind your own auth before exposing it to a network.

## Your data

Export any engine as a ZIP of Markdown and JSON that opens without this tool. Import files or a whole ZIP of text files. Delete an engine and it is gone. Everything lives in one SQLite file you own.

## CLI

```bash
python app.py create-engine Invoicing "Code, customers and decisions"
python app.py save Invoicing "Use Postgres" "For reporting queries" --type decision --by Jon --tool "Claude Code"
python app.py ask "What database do we use?"
python app.py brief Invoicing
python app.py export Invoicing --out export.zip
```

## Honest limits

Search is keyword ranking, not embeddings, so it matches words rather than meaning. Ask is extractive: it returns the matching memories with sources instead of generating prose with a model. Summaries are assembled from what was saved, not written by an LLM. There is no hosted sign in, billing or multi tenant isolation; this is one self hosted instance for you and your team. File import keeps text files, binary files in a ZIP are skipped.

## Tests

```bash
python -m pytest test_engine.py -v
```

Eight tests cover save, search, ask, brief, duplicate merging, history, links, move, roles, scoped keys and revocation, ZIP import and export, the MCP tools, the HTTP API and UI, and the CLI demo.
