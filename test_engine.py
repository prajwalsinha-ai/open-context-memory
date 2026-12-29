import io, json, os, subprocess, sys, threading, urllib.request, zipfile
from engine import MemoryEngine
from app import make_handler, call_tool
from http.server import ThreadingHTTPServer

def eng():
    e = MemoryEngine(":memory:")
    e.create_engine("Invoicing", "Code, customers and decisions", "Priya")
    e.create_engine("Personal", "My own notes", "Priya")
    return e

def test_save_search_ask_brief():
    e = eng()
    e.save("Invoicing", "Retry card payments three times", "Never retry a stolen card.", "decision", "Jon", "Cursor")
    e.save("Invoicing", "Invoices in Postgres", "For reporting.", "decision", "Jon", "Claude Code")
    hits = e.search("card retries")
    assert hits and hits[0]["engine"] == "Invoicing"
    a = e.ask("What did we decide about card payments?")
    assert "three times" in a["answer"] and a["sources"][0]["title"].startswith("Retry")
    b = e.brief("Invoicing")
    assert b["purpose"].startswith("Code") and b["total_memories"] == 2 and len(b["recent"]) == 2

def test_duplicate_merges_and_history():
    e = eng()
    m1 = e.save("Invoicing", "Marta Reyes contact", "Finance lead.", "person", "Priya", "Claude")
    m2 = e.save("Invoicing", "marta reyes contact", "Prefers grouped invoices.", "person", "Jon", "ChatGPT")
    assert m2["merged_duplicate"] and m1["id"] == m2["id"]
    assert "grouped" in e.get_memory(m1["id"])["body"]
    assert len(e.history(m1["id"])) == 2

def test_walls_keys_roles():
    e = eng()
    e.add_member("Invoicing", "Sam", "viewer")
    assert e.members("Invoicing")[-1]["role"] == "viewer"
    c = e.create_connection("Cursor", {"Invoicing": "write", "Personal": "read"})
    assert e.check_key(c["key"], "Invoicing", write=True)
    assert e.check_key(c["key"], "Personal") and not e.check_key(c["key"], "Personal", write=True)
    e.revoke_connection(c["id"])
    assert not e.check_key(c["key"], "Invoicing")

def test_move_edit_summary_links():
    e = eng()
    m = e.save("Invoicing", "Contoso grouped invoices", "Contoso wants invoices grouped by cost centre.", "customer", "Priya", "Claude")
    e.save("Invoicing", "Contoso pricing review", "Contoso invoices pricing discussed.", "note", "Jon", "Cursor")
    assert e.linked(m["id"])
    e.edit(m["id"], "Contoso wants monthly grouped invoices.", "Jon", "Cursor")
    assert e.history(m["id"])[-1]["action"] == "edited"
    moved = e.move(m["id"], "Personal")
    assert moved["engine"] == "Personal" and len(e.history(m["id"])) >= 3
    assert e.summary("Invoicing", "day")[0]["count"] == 1

def test_zip_import_export():
    e = eng()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("notes/pricing.md", "Pro is 12 dollars")
        z.writestr("logo.png", b"\x89PNG\xff\xfe")
    assert e.import_zip("Invoicing", buf.getvalue())["imported"] == 1
    out = zipfile.ZipFile(io.BytesIO(e.export_zip("Invoicing")))
    names = out.namelist()
    assert "memories.json" in names and any(n.endswith(".md") for n in names)
    assert json.loads(out.read("memories.json"))[0]["title"] == "notes/pricing.md"

def test_mcp_tools():
    e = eng()
    assert call_tool(e, "list_engines", {})[0]["name"] == "Invoicing"
    call_tool(e, "save_memory", {"engine": "Invoicing", "title": "Use Postgres", "body": "For invoices.", "type": "decision"})
    assert call_tool(e, "search_memory", {"query": "Postgres"})[0]["title"] == "Use Postgres"
    assert call_tool(e, "get_brief", {"engine": "Invoicing"})["total_memories"] == 1

def test_http_api_and_ui():
    e = eng()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(e))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    assert "One memory" in urllib.request.urlopen(base + "/").read().decode()
    req = urllib.request.Request(base + "/api/memories", data=json.dumps(
        {"engine": "Invoicing", "title": "Ship Friday", "body": "Freeze Thursday.", "type": "decision"}).encode(),
        headers={"Content-Type": "application/json"})
    assert json.loads(urllib.request.urlopen(req).read())["title"] == "Ship Friday"
    ask = json.loads(urllib.request.urlopen(base + "/api/ask?q=ship+friday").read())
    assert ask["sources"]
    srv.shutdown()

def test_cli_demo(tmp_path):
    db = str(tmp_path / "demo.db")
    out = subprocess.run([sys.executable, "app.py", "--db", db, "demo"],
                         capture_output=True, text=True, cwd=os.path.dirname(__file__))
    assert out.returncode == 0, out.stderr
    assert "three times" in out.stdout
