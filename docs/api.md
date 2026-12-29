# HTTP API

Base: `python app.py serve --port 8765`. Local mode needs no key. Send
`X-Api-Key` for a scoped agent connection, or `Authorization: Bearer <token>`
after login. Start with `--require-auth` or set `OCM_REQUIRE_AUTH=1` before
exposing the server to a network.

## Read

- `GET /api/health` status, counts, embedding provider
- `GET /api/engines` engines visible to the caller, with counts
- `GET /api/memories?engine=&type=&tag=&by=&limit=&offset=&archived=1`
- `GET /api/memories/{id}`
- `GET /api/search?q=&engine=&type=&tag=&limit=` hybrid keyword and meaning
  search. Query syntax: `"exact phrase"`, `-excluded`, `type:decision`,
  `tag:billing`, `by:Jon`, `tool:Cursor`, `engine:Invoicing`
- `GET /api/ask?q=&engine=` extractive answer with named sources and confidence
- `GET /api/brief?engine=&since=` session brief for an agent
- `GET /api/digest?engine=` decisions, open tasks, people, top terms
- `GET /api/summary?engine=&period=day|week|month|year`
- `GET /api/stats?engine=` counts by type, tool and person
- `GET /api/tags?engine=`
- `GET /api/history?id=` `GET /api/linked?id=` `GET /api/similar?id=`
- `GET /api/members?engine=` `GET /api/connections` `GET /api/users`
- `GET /api/export?engine=&format=zip|md|csv|json`

## Write

- `POST /api/engines` `{name, purpose, owner}`
- `POST /api/engines/rename` `{engine, name, purpose}`
- `POST /api/memories` `{engine, title, body, type, saved_by, tool, tags,
  importance, pinned, source_url}`. Same title merges, near duplicates are
  reported in the response.
- `POST /api/edit` `{id, body, title, type, tags, actor}`
- `POST /api/flags` `{id, pinned, archived, importance}`
- `POST /api/move` `{id, to_engine}` and `POST /api/copy`
- `POST /api/revert` `{id, history_id}`
- `POST /api/members` `{engine, person, role}`
- `POST /api/connections` `{name, access: {engine: "read"|"write"}, expires_days}`
  The key is returned once and stored hashed.
- `POST /api/revoke` `{id}`, `POST /api/rotate` `{id}`
- `POST /api/import?engine=&filename=` raw Markdown, JSON, CSV or text body
- `POST /api/import-zip?engine=` raw ZIP body. A ZIP from export restores
  types, tags and pinned state.
- `POST /api/reindex`, `POST /api/relink`
- `DELETE /api/memories/{id}`, `DELETE /api/engines?engine=`,
  `DELETE /api/members?engine=&person=`

## Users

- `POST /api/register` `{username, password, display_name}`. In require-auth
  mode registration closes once the first user exists.
- `POST /api/login` returns a session token. `POST /api/logout` revokes it.
- Roles per engine: viewer reads, member saves and edits, admin deletes
  memories and manages members and connections, owner deletes the engine.
