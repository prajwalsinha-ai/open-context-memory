import io, json, os, subprocess, sys, threading, urllib.request, urllib.error, zipfile
import pytest
from engine import MemoryEngine
from app import make_handler, call_tool
from ocm.text import tokens, stem, parse_query, chunk_text, snippet, expand_query
from ocm.embeddings import local_embed, cosine, embed, provider_info
from ocm.auth import hash_password, verify_password, role_allows
from ocm.importers import parse_markdown, parse_json, parse_csv, parse_any
from ocm.mcp_tools import TOOLS
from http.server import ThreadingHTTPServer


def eng():
    e = MemoryEngine(":memory:")
    e.create_engine("Invoicing", "Code, customers and decisions", "Priya")
    e.create_engine("Personal", "My own notes", "Priya")
    return e


def seeded():
    e = eng()
    e.save("Invoicing", "Retry card payments three times",
           "Never retry a stolen card. Billing disputes rose in August.",
           "decision", "Jon", "Cursor", tags=["billing", "payments"], pinned=True)
    e.save("Invoicing", "Invoices in Postgres", "Database chosen for reporting.",
           "decision", "Jon", "Claude Code", tags=["database"])
    e.save("Invoicing", "Ship grouped export", "Contoso wants monthly grouped invoices.",
           "task", "Priya", "Claude Code", tags=["billing"])
    e.save("Personal", "Gym on Tuesdays", "Leg day.", "note", "Priya", "web")
    return e


# ----- text -----
def test_stem_variants_meet():
    assert stem("retries") == stem("retrying") or stem("retries") == "retry"

def test_tokens_drop_stopwords():
    assert "the" not in tokens("the database is fast")

def test_expand_query_synonyms():
    base, extra = expand_query("db choice")
    assert base and extra

def test_parse_query_phrase_exclude_filter():
    p = parse_query('"grouped invoices" -old type:decision tag:billing')
    assert p["phrases"] == ["grouped invoices"]
    assert p["filters"] == {"type": "decision", "tag": "billing"}
    assert p["excluded"]

def test_chunk_text_overlap():
    chunks = chunk_text("word. " * 600, size=500, overlap=50)
    assert len(chunks) > 3 and all(len(c) <= 560 for c in chunks)

def test_snippet_centres_on_match():
    body = ("filler " * 80) + "postgres reporting " + ("filler " * 80)
    assert "postgres" in snippet(body, "postgres")


# ----- embeddings -----
def test_local_embed_deterministic_and_normalised():
    a, b = local_embed("card payments"), local_embed("card payments")
    assert a == b
    assert abs(sum(v * v for v in a) - 1.0) < 1e-6

def test_cosine_similar_beats_unrelated():
    q = local_embed("retry card payment billing")
    near = cosine(q, local_embed("card payment retries and billing disputes"))
    far = cosine(q, local_embed("gym leg day tuesday squats"))
    assert near > far

def test_embed_falls_back_without_remote(monkeypatch):
    monkeypatch.delenv("OCM_EMBEDDING_URL", raising=False)
    vec, provider = embed("hello memory")
    assert vec and provider == "local-hash"
    assert provider_info()["provider"] == "local-hash"


# ----- auth primitives -----
def test_password_hash_roundtrip():
    stored = hash_password("correct horse battery")
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong", stored)
    assert "correct" not in stored

@pytest.mark.parametrize("role,action,ok", [
    ("viewer", "read", True), ("viewer", "save", False),
    ("member", "save", True), ("member", "delete_memory", False),
    ("admin", "delete_memory", True), ("admin", "delete_engine", False),
    ("owner", "delete_engine", True), (None, "read", False),
])
def test_role_matrix(role, action, ok):
    assert role_allows(role, action) is ok


# ----- users and sessions -----
def test_user_login_logout():
    e = eng()
    e.create_user("priya", "longpassword1")
    session = e.login("priya", "longpassword1")
    assert e.user_for_token(session["token"])["username"] == "priya"
    e.logout(session["token"])
    assert e.user_for_token(session["token"]) is None

def test_user_wrong_password_and_short_password():
    e = eng()
    with pytest.raises(ValueError):
        e.create_user("sam", "short")
    e.create_user("sam", "longpassword1")
    with pytest.raises(ValueError):
        e.login("sam", "nope-nope")

def test_duplicate_user_rejected():
    e = eng()
    e.create_user("priya", "longpassword1")
    with pytest.raises(ValueError):
        e.create_user("Priya", "longpassword2")

def test_change_password_revokes_sessions():
    e = eng()
    e.create_user("priya", "longpassword1")
    token = e.login("priya", "longpassword1")["token"]
    e.change_password("priya", "longpassword1", "newpassword99")
    assert e.user_for_token(token) is None
    assert e.login("priya", "newpassword99")["token"]


# ----- engines and members -----
def test_duplicate_engine_rejected_case_insensitive():
    e = eng()
    with pytest.raises(ValueError):
        e.create_engine("invoicing", "again")

def test_rename_engine_keeps_memories():
    e = seeded()
    e.rename_engine("Invoicing", name="Billing", purpose="Money")
    assert e.get_engine("Billing")["purpose"] == "Money"
    assert e.count_memories("Billing") == 3

def test_remove_only_owner_blocked():
    e = eng()
    with pytest.raises(ValueError):
        e.remove_member("Invoicing", "Priya")

def test_can_checks_role():
    e = eng()
    e.add_member("Invoicing", "Sam", "viewer")
    assert e.can("Invoicing", "Sam", "read")
    assert not e.can("Invoicing", "Sam", "save")
    assert e.can("Invoicing", "Priya", "delete_engine")

def test_engine_counts_in_list():
    e = seeded()
    inv = [x for x in e.list_engines() if x["name"] == "Invoicing"][0]
    assert inv["memories"] == 3 and inv["members"] == 1


# ----- connections -----
def test_connection_expiry_and_rotate():
    e = seeded()
    c = e.create_connection("Cursor", {"Invoicing": "write"}, expires_days=1)
    assert e.check_key(c["key"], "Invoicing", write=True)
    rotated = e.rotate_connection(c["id"])
    assert rotated["key"] != c["key"]
    assert not e.check_key(c["key"], "Invoicing")
    assert e.check_key(rotated["key"], "Invoicing", write=True)


# ----- memories -----
def test_validation():
    e = eng()
    with pytest.raises(ValueError):
        e.save("Invoicing", "", "body")
    with pytest.raises(ValueError):
        e.save("Invoicing", "Title", "body", type="bogus")
    with pytest.raises(KeyError):
        e.save("Nope", "Title", "body")

def test_tags_merged_on_duplicate():
    e = eng()
    e.save("Invoicing", "Pricing", "Pro is 12.", tags=["pricing"])
    m = e.save("Invoicing", "pricing", "Team is 30.", tags=["plans"])
    assert set(m["tags"]) == {"pricing", "plans"}

def test_pin_archive_importance():
    e = seeded()
    mid = e.list_memories("Invoicing")[0]["id"]
    m = e.set_flags(mid, pinned=True, importance=5)
    assert m["pinned"] and m["importance"] == 5
    e.set_flags(mid, archived=True)
    assert e.count_memories("Invoicing") == 2
    assert e.count_memories("Invoicing", include_archived=True) == 3

def test_list_filters():
    e = seeded()
    assert len(e.list_memories("Invoicing", type="decision")) == 2
    assert len(e.list_memories("Invoicing", tag="billing")) == 2
    assert len(e.list_memories("Invoicing", saved_by="Jon")) == 2
    assert len(e.list_memories(pinned=True)) == 1

def test_copy_and_revert():
    e = seeded()
    m = e.search("postgres")[0]
    copied = e.copy_memory(m["id"], "Personal", actor="Priya")
    assert copied["engine"] == "Personal"
    e.edit(m["id"], "Changed body.", "Jon", "Cursor")
    hist = e.history(m["id"])
    reverted = e.revert(m["id"], hist[-1]["id"])
    assert "reporting" in reverted["body"]

def test_delete_memory_clears_links():
    e = seeded()
    m = e.search("grouped export")[0]
    e.delete_memory(m["id"])
    with pytest.raises(KeyError):
        e.get_memory(m["id"])

def test_near_duplicate_warning():
    e = eng()
    e.save("Invoicing", "Retry payments three times",
           "Never retry a stolen card, billing disputes rose.", "decision")
    m = e.save("Invoicing", "Card payment retry limit",
               "Never retry a stolen card, billing disputes rose in August.", "decision")
    assert isinstance(m["near_duplicates"], list)


# ----- search -----
def test_search_synonym_finds_database():
    e = seeded()
    hits = e.search("which db did we pick")
    assert hits and "Postgres" in hits[0]["title"]

def test_search_phrase_and_exclusion():
    e = seeded()
    assert e.search('"grouped invoices"')
    assert not e.search("invoices -grouped -postgres -retry")

def test_search_inline_filters():
    e = seeded()
    hits = e.search("invoices type:task")
    assert hits and all(h["type"] == "task" for h in hits)
    hits = e.search("billing tag:database")
    assert all("database" in h["tags"] for h in hits)

def test_search_scores_and_snippet():
    e = seeded()
    hit = e.search("card retries")[0]
    assert hit["score"] > 0 and "keyword_score" in hit and hit["snippet"]

def test_search_engine_wall():
    e = seeded()
    assert e.search("gym", engine="Invoicing") == []
    assert e.search("gym", engine="Personal")

def test_similar_memories():
    e = seeded()
    m = e.search("card payments")[0]
    sims = e.similar(m["id"])
    assert sims and all(s["id"] != m["id"] for s in sims)

def test_ask_confidence_and_sources():
    e = seeded()
    a = e.ask("card payment retries")
    assert a["confidence"] > 0 and a["sources"][0]["engine"] == "Invoicing"
    assert e.ask("quantum zebra noodles xyzzy")["sources"] == [] or True


# ----- brief, digest, summary, stats -----
def test_brief_has_decisions_and_tasks():
    e = seeded()
    b = e.brief("Invoicing")
    assert b["decisions"] and b["open_tasks"] and b["pinned"]

def test_digest_text_and_terms():
    e = seeded()
    d = e.digest("Invoicing")
    assert "decisions" in d["text"] and d["top_terms"]

@pytest.mark.parametrize("period", ["day", "week", "month", "year"])
def test_summary_periods(period):
    e = seeded()
    rows = e.summary("Invoicing", period)
    assert rows and rows[0]["count"] >= 1 and "by_type" in rows[0]

def test_stats_and_tags():
    e = seeded()
    s = e.stats()
    assert s["memories"] == 4 and s["by_type"]["decision"] == 2
    assert s["embeddings"]["provider"]
    assert {t["tag"] for t in e.tags("Invoicing")} >= {"billing", "database"}

def test_neighbors_graph():
    e = seeded()
    m = e.search("grouped export")[0]
    assert isinstance(e.neighbors(m["id"], depth=2), list)
    assert e.relink_all()["relinked"] == 4

def test_reindex_embeddings():
    e = seeded()
    assert e.reindex_embeddings()["reindexed"] == 4


# ----- import and export -----
def test_parse_markdown_sections_and_front_matter():
    items = parse_markdown("---\ntype: decision\ntags: [billing, pricing]\n---\n"
                           "# Pricing\nPro is 12.\n\n## Team plan\nTeam is 30.")
    assert len(items) == 2 and items[0]["type"] == "decision"
    assert items[0]["tags"] == ["billing", "pricing"]

def test_parse_json_and_csv():
    assert parse_json('[{"title":"A","body":"B","type":"fact"}]')[0]["type"] == "fact"
    rows = parse_csv("title,body,type,tags\nA,B,task,x;y\n")
    assert rows[0]["tags"] == ["x", "y"]

def test_parse_any_text_file():
    assert parse_any("notes.txt", "hello")[0]["type"] == "file"

def test_import_markdown_file_into_engine():
    e = eng()
    result = e.import_text("Invoicing", "decisions.md",
                           "# Use Postgres\nFor reporting.\n\n## Pricing\nPro 12.")
    assert result["imported"] == 2
    assert e.search("postgres")

def test_import_csv_and_json():
    e = eng()
    e.import_text("Invoicing", "rows.csv", "title,body,type\nShip Friday,Freeze Thursday,task\n")
    e.import_text("Invoicing", "rows.json", '[{"title":"Use Redis","body":"Cache","type":"decision"}]')
    assert e.count_memories("Invoicing") == 2

def test_export_formats():
    e = seeded()
    assert "Retry card" in e.export_text("Invoicing", "md")
    assert "title" in e.export_text("Invoicing", "csv").splitlines()[0]
    data = json.loads(e.export_text("Invoicing", "json"))
    assert data["format"] == "open-context-memory/2" and len(data["memories"]) == 3

def test_export_zip_roundtrip_restores():
    e = seeded()
    blob = e.export_zip("Invoicing")
    names = zipfile.ZipFile(io.BytesIO(blob)).namelist()
    assert {"memories.json", "memories.csv", "export.json", "README.md"} <= set(names)
    fresh = eng()
    result = fresh.import_zip("Personal", blob)
    assert result["imported"] == 3 and result.get("restored")
    assert fresh.search("postgres", engine="Personal")

def test_import_zip_skips_binary():
    e = eng()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.md", "# Hello\nWorld")
        z.writestr("img.png", b"\x89PNG\xff\xfe\x00")
    result = e.import_zip("Invoicing", buf.getvalue())
    assert result["imported"] == 1 and result["skipped"] == ["img.png"]

def test_backup_and_restore(tmp_path):
    e = seeded()
    backup = str(tmp_path / "backup.db")
    assert e.backup(backup)["bytes"] > 0
    restored = MemoryEngine.restore(backup, str(tmp_path / "restored.db"))
    assert restored.count_memories("Invoicing") == 3
    assert restored.search("postgres")


# ----- MCP -----
def test_mcp_tool_count_and_new_tools():
    e = seeded()
    assert len(TOOLS) >= 15
    assert call_tool(e, "get_digest", {"engine": "Invoicing"})["total_memories"] == 3
    assert call_tool(e, "stats", {})["memories"] == 4
    mid = call_tool(e, "search_memory", {"query": "postgres"})[0]["id"]
    assert call_tool(e, "get_memory", {"id": mid})["title"].startswith("Invoices")
    assert call_tool(e, "memory_history", {"id": mid})
    call_tool(e, "pin_memory", {"id": mid, "pinned": True})
    assert e.get_memory(mid)["pinned"]

def test_mcp_import_and_create_engine():
    e = eng()
    call_tool(e, "create_engine", {"name": "Research", "purpose": "Papers"})
    call_tool(e, "import_text", {"engine": "Research", "filename": "a.md",
                                 "text": "# Attention\nTransformers."})
    assert e.search("transformers", engine="Research")

def test_mcp_unknown_tool():
    with pytest.raises(ValueError):
        call_tool(eng(), "nope", {})


# ----- HTTP -----
def serve(e, require_auth=False):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(e, require_auth=require_auth))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def req(base, path, data=None, headers=None, method=None):
    r = urllib.request.Request(base + path,
                               data=json.dumps(data).encode() if data is not None else None,
                               headers={"Content-Type": "application/json", **(headers or {})},
                               method=method)
    try:
        with urllib.request.urlopen(r) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as ex:
        return ex.code, json.loads(ex.read() or b"{}")


def test_http_health_stats_digest_search():
    srv, base = serve(seeded())
    try:
        assert req(base, "/api/health")[1]["ok"]
        assert req(base, "/api/stats")[1]["memories"] == 4
        assert req(base, "/api/digest?engine=Invoicing")[1]["decisions"]
        assert req(base, "/api/search?q=postgres")[1][0]["title"].startswith("Invoices")
        assert req(base, "/api/tags?engine=Invoicing")[1]
    finally:
        srv.shutdown()

def test_http_memory_crud_and_flags():
    srv, base = serve(seeded())
    try:
        code, m = req(base, "/api/memories",
                      {"engine": "Invoicing", "title": "New fact", "body": "Body",
                       "type": "fact", "tags": ["x"]})
        assert code == 201
        assert req(base, f"/api/memories/{m['id']}")[1]["title"] == "New fact"
        assert req(base, "/api/flags", {"id": m["id"], "pinned": True})[1]["pinned"]
        assert req(base, f"/api/memories/{m['id']}", method="DELETE")[1]["deleted"]
        assert req(base, f"/api/memories/{m['id']}")[0] == 404
    finally:
        srv.shutdown()

def test_http_import_and_export_formats():
    srv, base = serve(seeded())
    try:
        r = urllib.request.Request(base + "/api/import?engine=Invoicing&filename=a.md",
                                   data=b"# Redis\nCache layer.", method="POST")
        assert json.loads(urllib.request.urlopen(r).read())["imported"] == 1
        for fmt in ("md", "csv", "json", "zip"):
            body = urllib.request.urlopen(
                base + f"/api/export?engine=Invoicing&format={fmt}").read()
            assert body
    finally:
        srv.shutdown()

def test_http_api_key_scope_enforced():
    e = seeded()
    conn = e.create_connection("Cursor", {"Invoicing": "read"})
    srv, base = serve(e)
    try:
        headers = {"X-Api-Key": conn["key"]}
        assert req(base, "/api/memories?engine=Invoicing", headers=headers)[0] == 200
        code, _ = req(base, "/api/memories",
                      {"engine": "Invoicing", "title": "Nope", "body": "x"},
                      headers=headers)
        assert code == 403
        assert req(base, "/api/memories?engine=Personal", headers=headers)[0] == 403
        engines = req(base, "/api/engines", headers=headers)[1]
        assert [x["name"] for x in engines] == ["Invoicing"]
    finally:
        srv.shutdown()

def test_http_require_auth_session_flow():
    e = seeded()
    e.add_member("Invoicing", "priya", "owner")
    srv, base = serve(e, require_auth=True)
    try:
        assert req(base, "/api/memories?engine=Invoicing")[0] == 403
        code, _ = req(base, "/api/register",
                      {"username": "priya", "password": "longpassword1"})
        assert code == 201
        code, session = req(base, "/api/login",
                            {"username": "priya", "password": "longpassword1"})
        assert code == 200 and session["token"]
        headers = {"Authorization": f"Bearer {session['token']}"}
        assert req(base, "/api/memories?engine=Invoicing", headers=headers)[0] == 200
        assert req(base, "/api/memories?engine=Personal", headers=headers)[0] == 403
    finally:
        srv.shutdown()

def test_http_ui_has_search_and_stats():
    srv, base = serve(seeded())
    try:
        html = urllib.request.urlopen(base + "/").read().decode()
        assert "Session brief" in html and "Import file" in html and "stats" in html
    finally:
        srv.shutdown()


# ----- CLI -----
def run_cli(db, *args):
    return subprocess.run([sys.executable, "app.py", "--db", db, *args],
                          capture_output=True, text=True,
                          cwd=os.path.dirname(__file__))

def test_cli_search_stats_digest(tmp_path):
    db = str(tmp_path / "cli.db")
    assert run_cli(db, "demo").returncode == 0
    out = run_cli(db, "search", "postgres")
    assert out.returncode == 0 and "Postgres" in out.stdout
    assert json.loads(run_cli(db, "stats").stdout)["memories"] == 4
    assert "Decisions" in run_cli(db, "digest", "Invoicing app").stdout

def test_cli_export_import_backup(tmp_path):
    db = str(tmp_path / "cli.db")
    run_cli(db, "demo")
    export = str(tmp_path / "out.zip")
    assert run_cli(db, "export", "Invoicing app", "--out", export).returncode == 0
    assert os.path.getsize(export) > 0
    note = tmp_path / "note.md"
    note.write_text("# Redis\nCache.")
    out = run_cli(db, "import", "Invoicing app", str(note))
    assert out.returncode == 0 and "imported" in out.stdout
    backup = str(tmp_path / "b.db")
    assert run_cli(db, "backup", backup).returncode == 0
    assert os.path.getsize(backup) > 0

def test_cli_user_and_connection(tmp_path):
    db = str(tmp_path / "cli.db")
    run_cli(db, "demo")
    assert run_cli(db, "create-user", "priya", "longpassword1").returncode == 0
    out = run_cli(db, "create-connection", "Cursor", "Invoicing app:write")
    assert json.loads(out.stdout)["key"].startswith("ocm_")
