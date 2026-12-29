"""Core shared memory engine. Standard library only, SQLite storage."""
import hashlib, io, json, math, re, secrets, sqlite3, time, zipfile
from collections import Counter
from datetime import datetime, timezone

TYPES = {"decision", "note", "person", "customer", "file", "task", "fact"}
ROLES = {"owner", "admin", "member", "viewer"}
STOP = set("the a an and or of to in is are was were for on with what did we do does how when who".split())

def now():
    return datetime.now(timezone.utc).isoformat()

def tokens(text):
    return [t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if t not in STOP and len(t) > 1]

class MemoryEngine:
    def __init__(self, db_path="memory.db"):
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS engines(id INTEGER PRIMARY KEY, name TEXT UNIQUE, purpose TEXT, created TEXT);
        CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY, engine_id INTEGER, type TEXT, title TEXT,
          body TEXT, tags TEXT, saved_by TEXT, tool TEXT, created TEXT, updated TEXT, UNIQUE(engine_id,title));
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, memory_id INTEGER, actor TEXT, tool TEXT,
          action TEXT, before TEXT, after TEXT, at TEXT);
        CREATE TABLE IF NOT EXISTS members(engine_id INTEGER, person TEXT, role TEXT, PRIMARY KEY(engine_id,person));
        CREATE TABLE IF NOT EXISTS connections(id INTEGER PRIMARY KEY, name TEXT, key_hash TEXT, created TEXT, last_used TEXT, revoked INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS connection_access(connection_id INTEGER, engine_id INTEGER, can_write INTEGER, PRIMARY KEY(connection_id,engine_id));
        CREATE TABLE IF NOT EXISTS links(a INTEGER, b INTEGER, reason TEXT, PRIMARY KEY(a,b));
        """)
        self.db.commit()

    # engines and people
    def create_engine(self, name, purpose, owner="owner"):
        cur = self.db.execute("INSERT INTO engines(name,purpose,created) VALUES(?,?,?)", (name, purpose, now()))
        eid = cur.lastrowid
        self.db.execute("INSERT INTO members VALUES(?,?,?)", (eid, owner, "owner"))
        self.db.commit()
        return {"id": eid, "name": name, "purpose": purpose}

    def list_engines(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM engines ORDER BY id")]

    def get_engine(self, ref):
        row = self.db.execute("SELECT * FROM engines WHERE id=? OR name=?", (ref, str(ref))).fetchone()
        if not row:
            raise KeyError(f"engine not found: {ref}")
        return dict(row)

    def add_member(self, engine, person, role="member"):
        if role not in ROLES:
            raise ValueError("role must be owner, admin, member or viewer")
        e = self.get_engine(engine)
        self.db.execute("INSERT OR REPLACE INTO members VALUES(?,?,?)", (e["id"], person, role))
        self.db.commit()
        return {"engine": e["name"], "person": person, "role": role}

    def members(self, engine):
        e = self.get_engine(engine)
        return [dict(r) for r in self.db.execute("SELECT person,role FROM members WHERE engine_id=?", (e["id"],))]

    def delete_engine(self, engine):
        e = self.get_engine(engine)
        ids = [r[0] for r in self.db.execute("SELECT id FROM memories WHERE engine_id=?", (e["id"],))]
        for mid in ids:
            self.db.execute("DELETE FROM history WHERE memory_id=?", (mid,))
            self.db.execute("DELETE FROM links WHERE a=? OR b=?", (mid, mid))
        for table in ("memories", "members", "connection_access"):
            self.db.execute(f"DELETE FROM {table} WHERE engine_id=?", (e["id"],))
        self.db.execute("DELETE FROM engines WHERE id=?", (e["id"],))
        self.db.commit()
        return {"deleted": e["name"]}

    # connections: API keys scoped per engine, stored hashed only
    def create_connection(self, name, access):
        """access: {engine_ref: 'read' or 'write'}. Returns the key once."""
        key = "ocm_" + secrets.token_urlsafe(24)
        cur = self.db.execute("INSERT INTO connections(name,key_hash,created) VALUES(?,?,?)",
                              (name, hashlib.sha256(key.encode()).hexdigest(), now()))
        cid = cur.lastrowid
        for ref, level in access.items():
            e = self.get_engine(ref)
            self.db.execute("INSERT INTO connection_access VALUES(?,?,?)", (cid, e["id"], 1 if level == "write" else 0))
        self.db.commit()
        return {"id": cid, "name": name, "key": key}

    def check_key(self, key, engine, write=False):
        row = self.db.execute("SELECT * FROM connections WHERE key_hash=? AND revoked=0",
                              (hashlib.sha256((key or "").encode()).hexdigest(),)).fetchone()
        if not row:
            return False
        e = self.get_engine(engine)
        acc = self.db.execute("SELECT can_write FROM connection_access WHERE connection_id=? AND engine_id=?",
                              (row["id"], e["id"])).fetchone()
        if not acc or (write and not acc[0]):
            return False
        self.db.execute("UPDATE connections SET last_used=? WHERE id=?", (now(), row["id"]))
        self.db.commit()
        return True

    def revoke_connection(self, cid):
        self.db.execute("UPDATE connections SET revoked=1 WHERE id=?", (cid,))
        self.db.commit()
        return {"revoked": cid}

    def list_connections(self):
        out = []
        for r in self.db.execute("SELECT id,name,created,last_used,revoked FROM connections"):
            d = dict(r)
            d["access"] = [dict(x) for x in self.db.execute(
                "SELECT e.name engine, a.can_write FROM connection_access a JOIN engines e ON e.id=a.engine_id WHERE a.connection_id=?", (r["id"],))]
            out.append(d)
        return out

    # memories
    def save(self, engine, title, body, type="note", saved_by="unknown", tool="cli", tags=None):
        if type not in TYPES:
            raise ValueError(f"type must be one of {sorted(TYPES)}")
        e = self.get_engine(engine)
        existing = self.db.execute("SELECT * FROM memories WHERE engine_id=? AND lower(title)=lower(?)",
                                   (e["id"], title)).fetchone()
        tags = tags or []
        if existing:
            before = existing["body"]
            new_body = before if body in before else before.rstrip() + "\n" + body
            self.db.execute("UPDATE memories SET body=?, type=?, saved_by=?, tool=?, updated=? WHERE id=?",
                            (new_body, type, saved_by, tool, now(), existing["id"]))
            self._history(existing["id"], saved_by, tool, "updated (duplicate merged)", before, new_body)
            self.db.commit()
            return {**self.get_memory(existing["id"]), "merged_duplicate": True}
        cur = self.db.execute(
            "INSERT INTO memories(engine_id,type,title,body,tags,saved_by,tool,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
            (e["id"], type, title, body, json.dumps(tags), saved_by, tool, now(), now()))
        mid = cur.lastrowid
        self._history(mid, saved_by, tool, "created", "", body)
        self._link_related(mid, e["id"], title + " " + body)
        self.db.commit()
        return {**self.get_memory(mid), "merged_duplicate": False}

    def _history(self, mid, actor, tool, action, before, after):
        self.db.execute("INSERT INTO history(memory_id,actor,tool,action,before,after,at) VALUES(?,?,?,?,?,?,?)",
                        (mid, actor, tool, action, before, after, now()))

    def _link_related(self, mid, engine_id, text):
        mine = set(tokens(text))
        for r in self.db.execute("SELECT id,title,body FROM memories WHERE engine_id=? AND id!=?", (engine_id, mid)):
            shared = mine & set(tokens(r["title"] + " " + r["body"]))
            if len(shared) >= 2:
                a, b = sorted((mid, r["id"]))
                self.db.execute("INSERT OR IGNORE INTO links VALUES(?,?,?)", (a, b, ", ".join(sorted(shared)[:5])))

    def get_memory(self, mid):
        row = self.db.execute("""SELECT m.*, e.name engine FROM memories m JOIN engines e ON e.id=m.engine_id
                                 WHERE m.id=?""", (mid,)).fetchone()
        if not row:
            raise KeyError(f"memory not found: {mid}")
        d = dict(row); d["tags"] = json.loads(d["tags"] or "[]")
        return d

    def list_memories(self, engine=None, limit=100):
        if engine:
            e = self.get_engine(engine)
            rows = self.db.execute("""SELECT m.*, e.name engine FROM memories m JOIN engines e ON e.id=m.engine_id
                                      WHERE m.engine_id=? ORDER BY m.updated DESC LIMIT ?""", (e["id"], limit))
        else:
            rows = self.db.execute("""SELECT m.*, e.name engine FROM memories m JOIN engines e ON e.id=m.engine_id
                                      ORDER BY m.updated DESC LIMIT ?""", (limit,))
        out = []
        for r in rows:
            d = dict(r); d["tags"] = json.loads(d["tags"] or "[]"); out.append(d)
        return out

    def edit(self, mid, body, actor="unknown", tool="cli"):
        m = self.get_memory(mid)
        self.db.execute("UPDATE memories SET body=?, updated=? WHERE id=?", (body, now(), mid))
        self._history(mid, actor, tool, "edited", m["body"], body)
        self.db.commit()
        return self.get_memory(mid)

    def move(self, mid, to_engine, actor="unknown", tool="cli"):
        e = self.get_engine(to_engine)
        clash = self.db.execute("SELECT id FROM memories WHERE engine_id=? AND lower(title)=lower(?) AND id!=?",
                                (e["id"], self.get_memory(mid)["title"], mid)).fetchone()
        if clash:
            raise ValueError("a memory with that title already exists in the target engine")
        self.db.execute("UPDATE memories SET engine_id=?, updated=? WHERE id=?", (e["id"], now(), mid))
        self._history(mid, actor, tool, f"moved to {e['name']}", "", "")
        self.db.commit()
        return self.get_memory(mid)

    def delete_memory(self, mid):
        self.get_memory(mid)
        self.db.execute("DELETE FROM memories WHERE id=?", (mid,))
        self.db.execute("DELETE FROM links WHERE a=? OR b=?", (mid, mid))
        self.db.commit()
        return {"deleted": mid}

    def history(self, mid):
        return [dict(r) for r in self.db.execute("SELECT * FROM history WHERE memory_id=? ORDER BY id", (mid,))]

    def linked(self, mid):
        rows = self.db.execute("SELECT a,b,reason FROM links WHERE a=? OR b=?", (mid, mid))
        out = []
        for r in rows:
            other = r["b"] if r["a"] == mid else r["a"]
            try:
                m = self.get_memory(other)
                out.append({"id": other, "title": m["title"], "engine": m["engine"], "shared": r["reason"]})
            except KeyError:
                pass
        return out

    # search and ask: BM25 style ranking, extractive answer with sources
    def search(self, query, engine=None, limit=10):
        docs = self.list_memories(engine, limit=100000)
        if not docs:
            return []
        q = tokens(query)
        doc_tokens = [tokens(d["title"] + " " + d["title"] + " " + d["body"]) for d in docs]
        avg = sum(len(t) for t in doc_tokens) / len(doc_tokens) or 1
        df = Counter()
        for t in doc_tokens:
            df.update(set(t))
        scored = []
        for d, t in zip(docs, doc_tokens):
            tf = Counter(t); score = 0.0
            for term in q:
                if term in tf:
                    idf = math.log(1 + (len(docs) - df[term] + 0.5) / (df[term] + 0.5))
                    score += idf * tf[term] * 2.2 / (tf[term] + 1.2 * (0.25 + 0.75 * len(t) / avg))
            if score > 0:
                scored.append({**d, "score": round(score, 3)})
        return sorted(scored, key=lambda x: -x["score"])[:limit]

    def ask(self, question, engine=None):
        hits = self.search(question, engine, limit=5)
        if not hits:
            return {"answer": "Nothing in memory matches that yet.", "sources": []}
        parts = [f"{h['title']}: {h['body'].strip()}" for h in hits[:3]]
        return {"answer": " ".join(parts),
                "sources": [{"id": h["id"], "title": h["title"], "type": h["type"], "engine": h["engine"]} for h in hits]}

    def brief(self, engine, since=None, limit=10):
        e = self.get_engine(engine)
        rows = self.list_memories(engine, limit=100000)
        recent = [r for r in rows if not since or r["updated"] > since][:limit]
        return {"engine": e["name"], "purpose": e["purpose"], "total_memories": len(rows),
                "since": since, "recent": [{"id": r["id"], "type": r["type"], "title": r["title"],
                "saved_by": r["saved_by"], "tool": r["tool"], "updated": r["updated"]} for r in recent]}

    def summary(self, engine, period="day"):
        rows = self.list_memories(engine, limit=100000)
        groups = {}
        for r in rows:
            day = r["created"][:10]
            if period == "month":
                key = day[:7]
            elif period == "week":
                d = datetime.fromisoformat(r["created"])
                key = f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}"
            else:
                key = day
            groups.setdefault(key, []).append(r)
        return [{"period": k, "count": len(v),
                 "text": "; ".join(f"{m['type']}: {m['title']} (by {m['saved_by']} via {m['tool']})" for m in v)}
                for k, v in sorted(groups.items(), reverse=True)]

    # files in, export out
    def import_text(self, engine, filename, text, saved_by="unknown", tool="upload"):
        return self.save(engine, filename, text[:200000], type="file", saved_by=saved_by, tool=tool)

    def import_zip(self, engine, data, saved_by="unknown"):
        count = 0
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                if name.endswith("/") or "__MACOSX" in name:
                    continue
                try:
                    text = z.read(name).decode("utf-8", "strict")
                except (UnicodeDecodeError, KeyError):
                    continue
                self.import_text(engine, name, text, saved_by=saved_by, tool="zip upload")
                count += 1
        return {"imported": count}

    def export_zip(self, engine):
        e = self.get_engine(engine)
        rows = self.list_memories(engine, limit=100000)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("engine.json", json.dumps(e, indent=2))
            z.writestr("memories.json", json.dumps(rows, indent=2))
            for m in rows:
                slug = re.sub(r"[^a-z0-9]+", "-", m["title"].lower()).strip("-") or str(m["id"])
                z.writestr(f"{m['id']}-{slug}.md",
                           f"# {m['title']}\n\nType: {m['type']}\nSaved by: {m['saved_by']} via {m['tool']}\n"
                           f"Created: {m['created']}\nUpdated: {m['updated']}\n\n{m['body']}\n")
        return buf.getvalue()
