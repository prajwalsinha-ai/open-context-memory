"""Core shared memory engine. Standard library only, SQLite storage.

Engines are memories with a purpose. Memories are typed, versioned, linked,
searchable by keyword and vector, and exportable without this tool.
"""
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone

from ocm import auth as authmod
from ocm.embeddings import embed, cosine, provider_info
from ocm.exporters import memory_markdown, memories_csv, memories_json, engine_markdown
from ocm.importers import parse_any
from ocm.search import hybrid_search
from ocm.summaries import group_summaries, digest as make_digest, top_terms
from ocm.text import tokens, slugify, chunk_text

TYPES = {"decision", "note", "person", "customer", "file", "task", "fact"}
ROLES = {"owner", "admin", "member", "viewer"}
MAX_TITLE = 300
MAX_BODY = 200_000


def now():
    return datetime.now(timezone.utc).isoformat()


class MemoryEngine:
    def __init__(self, db_path="memory.db"):
        self.db_path = db_path
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._schema()
        self._migrate()

    # ---------- schema ----------
    def _schema(self):
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS engines(id INTEGER PRIMARY KEY, name TEXT UNIQUE,
          purpose TEXT, created TEXT, updated TEXT);
        CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY, engine_id INTEGER,
          type TEXT, title TEXT, body TEXT, tags TEXT, saved_by TEXT, tool TEXT,
          created TEXT, updated TEXT, pinned INTEGER DEFAULT 0, archived INTEGER DEFAULT 0,
          importance INTEGER DEFAULT 3, source_url TEXT, embedding TEXT,
          UNIQUE(engine_id,title));
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, memory_id INTEGER,
          actor TEXT, tool TEXT, action TEXT, before TEXT, after TEXT, at TEXT);
        CREATE TABLE IF NOT EXISTS members(engine_id INTEGER, person TEXT, role TEXT,
          PRIMARY KEY(engine_id,person));
        CREATE TABLE IF NOT EXISTS connections(id INTEGER PRIMARY KEY, name TEXT,
          key_hash TEXT, created TEXT, last_used TEXT, revoked INTEGER DEFAULT 0,
          expires TEXT);
        CREATE TABLE IF NOT EXISTS connection_access(connection_id INTEGER,
          engine_id INTEGER, can_write INTEGER, PRIMARY KEY(connection_id,engine_id));
        CREATE TABLE IF NOT EXISTS links(a INTEGER, b INTEGER, reason TEXT,
          strength REAL DEFAULT 0, PRIMARY KEY(a,b));
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE,
          password_hash TEXT, display_name TEXT, created TEXT, disabled INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, user_id INTEGER,
          token_hash TEXT UNIQUE, created TEXT, expires TEXT, revoked INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT, action TEXT,
          engine TEXT, detail TEXT, at TEXT);
        CREATE INDEX IF NOT EXISTS idx_mem_engine ON memories(engine_id, updated DESC);
        CREATE INDEX IF NOT EXISTS idx_mem_type ON memories(engine_id, type);
        CREATE INDEX IF NOT EXISTS idx_hist_mem ON history(memory_id, id);
        """)
        self.db.commit()

    def _migrate(self):
        """Add columns to databases created by older versions."""
        wanted = {
            "engines": {"updated": "TEXT"},
            "memories": {"pinned": "INTEGER DEFAULT 0", "archived": "INTEGER DEFAULT 0",
                         "importance": "INTEGER DEFAULT 3", "source_url": "TEXT",
                         "embedding": "TEXT"},
            "connections": {"expires": "TEXT"},
            "links": {"strength": "REAL DEFAULT 0"},
        }
        for table, cols in wanted.items():
            have = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
            for col, decl in cols.items():
                if col not in have:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        self.db.commit()

    def close(self):
        self.db.close()

    def _audit(self, actor, action, engine="", detail=""):
        self.db.execute("INSERT INTO audit(actor,action,engine,detail,at) VALUES(?,?,?,?,?)",
                        (actor, action, engine, detail, now()))

    def audit_log(self, limit=100):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))]

    # ---------- engines and people ----------
    def create_engine(self, name, purpose, owner="owner"):
        name = (name or "").strip()
        if not name:
            raise ValueError("engine name is required")
        if self.db.execute("SELECT 1 FROM engines WHERE lower(name)=lower(?)", (name,)).fetchone():
            raise ValueError(f"engine already exists: {name}")
        cur = self.db.execute(
            "INSERT INTO engines(name,purpose,created,updated) VALUES(?,?,?,?)",
            (name, purpose or "", now(), now()))
        eid = cur.lastrowid
        self.db.execute("INSERT INTO members VALUES(?,?,?)", (eid, owner, "owner"))
        self._audit(owner, "create_engine", name)
        self.db.commit()
        return {"id": eid, "name": name, "purpose": purpose or ""}

    def list_engines(self):
        out = []
        for r in self.db.execute("SELECT * FROM engines ORDER BY id"):
            d = dict(r)
            d["memories"] = self.db.execute(
                "SELECT COUNT(*) FROM memories WHERE engine_id=? AND archived=0",
                (r["id"],)).fetchone()[0]
            d["members"] = self.db.execute(
                "SELECT COUNT(*) FROM members WHERE engine_id=?", (r["id"],)).fetchone()[0]
            out.append(d)
        return out

    def get_engine(self, ref):
        row = self.db.execute("SELECT * FROM engines WHERE id=? OR name=?",
                              (ref, str(ref))).fetchone()
        if not row:
            # case-insensitive name fallback
            row = self.db.execute("SELECT * FROM engines WHERE lower(name)=lower(?)",
                                  (str(ref),)).fetchone()
        if not row:
            raise KeyError(f"engine not found: {ref}")
        return dict(row)

    def rename_engine(self, engine, name=None, purpose=None, actor="owner"):
        e = self.get_engine(engine)
        new_name = (name or e["name"]).strip()
        if new_name.lower() != e["name"].lower() and self.db.execute(
                "SELECT 1 FROM engines WHERE lower(name)=lower(?)", (new_name,)).fetchone():
            raise ValueError(f"engine already exists: {new_name}")
        self.db.execute("UPDATE engines SET name=?, purpose=?, updated=? WHERE id=?",
                        (new_name, e["purpose"] if purpose is None else purpose, now(), e["id"]))
        self._audit(actor, "rename_engine", new_name)
        self.db.commit()
        return self.get_engine(e["id"])

    def add_member(self, engine, person, role="member"):
        if role not in ROLES:
            raise ValueError("role must be owner, admin, member or viewer")
        e = self.get_engine(engine)
        self.db.execute("INSERT OR REPLACE INTO members VALUES(?,?,?)", (e["id"], person, role))
        self.db.commit()
        return {"engine": e["name"], "person": person, "role": role}

    def remove_member(self, engine, person):
        e = self.get_engine(engine)
        owners = self.db.execute(
            "SELECT COUNT(*) FROM members WHERE engine_id=? AND role='owner'",
            (e["id"],)).fetchone()[0]
        row = self.db.execute("SELECT role FROM members WHERE engine_id=? AND person=?",
                              (e["id"], person)).fetchone()
        if row and row[0] == "owner" and owners <= 1:
            raise ValueError("cannot remove the only owner")
        self.db.execute("DELETE FROM members WHERE engine_id=? AND person=?", (e["id"], person))
        self.db.commit()
        return {"removed": person, "engine": e["name"]}

    def members(self, engine):
        e = self.get_engine(engine)
        return [dict(r) for r in self.db.execute(
            "SELECT person,role FROM members WHERE engine_id=? ORDER BY person", (e["id"],))]

    def role_of(self, engine, person):
        e = self.get_engine(engine)
        row = self.db.execute("SELECT role FROM members WHERE engine_id=? AND person=?",
                              (e["id"], person)).fetchone()
        return row[0] if row else None

    def can(self, engine, person, action):
        return authmod.role_allows(self.role_of(engine, person), action)

    def delete_engine(self, engine):
        e = self.get_engine(engine)
        ids = [r[0] for r in self.db.execute(
            "SELECT id FROM memories WHERE engine_id=?", (e["id"],))]
        for mid in ids:
            self.db.execute("DELETE FROM history WHERE memory_id=?", (mid,))
            self.db.execute("DELETE FROM links WHERE a=? OR b=?", (mid, mid))
        for table in ("memories", "members", "connection_access"):
            self.db.execute(f"DELETE FROM {table} WHERE engine_id=?", (e["id"],))
        self.db.execute("DELETE FROM engines WHERE id=?", (e["id"],))
        self._audit("system", "delete_engine", e["name"])
        self.db.commit()
        return {"deleted": e["name"], "memories_deleted": len(ids)}

    # ---------- users and sessions ----------
    def create_user(self, username, password, display_name=None):
        username = (username or "").strip()
        if not authmod.valid_username(username):
            raise ValueError("username must be 2 to 64 letters, numbers, . _ - @ or space")
        if not password or len(password) < 8:
            raise ValueError("password must be at least 8 characters")
        if self.db.execute("SELECT 1 FROM users WHERE lower(username)=lower(?)",
                           (username,)).fetchone():
            raise ValueError(f"user already exists: {username}")
        cur = self.db.execute(
            "INSERT INTO users(username,password_hash,display_name,created) VALUES(?,?,?,?)",
            (username, authmod.hash_password(password), display_name or username, now()))
        self.db.commit()
        return {"id": cur.lastrowid, "username": username,
                "display_name": display_name or username}

    def login(self, username, password, days=30):
        row = self.db.execute(
            "SELECT * FROM users WHERE lower(username)=lower(?) AND disabled=0",
            ((username or "").strip(),)).fetchone()
        if not row or not authmod.verify_password(password or "", row["password_hash"]):
            raise ValueError("wrong username or password")
        token = authmod.new_session_token()
        expires = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
        self.db.execute("INSERT INTO sessions(user_id,token_hash,created,expires) VALUES(?,?,?,?)",
                        (row["id"], authmod.token_hash(token), now(), expires))
        self._audit(row["username"], "login")
        self.db.commit()
        return {"token": token, "username": row["username"], "expires": expires}

    def user_for_token(self, token):
        if not token:
            return None
        row = self.db.execute(
            """SELECT u.id, u.username, u.display_name, s.expires FROM sessions s
               JOIN users u ON u.id=s.user_id
               WHERE s.token_hash=? AND s.revoked=0 AND u.disabled=0""",
            (authmod.token_hash(token),)).fetchone()
        if not row or row["expires"] <= now():
            return None
        return dict(row)

    def logout(self, token):
        self.db.execute("UPDATE sessions SET revoked=1 WHERE token_hash=?",
                        (authmod.token_hash(token or ""),))
        self.db.commit()
        return {"logged_out": True}

    def list_users(self):
        return [dict(r) for r in self.db.execute(
            "SELECT id,username,display_name,created,disabled FROM users ORDER BY id")]

    def change_password(self, username, old_password, new_password):
        row = self.db.execute("SELECT * FROM users WHERE lower(username)=lower(?)",
                              ((username or "").strip(),)).fetchone()
        if not row or not authmod.verify_password(old_password or "", row["password_hash"]):
            raise ValueError("wrong username or password")
        if not new_password or len(new_password) < 8:
            raise ValueError("password must be at least 8 characters")
        self.db.execute("UPDATE users SET password_hash=? WHERE id=?",
                        (authmod.hash_password(new_password), row["id"]))
        self.db.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (row["id"],))
        self.db.commit()
        return {"changed": row["username"]}

    # ---------- connections: API keys scoped per engine, stored hashed only ----------
    def create_connection(self, name, access, expires_days=None):
        """access: {engine_ref: 'read' or 'write'}. Returns the key once."""
        key = "ocm_" + secrets.token_urlsafe(24)
        expires = None
        if expires_days:
            expires = (datetime.now(timezone.utc) + timedelta(days=expires_days)).isoformat()
        cur = self.db.execute(
            "INSERT INTO connections(name,key_hash,created,expires) VALUES(?,?,?,?)",
            (name, hashlib.sha256(key.encode()).hexdigest(), now(), expires))
        cid = cur.lastrowid
        for ref, level in access.items():
            e = self.get_engine(ref)
            self.db.execute("INSERT INTO connection_access VALUES(?,?,?)",
                            (cid, e["id"], 1 if level == "write" else 0))
        self.db.commit()
        return {"id": cid, "name": name, "key": key, "expires": expires}

    def check_key(self, key, engine, write=False):
        row = self.db.execute(
            "SELECT * FROM connections WHERE key_hash=? AND revoked=0",
            (hashlib.sha256((key or "").encode()).hexdigest(),)).fetchone()
        if not row:
            return False
        if row["expires"] and row["expires"] <= now():
            return False
        e = self.get_engine(engine)
        acc = self.db.execute(
            "SELECT can_write FROM connection_access WHERE connection_id=? AND engine_id=?",
            (row["id"], e["id"])).fetchone()
        if not acc or (write and not acc[0]):
            return False
        self.db.execute("UPDATE connections SET last_used=? WHERE id=?", (now(), row["id"]))
        self.db.commit()
        return True

    def connection_for_key(self, key):
        row = self.db.execute(
            "SELECT id,name,expires FROM connections WHERE key_hash=? AND revoked=0",
            (hashlib.sha256((key or "").encode()).hexdigest(),)).fetchone()
        if not row or (row["expires"] and row["expires"] <= now()):
            return None
        return dict(row)

    def revoke_connection(self, cid):
        self.db.execute("UPDATE connections SET revoked=1 WHERE id=?", (cid,))
        self.db.commit()
        return {"revoked": cid}

    def rotate_connection(self, cid):
        row = self.db.execute("SELECT name FROM connections WHERE id=?", (cid,)).fetchone()
        if not row:
            raise KeyError(f"connection not found: {cid}")
        access = {}
        for r in self.db.execute(
                """SELECT e.name, a.can_write FROM connection_access a
                   JOIN engines e ON e.id=a.engine_id WHERE a.connection_id=?""", (cid,)):
            access[r[0]] = "write" if r[1] else "read"
        self.revoke_connection(cid)
        return self.create_connection(row[0], access)

    def list_connections(self):
        out = []
        for r in self.db.execute(
                "SELECT id,name,created,last_used,revoked,expires FROM connections"):
            d = dict(r)
            d["access"] = [dict(x) for x in self.db.execute(
                """SELECT e.name engine, a.can_write FROM connection_access a
                   JOIN engines e ON e.id=a.engine_id WHERE a.connection_id=?""", (r["id"],))]
            out.append(d)
        return out

    # ---------- memories ----------
    def _validate(self, title, body, type_):
        if type_ not in TYPES:
            raise ValueError(f"type must be one of {sorted(TYPES)}")
        if not (title or "").strip():
            raise ValueError("title is required")
        if len(title) > MAX_TITLE:
            raise ValueError(f"title is longer than {MAX_TITLE} characters")
        if len(body or "") > MAX_BODY:
            raise ValueError(f"body is longer than {MAX_BODY} characters")

    def save(self, engine, title, body, type="note", saved_by="unknown", tool="cli",
             tags=None, importance=3, source_url=None, pinned=False):
        self._validate(title, body, type)
        e = self.get_engine(engine)
        tags = [str(t).strip().lower() for t in (tags or []) if str(t).strip()][:20]
        importance = max(1, min(5, int(importance or 3)))
        vec, _provider = embed(title + "\n" + (body or ""))
        existing = self.db.execute(
            "SELECT * FROM memories WHERE engine_id=? AND lower(title)=lower(?)",
            (e["id"], title.strip())).fetchone()
        if existing:
            before = existing["body"]
            new_body = before if body in before else before.rstrip() + "\n" + body
            old_tags = json.loads(existing["tags"] or "[]")
            merged_tags = sorted(set(old_tags) | set(tags))
            self.db.execute(
                """UPDATE memories SET body=?, type=?, saved_by=?, tool=?, tags=?,
                   importance=?, embedding=?, updated=? WHERE id=?""",
                (new_body, type, saved_by, tool, json.dumps(merged_tags), importance,
                 json.dumps(vec), now(), existing["id"]))
            self._history(existing["id"], saved_by, tool,
                          "updated (duplicate merged)", before, new_body)
            self.db.commit()
            return {**self.get_memory(existing["id"]), "merged_duplicate": True}
        near = self._near_duplicates(e["id"], vec, title)
        cur = self.db.execute(
            """INSERT INTO memories(engine_id,type,title,body,tags,saved_by,tool,created,
               updated,pinned,importance,source_url,embedding)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (e["id"], type, title.strip(), body, json.dumps(tags), saved_by, tool,
             now(), now(), 1 if pinned else 0, importance, source_url, json.dumps(vec)))
        mid = cur.lastrowid
        self._history(mid, saved_by, tool, "created", "", body)
        self._link_related(mid, e["id"], title + " " + (body or ""), vec)
        self._audit(saved_by, "save", e["name"], title)
        self.db.commit()
        return {**self.get_memory(mid), "merged_duplicate": False,
                "near_duplicates": near}

    def _near_duplicates(self, engine_id, vec, title, threshold=0.82):
        out = []
        for r in self.db.execute(
                "SELECT id,title,embedding FROM memories WHERE engine_id=? AND embedding IS NOT NULL",
                (engine_id,)):
            try:
                other = json.loads(r["embedding"])
            except (TypeError, ValueError):
                continue
            score = cosine(vec, other)
            if score >= threshold and r["title"].lower() != title.lower():
                out.append({"id": r["id"], "title": r["title"],
                            "similarity": round(score, 3)})
        return sorted(out, key=lambda x: -x["similarity"])[:5]

    def _history(self, mid, actor, tool, action, before, after):
        self.db.execute(
            "INSERT INTO history(memory_id,actor,tool,action,before,after,at) VALUES(?,?,?,?,?,?,?)",
            (mid, actor, tool, action, before, after, now()))

    def _link_related(self, mid, engine_id, text, vec=None):
        mine = set(tokens(text))
        for r in self.db.execute(
                "SELECT id,title,body,embedding FROM memories WHERE engine_id=? AND id!=?",
                (engine_id, mid)):
            shared = mine & set(tokens(r["title"] + " " + r["body"]))
            strength = 0.0
            if vec and r["embedding"]:
                try:
                    strength = cosine(vec, json.loads(r["embedding"]))
                except (TypeError, ValueError):
                    strength = 0.0
            if len(shared) >= 2 or strength >= 0.45:
                a, b = sorted((mid, r["id"]))
                reason = ", ".join(sorted(shared)[:5]) or "similar meaning"
                self.db.execute(
                    "INSERT OR REPLACE INTO links VALUES(?,?,?,?)",
                    (a, b, reason, round(max(strength, len(shared) / 10), 3)))

    def _row(self, row):
        d = dict(row)
        d["tags"] = json.loads(d.get("tags") or "[]")
        d.pop("embedding", None)
        d["pinned"] = bool(d.get("pinned"))
        d["archived"] = bool(d.get("archived"))
        return d

    def get_memory(self, mid):
        row = self.db.execute(
            """SELECT m.*, e.name engine FROM memories m JOIN engines e ON e.id=m.engine_id
               WHERE m.id=?""", (mid,)).fetchone()
        if not row:
            raise KeyError(f"memory not found: {mid}")
        return self._row(row)

    def list_memories(self, engine=None, limit=100, offset=0, type=None, tag=None,
                      saved_by=None, tool=None, pinned=None, include_archived=False,
                      since=None, until=None):
        clauses, params = [], []
        if engine:
            clauses.append("m.engine_id=?")
            params.append(self.get_engine(engine)["id"])
        if not include_archived:
            clauses.append("m.archived=0")
        if type:
            clauses.append("m.type=?"); params.append(type)
        if saved_by:
            clauses.append("m.saved_by=?"); params.append(saved_by)
        if tool:
            clauses.append("m.tool=?"); params.append(tool)
        if pinned is not None:
            clauses.append("m.pinned=?"); params.append(1 if pinned else 0)
        if since:
            clauses.append("m.updated>?"); params.append(since)
        if until:
            clauses.append("m.updated<?"); params.append(until)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.db.execute(
            f"""SELECT m.*, e.name engine FROM memories m JOIN engines e ON e.id=m.engine_id
                {where} ORDER BY m.pinned DESC, m.updated DESC LIMIT ? OFFSET ?""",
            (*params, int(limit), int(offset)))
        out = [self._row(r) for r in rows]
        if tag:
            out = [m for m in out if tag.lower() in [t.lower() for t in m["tags"]]]
        return out

    def count_memories(self, engine=None, include_archived=False):
        if engine:
            eid = self.get_engine(engine)["id"]
            q = "SELECT COUNT(*) FROM memories WHERE engine_id=?"
            if not include_archived:
                q += " AND archived=0"
            return self.db.execute(q, (eid,)).fetchone()[0]
        q = "SELECT COUNT(*) FROM memories"
        if not include_archived:
            q += " WHERE archived=0"
        return self.db.execute(q).fetchone()[0]

    def edit(self, mid, body, actor="unknown", tool="cli", title=None, type=None, tags=None):
        m = self.get_memory(mid)
        new_title = title or m["title"]
        new_type = type or m["type"]
        self._validate(new_title, body, new_type)
        vec, _ = embed(new_title + "\n" + (body or ""))
        self.db.execute(
            "UPDATE memories SET body=?, title=?, type=?, tags=?, embedding=?, updated=? WHERE id=?",
            (body, new_title, new_type,
             json.dumps(tags) if tags is not None else json.dumps(m["tags"]),
             json.dumps(vec), now(), mid))
        self._history(mid, actor, tool, "edited", m["body"], body)
        self.db.commit()
        return self.get_memory(mid)

    def set_flags(self, mid, pinned=None, archived=None, importance=None,
                  actor="unknown", tool="cli"):
        m = self.get_memory(mid)
        self.db.execute(
            "UPDATE memories SET pinned=?, archived=?, importance=?, updated=? WHERE id=?",
            (m["pinned"] if pinned is None else (1 if pinned else 0),
             m["archived"] if archived is None else (1 if archived else 0),
             m.get("importance") or 3 if importance is None
             else max(1, min(5, int(importance))),
             now(), mid))
        self._history(mid, actor, tool,
                      f"flags pinned={pinned} archived={archived}", "", "")
        self.db.commit()
        return self.get_memory(mid)

    def move(self, mid, to_engine, actor="unknown", tool="cli"):
        e = self.get_engine(to_engine)
        clash = self.db.execute(
            "SELECT id FROM memories WHERE engine_id=? AND lower(title)=lower(?) AND id!=?",
            (e["id"], self.get_memory(mid)["title"], mid)).fetchone()
        if clash:
            raise ValueError("a memory with that title already exists in the target engine")
        self.db.execute("UPDATE memories SET engine_id=?, updated=? WHERE id=?",
                        (e["id"], now(), mid))
        self._history(mid, actor, tool, f"moved to {e['name']}", "", "")
        self.db.commit()
        return self.get_memory(mid)

    def copy_memory(self, mid, to_engine, actor="unknown", tool="cli"):
        m = self.get_memory(mid)
        return self.save(to_engine, m["title"], m["body"], m["type"], actor, tool,
                         tags=m["tags"], importance=m.get("importance") or 3)

    def delete_memory(self, mid):
        self.get_memory(mid)
        self.db.execute("DELETE FROM memories WHERE id=?", (mid,))
        self.db.execute("DELETE FROM links WHERE a=? OR b=?", (mid, mid))
        self.db.execute("DELETE FROM history WHERE memory_id=?", (mid,))
        self.db.commit()
        return {"deleted": mid}

    def history(self, mid):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM history WHERE memory_id=? ORDER BY id", (mid,))]

    def revert(self, mid, history_id, actor="unknown", tool="cli"):
        row = self.db.execute("SELECT * FROM history WHERE id=? AND memory_id=?",
                              (history_id, mid)).fetchone()
        if not row:
            raise KeyError("history entry not found")
        return self.edit(mid, row["before"], actor, tool)

    def linked(self, mid):
        out = []
        for r in self.db.execute("SELECT a,b,reason,strength FROM links WHERE a=? OR b=?",
                                 (mid, mid)):
            other = r["b"] if r["a"] == mid else r["a"]
            try:
                m = self.get_memory(other)
                out.append({"id": other, "title": m["title"], "engine": m["engine"],
                            "type": m["type"], "shared": r["reason"],
                            "strength": r["strength"]})
            except KeyError:
                pass
        return sorted(out, key=lambda x: -(x["strength"] or 0))

    def neighbors(self, mid, depth=2):
        seen, frontier, out = {mid}, [mid], []
        for level in range(1, depth + 1):
            nxt = []
            for node in frontier:
                for link in self.linked(node):
                    if link["id"] not in seen:
                        seen.add(link["id"])
                        nxt.append(link["id"])
                        out.append({**link, "depth": level})
            frontier = nxt
            if not frontier:
                break
        return out

    def relink_all(self, engine=None):
        rows = self.list_memories(engine, limit=100000, include_archived=True)
        for m in rows:
            vec = None
            row = self.db.execute("SELECT embedding FROM memories WHERE id=?",
                                  (m["id"],)).fetchone()
            if row and row[0]:
                try:
                    vec = json.loads(row[0])
                except ValueError:
                    vec = None
            self._link_related(m["id"], m["engine_id"], m["title"] + " " + m["body"], vec)
        self.db.commit()
        return {"relinked": len(rows)}

    def reindex_embeddings(self, engine=None):
        rows = self.list_memories(engine, limit=100000, include_archived=True)
        for m in rows:
            vec, _ = embed(m["title"] + "\n" + m["body"])
            self.db.execute("UPDATE memories SET embedding=? WHERE id=?",
                            (json.dumps(vec), m["id"]))
        self.db.commit()
        return {"reindexed": len(rows), "provider": provider_info()}

    # ---------- search, ask, brief, summaries ----------
    def _vectors(self, docs):
        vectors = {}
        ids = [d["id"] for d in docs]
        if not ids:
            return vectors
        marks = ",".join("?" * len(ids))
        for r in self.db.execute(
                f"SELECT id, embedding FROM memories WHERE id IN ({marks})", ids):
            if r["embedding"]:
                try:
                    vectors[r["id"]] = json.loads(r["embedding"])
                except ValueError:
                    pass
        return vectors

    def search(self, query, engine=None, limit=10, type=None, tag=None,
               saved_by=None, include_archived=False):
        docs = self.list_memories(engine, limit=100000, type=type, tag=tag,
                                  saved_by=saved_by,
                                  include_archived=include_archived)
        if not docs:
            return []
        hits, parsed = hybrid_search(docs, query, limit=100000,
                                     vectors=self._vectors(docs))
        f = parsed["filters"]
        if f.get("type"):
            hits = [h for h in hits if h["type"] == f["type"]]
        if f.get("tag"):
            hits = [h for h in hits if f["tag"] in [t.lower() for t in h["tags"]]]
        if f.get("by"):
            hits = [h for h in hits if h["saved_by"].lower() == f["by"]]
        if f.get("tool"):
            hits = [h for h in hits if h["tool"].lower() == f["tool"]]
        if f.get("engine"):
            hits = [h for h in hits if h["engine"].lower() == f["engine"]]
        return hits[:limit]

    def similar(self, mid, limit=5):
        m = self.get_memory(mid)
        row = self.db.execute("SELECT embedding FROM memories WHERE id=?", (mid,)).fetchone()
        vec = json.loads(row[0]) if row and row[0] else embed(m["title"] + m["body"])[0]
        docs = [d for d in self.list_memories(m["engine"], limit=100000) if d["id"] != mid]
        vectors = self._vectors(docs)
        scored = [{**d, "similarity": round(cosine(vec, vectors[d["id"]]), 4)}
                  for d in docs if d["id"] in vectors]
        return sorted(scored, key=lambda x: -x["similarity"])[:limit]

    def ask(self, question, engine=None, limit=5):
        hits = self.search(question, engine, limit=limit)
        if not hits:
            return {"answer": "Nothing in memory matches that yet.", "sources": [],
                    "confidence": 0.0}
        parts = [f"{h['title']}: {h['body'].strip()}" for h in hits[:3]]
        return {
            "answer": " ".join(parts),
            "confidence": round(min(1.0, hits[0]["score"]), 3),
            "sources": [{"id": h["id"], "title": h["title"], "type": h["type"],
                         "engine": h["engine"], "score": h["score"],
                         "saved_by": h["saved_by"], "tool": h["tool"],
                         "updated": h["updated"]} for h in hits],
        }

    def brief(self, engine, since=None, limit=10):
        e = self.get_engine(engine)
        rows = self.list_memories(engine, limit=100000)
        recent = [r for r in rows if not since or r["updated"] > since][:limit]
        d = make_digest(e, rows)
        return {"engine": e["name"], "purpose": e["purpose"],
                "total_memories": len(rows), "since": since,
                "pinned": d["pinned"], "decisions": d["decisions"][:5],
                "open_tasks": d["open_tasks"][:5],
                "recent": [{"id": r["id"], "type": r["type"], "title": r["title"],
                            "saved_by": r["saved_by"], "tool": r["tool"],
                            "updated": r["updated"]} for r in recent]}

    def summary(self, engine, period="day"):
        return group_summaries(self.list_memories(engine, limit=100000), period)

    def digest(self, engine):
        return make_digest(self.get_engine(engine),
                           self.list_memories(engine, limit=100000))

    def stats(self, engine=None):
        rows = self.list_memories(engine, limit=100000, include_archived=True)
        by_type, by_tool, by_person = {}, {}, {}
        for r in rows:
            by_type[r["type"]] = by_type.get(r["type"], 0) + 1
            by_tool[r["tool"]] = by_tool.get(r["tool"], 0) + 1
            by_person[r["saved_by"]] = by_person.get(r["saved_by"], 0) + 1
        return {
            "engines": len(self.list_engines()) if not engine else 1,
            "memories": len([r for r in rows if not r["archived"]]),
            "archived": len([r for r in rows if r["archived"]]),
            "pinned": len([r for r in rows if r["pinned"]]),
            "links": self.db.execute("SELECT COUNT(*) FROM links").fetchone()[0],
            "by_type": by_type, "by_tool": by_tool, "by_person": by_person,
            "top_terms": top_terms(rows),
            "embeddings": provider_info(),
            "users": len(self.list_users()),
            "connections": len([c for c in self.list_connections() if not c["revoked"]]),
        }

    def tags(self, engine=None):
        counts = {}
        for r in self.list_memories(engine, limit=100000):
            for t in r["tags"]:
                counts[t] = counts.get(t, 0) + 1
        return [{"tag": t, "count": c}
                for t, c in sorted(counts.items(), key=lambda x: -x[1])]

    # ---------- import and export ----------
    def import_text(self, engine, filename, text, saved_by="unknown", tool="upload",
                    chunk=False):
        items = parse_any(filename, text)
        saved = []
        for item in items:
            bodies = chunk_text(item["body"]) if chunk and len(item["body"]) > 1500 else [item["body"]]
            for i, body in enumerate(bodies):
                title = item["title"] if len(bodies) == 1 else f"{item['title']} (part {i + 1})"
                saved.append(self.save(engine, title, body, item.get("type", "file"),
                                       item.get("saved_by") or saved_by,
                                       item.get("tool") or tool,
                                       tags=item.get("tags") or []))
        return saved[0] if len(saved) == 1 else {"imported": len(saved), "memories": saved}

    def import_items(self, engine, items, saved_by="unknown", tool="import"):
        count = 0
        for item in items:
            self.save(engine, item["title"], item.get("body", ""),
                      item.get("type", "note"), item.get("saved_by") or saved_by,
                      item.get("tool") or tool, tags=item.get("tags") or [])
            count += 1
        return {"imported": count}

    def import_zip(self, engine, data, saved_by="unknown"):
        count, skipped = 0, []
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            # a full export restores from memories.json, preserving types and tags
            if "memories.json" in names:
                try:
                    rows = json.loads(z.read("memories.json").decode("utf-8"))
                    if isinstance(rows, dict):
                        rows = rows.get("memories", [])
                    for row in rows:
                        if row.get("title"):
                            self.save(engine, row["title"], row.get("body", ""),
                                      row.get("type", "note"),
                                      row.get("saved_by") or saved_by,
                                      row.get("tool") or "zip import",
                                      tags=row.get("tags") or [],
                                      pinned=bool(row.get("pinned")))
                            count += 1
                    return {"imported": count, "skipped": skipped, "restored": True}
                except (ValueError, UnicodeDecodeError):
                    pass
            for name in names:
                if name.endswith("/") or "__MACOSX" in name or name in ("engine.json",):
                    continue
                try:
                    text = z.read(name).decode("utf-8", "strict")
                except (UnicodeDecodeError, KeyError):
                    skipped.append(name)
                    continue
                result = self.import_text(engine, name, text, saved_by=saved_by,
                                          tool="zip upload")
                count += result.get("imported", 1) if isinstance(result, dict) else 1
        return {"imported": count, "skipped": skipped}

    def export_zip(self, engine):
        e = self.get_engine(engine)
        rows = self.list_memories(engine, limit=100000, include_archived=True)
        hist = []
        for m in rows:
            hist.extend(self.history(m["id"]))
        links = [dict(r) for r in self.db.execute("SELECT * FROM links")]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("engine.json", json.dumps(e, indent=2))
            z.writestr("memories.json", json.dumps(rows, indent=2))
            z.writestr("export.json", memories_json(e, rows, hist, links))
            z.writestr("memories.csv", memories_csv(rows))
            z.writestr("README.md", engine_markdown(e, rows))
            for m in rows:
                z.writestr(f"{m['id']}-{slugify(m['title'])}.md", memory_markdown(m))
        return buf.getvalue()

    def export_text(self, engine, fmt="md"):
        e = self.get_engine(engine)
        rows = self.list_memories(engine, limit=100000, include_archived=True)
        if fmt == "csv":
            return memories_csv(rows)
        if fmt == "json":
            return memories_json(e, rows)
        return engine_markdown(e, rows)

    # ---------- backup and restore ----------
    def backup(self, path):
        if self.db_path == ":memory:":
            dest = sqlite3.connect(path)
            self.db.backup(dest)
            dest.close()
        else:
            dest = sqlite3.connect(path)
            self.db.backup(dest)
            dest.close()
        return {"backup": path, "bytes": os.path.getsize(path)}

    @classmethod
    def restore(cls, backup_path, db_path):
        src = sqlite3.connect(backup_path)
        dest = sqlite3.connect(db_path)
        src.backup(dest)
        dest.close()
        src.close()
        return cls(db_path)

    def health(self):
        try:
            self.db.execute("SELECT 1").fetchone()
            ok = True
        except sqlite3.Error:
            ok = False
        return {"ok": ok, "engines": len(self.list_engines()),
                "memories": self.count_memories(), "embeddings": provider_info(),
                "version": "2.0.0"}
