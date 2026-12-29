"""CLI, HTTP API, web UI and MCP stdio server for open-context-memory."""
import argparse, json, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from engine import MemoryEngine

DB = os.environ.get("OCM_DB", "memory.db")

UI = """<!doctype html><title>Open Context Memory</title>
<style>body{font-family:system-ui;max-width:900px;margin:40px auto;padding:0 16px;background:#0d1117;color:#e6edf3}
input,textarea,select,button{padding:9px;margin:4px 0;border-radius:8px;border:1px solid #30363d;background:#161b22;color:#e6edf3;width:100%}
button{background:#238636;cursor:pointer;width:auto;padding:9px 18px}.card{border:1px solid #30363d;border-radius:12px;padding:14px;margin:10px 0}
small{color:#8b949e}</style>
<h1>One memory for your agents and your team</h1>
<p>Engines hold typed memories. Agents save through MCP or HTTP, people read the same memory here.</p>
<div class=card><h3>New engine</h3><input id=en placeholder="Engine name"><input id=ep placeholder="What is it for?">
<button onclick="post('/api/engines',{name:en.value,purpose:ep.value})">Create</button></div>
<div class=card><h3>Save a memory</h3><input id=me placeholder="Engine"><input id=mt placeholder="Title">
<select id=my><option>decision</option><option>note</option><option>person</option><option>customer</option><option>task</option><option>fact</option></select>
<textarea id=mb placeholder="Body"></textarea><button onclick="post('/api/memories',{engine:me.value,title:mt.value,body:mb.value,type:my.value,saved_by:'web',tool:'web ui'})">Save</button></div>
<div class=card><h3>Ask</h3><input id=q placeholder="What did we decide about...">
<button onclick="ask()">Ask</button><pre id=out></pre></div>
<div id=list></div>
<script>
async function post(u,b){await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});load()}
async function ask(){let r=await fetch('/api/ask?q='+encodeURIComponent(q.value));out.textContent=JSON.stringify(await r.json(),null,2)}
async function load(){let es=await(await fetch('/api/engines')).json();let ms=await(await fetch('/api/memories')).json();
list.innerHTML='<h3>Engines</h3>'+es.map(e=>`<div class=card><b>${e.name}</b><br><small>${e.purpose}</small></div>`).join('')
+'<h3>Memories</h3>'+ms.map(m=>`<div class=card><b>[${m.type}] ${m.title}</b> <small>${m.engine} · ${m.saved_by} via ${m.tool}</small><p>${m.body}</p></div>`).join('')}
load()
</script>"""

def make_handler(eng):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass
        def send_json(self, obj, code=200):
            data = json.dumps(obj).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        def body(self):
            return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        def authorized(self, engine, write=False):
            key = self.headers.get("X-Api-Key")
            return key is None or eng.check_key(key, engine, write)  # local no-key mode, key mode when supplied
        def do_GET(self):
            u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/":
                    data = UI.encode(); self.send_response(200)
                    self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(data)))
                    self.end_headers(); self.wfile.write(data)
                elif u.path == "/api/engines": self.send_json(eng.list_engines())
                elif u.path == "/api/memories": self.send_json(eng.list_memories(q.get("engine")))
                elif u.path == "/api/search": self.send_json(eng.search(q.get("q", ""), q.get("engine")))
                elif u.path == "/api/ask": self.send_json(eng.ask(q.get("q", ""), q.get("engine")))
                elif u.path == "/api/brief": self.send_json(eng.brief(q["engine"], q.get("since")))
                elif u.path == "/api/summary": self.send_json(eng.summary(q["engine"], q.get("period", "day")))
                elif u.path == "/api/connections": self.send_json(eng.list_connections())
                elif u.path == "/api/export":
                    data = eng.export_zip(q["engine"]); self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", "attachment; filename=export.zip")
                    self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
                else: self.send_json({"error": "not found"}, 404)
            except Exception as ex:
                self.send_json({"error": str(ex)}, 400)
        def do_POST(self):
            u = urlparse(self.path)
            try:
                if u.path == "/api/import-zip":
                    q = {k: v[0] for k, v in parse_qs(u.query).items()}
                    data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                    return self.send_json(eng.import_zip(q["engine"], data, q.get("by", "web")))
                b = self.body()
                if u.path == "/api/engines": self.send_json(eng.create_engine(b["name"], b["purpose"], b.get("owner", "owner")), 201)
                elif u.path == "/api/memories":
                    if not self.authorized(b["engine"], write=True): return self.send_json({"error": "key cannot write this engine"}, 403)
                    self.send_json(eng.save(b["engine"], b["title"], b["body"], b.get("type", "note"),
                                            b.get("saved_by", "unknown"), b.get("tool", "http"), b.get("tags")), 201)
                elif u.path == "/api/members": self.send_json(eng.add_member(b["engine"], b["person"], b.get("role", "member")), 201)
                elif u.path == "/api/connections": self.send_json(eng.create_connection(b["name"], b["access"]), 201)
                elif u.path == "/api/revoke": self.send_json(eng.revoke_connection(b["id"]))
                elif u.path == "/api/move": self.send_json(eng.move(b["id"], b["to_engine"], b.get("actor", "unknown"), b.get("tool", "http")))
                elif u.path == "/api/edit": self.send_json(eng.edit(b["id"], b["body"], b.get("actor", "unknown"), b.get("tool", "http")))
                else: self.send_json({"error": "not found"}, 404)
            except Exception as ex:
                self.send_json({"error": str(ex)}, 400)
    return H

TOOLS = [
    {"name": "list_engines", "description": "List memory engines and their purposes", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "save_memory", "description": "Save a typed memory to an engine", "inputSchema": {"type": "object",
        "properties": {"engine": {"type": "string"}, "title": {"type": "string"}, "body": {"type": "string"},
                       "type": {"type": "string"}, "saved_by": {"type": "string"}}, "required": ["engine", "title", "body"]}},
    {"name": "search_memory", "description": "Search memories, results name their engine", "inputSchema": {"type": "object",
        "properties": {"query": {"type": "string"}, "engine": {"type": "string"}}, "required": ["query"]}},
    {"name": "ask_memory", "description": "Ask a question, answer names its sources", "inputSchema": {"type": "object",
        "properties": {"question": {"type": "string"}, "engine": {"type": "string"}}, "required": ["question"]}},
    {"name": "get_brief", "description": "Session brief: purpose, recent memories, changes since a time", "inputSchema": {"type": "object",
        "properties": {"engine": {"type": "string"}, "since": {"type": "string"}}, "required": ["engine"]}},
]

def call_tool(eng, name, a):
    if name == "list_engines": return eng.list_engines()
    if name == "save_memory": return eng.save(a["engine"], a["title"], a["body"], a.get("type", "note"), a.get("saved_by", "agent"), "mcp")
    if name == "search_memory": return eng.search(a["query"], a.get("engine"))
    if name == "ask_memory": return eng.ask(a["question"], a.get("engine"))
    if name == "get_brief": return eng.brief(a["engine"], a.get("since"))
    raise ValueError(f"unknown tool {name}")

def mcp(eng):
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line); method = req.get("method"); rid = req.get("id")
        try:
            if method == "initialize":
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "open-context-memory", "version": "1.0.0"}}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                p = req["params"]
                result = {"content": [{"type": "text", "text": json.dumps(call_tool(eng, p["name"], p.get("arguments", {})))}]}
            elif method == "ping":
                result = {}
            else:
                if rid is None: continue
                print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}), flush=True); continue
            if rid is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}), flush=True)
        except Exception as ex:
            if rid is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": str(ex)}}), flush=True)

def main():
    p = argparse.ArgumentParser(prog="open-context-memory")
    p.add_argument("--db", default=DB)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve").add_argument("--port", type=int, default=8765)
    sub.add_parser("mcp")
    sub.add_parser("demo")
    c = sub.add_parser("create-engine"); c.add_argument("name"); c.add_argument("purpose")
    s = sub.add_parser("save"); s.add_argument("engine"); s.add_argument("title"); s.add_argument("body")
    s.add_argument("--type", default="note"); s.add_argument("--by", default="cli"); s.add_argument("--tool", default="cli")
    q = sub.add_parser("ask"); q.add_argument("question"); q.add_argument("--engine")
    b = sub.add_parser("brief"); b.add_argument("engine"); b.add_argument("--since")
    e = sub.add_parser("export"); e.add_argument("engine"); e.add_argument("--out", default="export.zip")
    args = p.parse_args()
    eng = MemoryEngine(args.db)
    if args.cmd == "serve":
        print(f"http://localhost:{args.port}")
        ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(eng)).serve_forever()
    elif args.cmd == "mcp":
        mcp(eng)
    elif args.cmd == "demo":
        eng.create_engine("Invoicing app", "Code, customers and decisions for our invoicing product", "Priya")
        eng.save("Invoicing app", "Retry card payments at most three times", "Down from five after August disputes. Never retry a stolen card.", "decision", "Jon", "Cursor")
        eng.save("Invoicing app", "Invoices are stored in Postgres", "Chosen for reporting queries.", "decision", "Jon", "Claude Code")
        eng.save("Invoicing app", "Marta Reyes is the finance contact", "At Contoso, prefers grouped invoices.", "person", "Priya", "Claude")
        print(json.dumps(eng.ask("What did we decide about card retries?"), indent=2))
        print(json.dumps(eng.brief("Invoicing app"), indent=2))
    elif args.cmd == "create-engine": print(json.dumps(eng.create_engine(args.name, args.purpose)))
    elif args.cmd == "save": print(json.dumps(eng.save(args.engine, args.title, args.body, args.type, args.by, args.tool)))
    elif args.cmd == "ask": print(json.dumps(eng.ask(args.question, args.engine), indent=2))
    elif args.cmd == "brief": print(json.dumps(eng.brief(args.engine, args.since), indent=2))
    elif args.cmd == "export":
        open(args.out, "wb").write(eng.export_zip(args.engine)); print(args.out)

if __name__ == "__main__":
    main()
