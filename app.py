"""CLI, HTTP API, web UI and MCP stdio server for open-context-memory."""
import argparse
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from engine import MemoryEngine
from ocm.mcp_tools import TOOLS, call_tool
from ocm.ui import UI

DB = os.environ.get("OCM_DB", "memory.db")
REQUIRE_AUTH = os.environ.get("OCM_REQUIRE_AUTH", "").lower() in ("1", "true", "yes")


def make_handler(eng, require_auth=None):
    require_auth = REQUIRE_AUTH if require_auth is None else require_auth
    hits = {}  # ip -> [timestamps], simple rate limit

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        # ----- helpers -----
        def send_json(self, obj, code=200):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)

        def send_bytes(self, data, content_type, filename=None):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            if filename:
                self.send_header("Content-Disposition",
                                 f"attachment; filename={filename}")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def body(self):
            length = int(self.headers.get("Content-Length", 0))
            if length > 25_000_000:
                raise ValueError("request body too large")
            return json.loads(self.rfile.read(length) or b"{}")

        def raw(self):
            length = int(self.headers.get("Content-Length", 0))
            if length > 50_000_000:
                raise ValueError("request body too large")
            return self.rfile.read(length)

        def rate_limited(self):
            now_t = time.time()
            bucket = [t for t in hits.get(self.client_address[0], []) if now_t - t < 60]
            bucket.append(now_t)
            hits[self.client_address[0]] = bucket
            return len(bucket) > 600

        def session_user(self):
            auth = self.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                return eng.user_for_token(auth[7:].strip())
            return None

        def authorized(self, engine=None, write=False, action=None):
            """Local mode allows everything. With a key or session, scope is enforced.
            With require_auth, one of them is mandatory."""
            key = self.headers.get("X-Api-Key")
            user = self.session_user()
            if key:
                if engine is None:
                    return eng.connection_for_key(key) is not None
                return eng.check_key(key, engine, write)
            if user:
                if engine is None:
                    return True
                return eng.can(engine, user["username"],
                               action or ("save" if write else "read"))
            return not require_auth

        def visible_engines(self):
            engines = eng.list_engines()
            key = self.headers.get("X-Api-Key")
            user = self.session_user()
            if key:
                conn = eng.connection_for_key(key)
                if not conn:
                    return []
                allowed = {c["name"]: {a["engine"] for a in c["access"]}
                           for c in eng.list_connections() if c["id"] == conn["id"]}
                names = allowed.get(conn["name"], set())
                return [e for e in engines if e["name"] in names]
            if user:
                return [e for e in engines
                        if eng.role_of(e["name"], user["username"])]
            return [] if require_auth else engines

        def guard(self, engine=None, write=False, action=None):
            if self.authorized(engine, write, action):
                return True
            self.send_json({"error": "not authorized for this engine"}, 403)
            return False

        # ----- GET -----
        def do_GET(self):
            if self.rate_limited():
                return self.send_json({"error": "rate limited"}, 429)
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/":
                    return self.send_bytes(UI.encode(), "text/html; charset=utf-8")
                if u.path == "/api/health":
                    return self.send_json(eng.health())
                if u.path == "/api/engines":
                    return self.send_json(self.visible_engines())
                if u.path == "/api/stats":
                    if q.get("engine") and not self.guard(q["engine"]):
                        return
                    return self.send_json(eng.stats(q.get("engine")))
                if u.path == "/api/tags":
                    return self.send_json(eng.tags(q.get("engine")))
                if u.path == "/api/memories":
                    if q.get("engine") and not self.guard(q["engine"]):
                        return
                    return self.send_json(eng.list_memories(
                        q.get("engine"), limit=int(q.get("limit", 100)),
                        offset=int(q.get("offset", 0)), type=q.get("type"),
                        tag=q.get("tag"), saved_by=q.get("by"),
                        include_archived=q.get("archived") == "1"))
                if u.path.startswith("/api/memories/"):
                    mid = int(u.path.rsplit("/", 1)[1])
                    m = eng.get_memory(mid)
                    if not self.guard(m["engine"]):
                        return
                    return self.send_json(m)
                if u.path == "/api/search":
                    if q.get("engine") and not self.guard(q["engine"]):
                        return
                    return self.send_json(eng.search(
                        q.get("q", ""), q.get("engine"),
                        limit=int(q.get("limit", 10)), type=q.get("type"),
                        tag=q.get("tag")))
                if u.path == "/api/ask":
                    if q.get("engine") and not self.guard(q["engine"]):
                        return
                    return self.send_json(eng.ask(q.get("q", ""), q.get("engine")))
                if u.path == "/api/brief":
                    if not self.guard(q["engine"]):
                        return
                    return self.send_json(eng.brief(q["engine"], q.get("since")))
                if u.path == "/api/digest":
                    if not self.guard(q["engine"]):
                        return
                    return self.send_json(eng.digest(q["engine"]))
                if u.path == "/api/summary":
                    if not self.guard(q["engine"]):
                        return
                    return self.send_json(eng.summary(q["engine"], q.get("period", "day")))
                if u.path == "/api/history":
                    m = eng.get_memory(int(q["id"]))
                    if not self.guard(m["engine"]):
                        return
                    return self.send_json(eng.history(m["id"]))
                if u.path == "/api/linked":
                    return self.send_json(eng.linked(int(q["id"])))
                if u.path == "/api/similar":
                    return self.send_json(eng.similar(int(q["id"]),
                                                      int(q.get("limit", 5))))
                if u.path == "/api/members":
                    if not self.guard(q["engine"]):
                        return
                    return self.send_json(eng.members(q["engine"]))
                if u.path == "/api/connections":
                    if not self.guard():
                        return
                    return self.send_json(eng.list_connections())
                if u.path == "/api/users":
                    if not self.guard():
                        return
                    return self.send_json(eng.list_users())
                if u.path == "/api/audit":
                    if not self.guard():
                        return
                    return self.send_json(eng.audit_log(int(q.get("limit", 100))))
                if u.path == "/api/export":
                    if not self.guard(q["engine"], action="export"):
                        return
                    fmt = q.get("format", "zip")
                    if fmt == "zip":
                        return self.send_bytes(eng.export_zip(q["engine"]),
                                               "application/zip", "export.zip")
                    types = {"md": "text/markdown", "csv": "text/csv",
                             "json": "application/json"}
                    return self.send_bytes(eng.export_text(q["engine"], fmt).encode(),
                                           types.get(fmt, "text/plain"),
                                           f"export.{fmt}")
                return self.send_json({"error": "not found"}, 404)
            except KeyError as ex:
                return self.send_json({"error": str(ex)}, 404)
            except Exception as ex:
                return self.send_json({"error": str(ex)}, 400)

        # ----- POST -----
        def do_POST(self):
            if self.rate_limited():
                return self.send_json({"error": "rate limited"}, 429)
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/api/import-zip":
                    if not self.guard(q["engine"], write=True, action="import"):
                        return
                    return self.send_json(eng.import_zip(
                        q["engine"], self.raw(), q.get("by", "web")))
                if u.path == "/api/import":
                    if not self.guard(q["engine"], write=True, action="import"):
                        return
                    text = self.raw().decode("utf-8", "replace")
                    result = eng.import_text(q["engine"],
                                             q.get("filename", "note.md"), text,
                                             saved_by=q.get("by", "web"))
                    return self.send_json(
                        result if isinstance(result, dict) and "imported" in result
                        else {"imported": 1, "memory": result})
                b = self.body()
                if u.path == "/api/register":
                    if require_auth and eng.list_users() and not self.session_user():
                        return self.send_json(
                            {"error": "registration closed, ask an admin"}, 403)
                    return self.send_json(eng.create_user(
                        b["username"], b["password"], b.get("display_name")), 201)
                if u.path == "/api/login":
                    return self.send_json(eng.login(b["username"], b["password"]))
                if u.path == "/api/logout":
                    auth = self.headers.get("Authorization", "")
                    return self.send_json(eng.logout(auth[7:].strip()))
                if u.path == "/api/engines":
                    if not self.guard():
                        return
                    user = self.session_user()
                    owner = b.get("owner") or (user["username"] if user else "owner")
                    return self.send_json(
                        eng.create_engine(b["name"], b["purpose"], owner), 201)
                if u.path == "/api/engines/rename":
                    if not self.guard(b["engine"], write=True, action="manage_members"):
                        return
                    return self.send_json(eng.rename_engine(
                        b["engine"], b.get("name"), b.get("purpose")))
                if u.path == "/api/memories":
                    if not self.guard(b["engine"], write=True):
                        return
                    return self.send_json(eng.save(
                        b["engine"], b["title"], b["body"], b.get("type", "note"),
                        b.get("saved_by", "unknown"), b.get("tool", "http"),
                        b.get("tags"), importance=b.get("importance", 3),
                        source_url=b.get("source_url"),
                        pinned=bool(b.get("pinned"))), 201)
                if u.path == "/api/members":
                    if not self.guard(b["engine"], write=True, action="manage_members"):
                        return
                    return self.send_json(eng.add_member(
                        b["engine"], b["person"], b.get("role", "member")), 201)
                if u.path == "/api/connections":
                    if not self.guard():
                        return
                    return self.send_json(eng.create_connection(
                        b["name"], b["access"], b.get("expires_days")), 201)
                if u.path == "/api/revoke":
                    if not self.guard():
                        return
                    return self.send_json(eng.revoke_connection(b["id"]))
                if u.path == "/api/rotate":
                    if not self.guard():
                        return
                    return self.send_json(eng.rotate_connection(b["id"]))
                if u.path == "/api/move":
                    m = eng.get_memory(b["id"])
                    if not self.guard(m["engine"], write=True):
                        return
                    return self.send_json(eng.move(
                        b["id"], b["to_engine"], b.get("actor", "unknown"),
                        b.get("tool", "http")))
                if u.path == "/api/copy":
                    return self.send_json(eng.copy_memory(
                        b["id"], b["to_engine"], b.get("actor", "unknown"), "http"))
                if u.path == "/api/edit":
                    m = eng.get_memory(b["id"])
                    if not self.guard(m["engine"], write=True, action="edit"):
                        return
                    return self.send_json(eng.edit(
                        b["id"], b["body"], b.get("actor", "unknown"),
                        b.get("tool", "http"), title=b.get("title"),
                        type=b.get("type"), tags=b.get("tags")))
                if u.path == "/api/flags":
                    m = eng.get_memory(b["id"])
                    if not self.guard(m["engine"], write=True, action="edit"):
                        return
                    return self.send_json(eng.set_flags(
                        b["id"], pinned=b.get("pinned"), archived=b.get("archived"),
                        importance=b.get("importance"),
                        actor=b.get("actor", "web"), tool="http"))
                if u.path == "/api/revert":
                    return self.send_json(eng.revert(b["id"], b["history_id"],
                                                     b.get("actor", "web"), "http"))
                if u.path == "/api/reindex":
                    if not self.guard():
                        return
                    return self.send_json(eng.reindex_embeddings(b.get("engine")))
                if u.path == "/api/relink":
                    if not self.guard():
                        return
                    return self.send_json(eng.relink_all(b.get("engine")))
                return self.send_json({"error": "not found"}, 404)
            except KeyError as ex:
                return self.send_json({"error": str(ex)}, 404)
            except Exception as ex:
                return self.send_json({"error": str(ex)}, 400)

        def do_DELETE(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path.startswith("/api/memories/"):
                    mid = int(u.path.rsplit("/", 1)[1])
                    m = eng.get_memory(mid)
                    if not self.guard(m["engine"], write=True, action="delete_memory"):
                        return
                    return self.send_json(eng.delete_memory(mid))
                if u.path == "/api/engines":
                    if not self.guard(q["engine"], write=True, action="delete_engine"):
                        return
                    return self.send_json(eng.delete_engine(q["engine"]))
                if u.path == "/api/members":
                    if not self.guard(q["engine"], write=True, action="manage_members"):
                        return
                    return self.send_json(eng.remove_member(q["engine"], q["person"]))
                return self.send_json({"error": "not found"}, 404)
            except KeyError as ex:
                return self.send_json({"error": str(ex)}, 404)
            except Exception as ex:
                return self.send_json({"error": str(ex)}, 400)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET,POST,DELETE,OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Content-Type,X-Api-Key,Authorization")
            self.end_headers()

    return H


def mcp(eng):
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        method, rid = req.get("method"), req.get("id")
        try:
            if method == "initialize":
                result = {"protocolVersion": "2024-11-05",
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "open-context-memory",
                                         "version": "2.0.0"}}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                p = req["params"]
                result = {"content": [{"type": "text", "text": json.dumps(
                    call_tool(eng, p["name"], p.get("arguments", {})))}]}
            elif method == "ping":
                result = {}
            else:
                if rid is None:
                    continue
                print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {
                    "code": -32601, "message": "method not found"}}), flush=True)
                continue
            if rid is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}),
                      flush=True)
        except Exception as ex:
            if rid is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {
                    "code": -32000, "message": str(ex)}}), flush=True)


def demo(eng):
    eng.create_engine("Invoicing app",
                      "Code, customers and decisions for our invoicing product", "Priya")
    eng.save("Invoicing app", "Retry card payments at most three times",
             "Down from five after August disputes. Never retry a stolen card.",
             "decision", "Jon", "Cursor", tags=["billing", "payments"], pinned=True)
    eng.save("Invoicing app", "Invoices are stored in Postgres",
             "Chosen for reporting queries.", "decision", "Jon", "Claude Code",
             tags=["database"])
    eng.save("Invoicing app", "Marta Reyes is the finance contact",
             "At Contoso, prefers grouped invoices.", "person", "Priya", "Claude")
    eng.save("Invoicing app", "Ship grouped invoice export",
             "Contoso asked for monthly grouped export before renewal.",
             "task", "Priya", "Claude Code", tags=["billing"])
    print(json.dumps(eng.ask("What did we decide about card retries?"), indent=2))
    print(json.dumps(eng.brief("Invoicing app"), indent=2))
    print(json.dumps(eng.stats("Invoicing app"), indent=2))


def main(argv=None):
    p = argparse.ArgumentParser(prog="open-context-memory")
    p.add_argument("--db", default=DB)
    sub = p.add_subparsers(dest="cmd", required=True)

    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--require-auth", action="store_true")
    sub.add_parser("mcp")
    sub.add_parser("demo")
    sub.add_parser("health")
    sub.add_parser("engines")

    c = sub.add_parser("create-engine"); c.add_argument("name"); c.add_argument("purpose")
    c.add_argument("--owner", default="owner")
    s = sub.add_parser("save"); s.add_argument("engine"); s.add_argument("title")
    s.add_argument("body"); s.add_argument("--type", default="note")
    s.add_argument("--by", default="cli"); s.add_argument("--tool", default="cli")
    s.add_argument("--tags", default=""); s.add_argument("--pin", action="store_true")
    q = sub.add_parser("ask"); q.add_argument("question"); q.add_argument("--engine")
    sr = sub.add_parser("search"); sr.add_argument("query"); sr.add_argument("--engine")
    sr.add_argument("--limit", type=int, default=10)
    ls = sub.add_parser("list"); ls.add_argument("--engine"); ls.add_argument("--type")
    ls.add_argument("--limit", type=int, default=50)
    b = sub.add_parser("brief"); b.add_argument("engine"); b.add_argument("--since")
    dg = sub.add_parser("digest"); dg.add_argument("engine")
    sm = sub.add_parser("summary"); sm.add_argument("engine")
    sm.add_argument("--period", default="day", choices=["day", "week", "month", "year"])
    st = sub.add_parser("stats"); st.add_argument("--engine")
    e = sub.add_parser("export"); e.add_argument("engine")
    e.add_argument("--out", default="export.zip")
    e.add_argument("--format", default="zip", choices=["zip", "md", "csv", "json"])
    im = sub.add_parser("import"); im.add_argument("engine"); im.add_argument("file")
    im.add_argument("--by", default="cli")
    bk = sub.add_parser("backup"); bk.add_argument("path")
    rs = sub.add_parser("restore"); rs.add_argument("backup")
    ri = sub.add_parser("reindex"); ri.add_argument("--engine")
    rl = sub.add_parser("relink"); rl.add_argument("--engine")
    cu = sub.add_parser("create-user"); cu.add_argument("username"); cu.add_argument("password")
    cc = sub.add_parser("create-connection"); cc.add_argument("name")
    cc.add_argument("access", help="Engine:write,Other:read")
    sub.add_parser("connections")
    rv = sub.add_parser("revoke"); rv.add_argument("id", type=int)
    mb = sub.add_parser("add-member"); mb.add_argument("engine"); mb.add_argument("person")
    mb.add_argument("--role", default="member")
    tg = sub.add_parser("tags"); tg.add_argument("--engine")

    args = p.parse_args(argv)
    if args.cmd == "restore":
        eng = MemoryEngine.restore(args.backup, args.db)
        print(json.dumps(eng.health(), indent=2))
        return
    eng = MemoryEngine(args.db)
    out = None
    if args.cmd == "serve":
        print(f"http://{args.host}:{args.port}")
        ThreadingHTTPServer((args.host, args.port),
                            make_handler(eng, require_auth=args.require_auth or None)
                            ).serve_forever()
    elif args.cmd == "mcp":
        mcp(eng)
    elif args.cmd == "demo":
        demo(eng)
    elif args.cmd == "health":
        out = eng.health()
    elif args.cmd == "engines":
        out = eng.list_engines()
    elif args.cmd == "create-engine":
        out = eng.create_engine(args.name, args.purpose, args.owner)
    elif args.cmd == "save":
        out = eng.save(args.engine, args.title, args.body, args.type, args.by,
                       args.tool, tags=[t for t in args.tags.split(",") if t],
                       pinned=args.pin)
    elif args.cmd == "ask":
        out = eng.ask(args.question, args.engine)
    elif args.cmd == "search":
        out = eng.search(args.query, args.engine, limit=args.limit)
    elif args.cmd == "list":
        out = eng.list_memories(args.engine, limit=args.limit, type=args.type)
    elif args.cmd == "brief":
        out = eng.brief(args.engine, args.since)
    elif args.cmd == "digest":
        out = eng.digest(args.engine)
    elif args.cmd == "summary":
        out = eng.summary(args.engine, args.period)
    elif args.cmd == "stats":
        out = eng.stats(args.engine)
    elif args.cmd == "export":
        if args.format == "zip":
            open(args.out, "wb").write(eng.export_zip(args.engine))
        else:
            open(args.out, "w").write(eng.export_text(args.engine, args.format))
        print(args.out)
    elif args.cmd == "import":
        if args.file.endswith(".zip"):
            out = eng.import_zip(args.engine, open(args.file, "rb").read(), args.by)
        else:
            out = eng.import_text(args.engine, os.path.basename(args.file),
                                  open(args.file).read(), saved_by=args.by, tool="cli")
            if "imported" not in out:
                out = {"imported": 1, "title": out["title"]}
    elif args.cmd == "backup":
        out = eng.backup(args.path)
    elif args.cmd == "reindex":
        out = eng.reindex_embeddings(args.engine)
    elif args.cmd == "relink":
        out = eng.relink_all(args.engine)
    elif args.cmd == "create-user":
        out = eng.create_user(args.username, args.password)
    elif args.cmd == "create-connection":
        access = {}
        for part in args.access.split(","):
            name, _, level = part.rpartition(":")
            access[name] = level or "read"
        out = eng.create_connection(args.name, access)
    elif args.cmd == "connections":
        out = eng.list_connections()
    elif args.cmd == "revoke":
        out = eng.revoke_connection(args.id)
    elif args.cmd == "add-member":
        out = eng.add_member(args.engine, args.person, args.role)
    elif args.cmd == "tags":
        out = eng.tags(args.engine)
    if out is not None:
        print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
