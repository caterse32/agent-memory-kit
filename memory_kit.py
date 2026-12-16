#!/usr/bin/env python3
"""agent-memory-kit — lightweight persistent memory for AI coding agents.

Zero third-party dependencies. Stores memories in SQLite and exposes both a
Python API and a CLI that agents (or humans) can call from any shell.

Quick start:
    python memory_kit.py add "This repo uses pytest, never unittest" -t testing
    python memory_kit.py search "pytest"
    python memory_kit.py context "how to run tests"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

DEFAULT_DB = os.environ.get(
    "AGENT_MEMORY_DB", str(Path.home() / ".agent-memory" / "memory.db")
)
DEFAULT_SCOPE = os.environ.get("AGENT_MEMORY_SCOPE", "project")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_tags(tags: Iterable[str] | str | None) -> str:
    if not tags:
        return ""
    if isinstance(tags, str):
        raw = re.split(r"[,;\s]+", tags)
    else:
        raw = []
        for item in tags:
            raw.extend(re.split(r"[,;\s]+", item))
    seen: list[str] = []
    for tag in raw:
        t = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff._-]", "", tag.strip().lower())
        if t and t not in seen:
            seen.append(t)
    return ",".join(sorted(seen))


def _fts_query(query: str) -> str:
    """Turn arbitrary user text into a safe FTS5 MATCH expression."""
    tokens = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", query)
    if not tokens:
        return ""
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in tokens)


class MemoryStore:
    """SQLite-backed memory store with optional FTS5 ranking."""

    def __init__(self, db_path: str | os.PathLike | None = None):
        self.db_path = str(db_path or DEFAULT_DB)
        if self.db_path != ":memory:":
            Path(self.db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    # ------------------------------------------------------------------ setup
    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '',
                scope TEXT NOT NULL DEFAULT 'project',
                source TEXT NOT NULL DEFAULT 'manual',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_memories_scope ON memories(scope);
            CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);
            """
        )
        self.has_fts = False
        try:
            cur.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    content, tags, content='memories', content_rowid='id',
                    tokenize='unicode61'
                );
                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, content, tags)
                    VALUES (new.id, new.content, new.tags);
                END;
                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, content, tags)
                    VALUES ('delete', old.id, old.content, old.tags);
                END;
                CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, content, tags)
                    VALUES ('delete', old.id, old.content, old.tags);
                    INSERT INTO memories_fts(rowid, content, tags)
                    VALUES (new.id, new.content, new.tags);
                END;
                """
            )
            # Backfill rows inserted before the FTS table existed.
            count_fts = cur.execute("SELECT count(*) FROM memories_fts").fetchone()[0]
            count_main = cur.execute("SELECT count(*) FROM memories").fetchone()[0]
            if count_main and not count_fts:
                cur.execute(
                    "INSERT INTO memories_fts(rowid, content, tags) "
                    "SELECT id, content, tags FROM memories"
                )
            self.has_fts = True
        except sqlite3.OperationalError:
            self.has_fts = False
        self.conn.commit()

    # ------------------------------------------------------------------ writes
    def add(
        self,
        content: str,
        tags: Iterable[str] | str | None = None,
        scope: str = DEFAULT_SCOPE,
        source: str = "manual",
    ) -> int:
        content = (content or "").strip()
        if not content:
            raise ValueError("memory content must not be empty")
        now = _now()
        cur = self.conn.execute(
            "INSERT INTO memories(content, tags, scope, source, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?)",
            (content, _clean_tags(tags), scope.strip() or "project", source, now, now),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def delete(self, memory_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def prune(self, days: int) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(
            timespec="seconds"
        )
        cur = self.conn.execute("DELETE FROM memories WHERE created_at < ?", (cutoff,))
        self.conn.commit()
        return cur.rowcount

    # ------------------------------------------------------------------- reads
    @staticmethod
    def _row(row: sqlite3.Row, score: float | None = None) -> dict:
        item = dict(row)
        item["tags"] = [t for t in (item.get("tags") or "").split(",") if t]
        if score is not None:
            item["score"] = score
        return item

    def get(self, memory_id: int) -> Optional[dict]:
        row = self.conn.execute(
            "SELECT * FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
        return self._row(row) if row else None

    def list(
        self,
        scope: Optional[str] = None,
        tag: Optional[str] = None,
        limit: int = 50,
    ) -> list[dict]:
        sql = "SELECT * FROM memories"
        where: list[str] = []
        params: list[object] = []
        if scope:
            where.append("scope = ?")
            params.append(scope)
        if tag:
            where.append("(',' || tags || ',') LIKE ?")
            params.append(f"%,{_clean_tags(tag)},%")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(max(1, limit))
        rows = self.conn.execute(sql, params).fetchall()
        return [self._row(r) for r in rows]

    def search(
        self,
        query: str,
        scope: Optional[str] = None,
        tag: Optional[str] = None,
        limit: int = 10,
    ) -> list[dict]:
        limit = max(1, limit)
        query = (query or "").strip()
        filters: list[str] = []
        fparams: list[object] = []
        if scope:
            filters.append("m.scope = ?")
            fparams.append(scope)
        if tag:
            filters.append("(',' || m.tags || ',') LIKE ?")
            fparams.append(f"%,{_clean_tags(tag)},%")
        where_sql = (" AND " + " AND ".join(filters)) if filters else ""

        if self.has_fts and query:
            fts = _fts_query(query)
            if fts:
                try:
                    rows = self.conn.execute(
                        f"""
                        SELECT m.*, bm25(memories_fts) AS rank
                        FROM memories_fts
                        JOIN memories m ON m.id = memories_fts.rowid
                        WHERE memories_fts MATCH ? {where_sql}
                        ORDER BY rank
                        LIMIT ?
                        """,
                        [fts, *fparams, limit],
                    ).fetchall()
                    if rows:
                        return [self._row(r, score=round(-float(r["rank"]), 4)) for r in rows]
                    # No FTS hit (common for CJK substrings): try LIKE below.
                except sqlite3.OperationalError:
                    pass

        # Fallback: LIKE search for any dialect / unusual query.
        if query:
            terms = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", query) or [query]
            like_clauses = []
            lparams: list[object] = []
            for term in terms:
                like_clauses.append("(m.content LIKE ? OR m.tags LIKE ?)")
                lparams.extend([f"%{term}%", f"%{term}%"])
            where_sql = " WHERE " + " AND ".join(like_clauses + filters)
            rows = self.conn.execute(
                f"SELECT m.* FROM memories m {where_sql} "
                "ORDER BY m.created_at DESC, m.id DESC LIMIT ?",
                [*lparams, *fparams, limit],
            ).fetchall()
            return [self._row(r, score=1.0) for r in rows]

        return self.list(scope=scope, tag=tag, limit=limit)

    def stats(self) -> dict:
        total = self.conn.execute("SELECT count(*) FROM memories").fetchone()[0]
        scopes = {
            r[0]: r[1]
            for r in self.conn.execute(
                "SELECT scope, count(*) FROM memories GROUP BY scope ORDER BY count(*) DESC"
            )
        }
        tag_counts: dict[str, int] = {}
        for (tags,) in self.conn.execute("SELECT tags FROM memories"):
            for t in (tags or "").split(","):
                if t:
                    tag_counts[t] = tag_counts.get(t, 0) + 1
        top_tags = sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
        db_bytes = (
            os.path.getsize(self.db_path)
            if self.db_path != ":memory:" and os.path.exists(self.db_path)
            else 0
        )
        return {
            "db": self.db_path,
            "db_bytes": db_bytes,
            "total": total,
            "fts5": self.has_fts,
            "scopes": scopes,
            "top_tags": [{"tag": t, "count": c} for t, c in top_tags],
        }

    # ------------------------------------------------------------- import/export
    def export(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM memories ORDER BY id ASC"
        ).fetchall()
        return [self._row(r) for r in rows]

    def import_data(self, items: Iterable[dict], skip_duplicates: bool = True) -> int:
        inserted = 0
        for item in items:
            content = str(item.get("content", "")).strip()
            if not content:
                continue
            tags = _clean_tags(item.get("tags") or "")
            scope = str(item.get("scope") or "project")
            if skip_duplicates:
                exists = self.conn.execute(
                    "SELECT 1 FROM memories WHERE content = ? AND scope = ? AND tags = ?",
                    (content, scope, tags),
                ).fetchone()
                if exists:
                    continue
            now = _now()
            self.conn.execute(
                "INSERT INTO memories(content, tags, scope, source, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (
                    content,
                    tags,
                    scope,
                    str(item.get("source") or "import"),
                    str(item.get("created_at") or now),
                    str(item.get("updated_at") or now),
                ),
            )
            inserted += 1
        self.conn.commit()
        return inserted

    # --------------------------------------------------------------- formatting
    def build_context(
        self,
        query: Optional[str] = None,
        limit: int = 8,
        scope: Optional[str] = None,
    ) -> str:
        items = (
            self.search(query, limit=limit, scope=scope)
            if query
            else self.list(limit=limit, scope=scope)
        )
        if not items:
            return "## Relevant memory (agent-memory-kit)\n- (no matching memories)"
        lines = ["## Relevant memory (agent-memory-kit)"]
        for it in items:
            tag_str = ",".join(it["tags"]) or "-"
            content = " ".join(it["content"].split())
            lines.append(
                f"- [{it['created_at'][:10]}][{it['scope']}][{tag_str}] {content}"
            )
        return "\n".join(lines)

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass


# ----------------------------------------------------------------------- CLI
def _print_table(items: list[dict]) -> None:
    if not items:
        print("(no memories)")
        return
    w = len(str(max(i["id"] for i in items)))
    for it in items:
        tags = ",".join(it["tags"]) or "-"
        score = f"  score={it['score']}" if "score" in it else ""
        print(f"#{str(it['id']).rjust(w)}  [{it['scope']}] [{tags}] {it['created_at'][:10]}{score}")
        for line in textwrap.wrap(it["content"], width=100) or [""]:
            print(f"    {line}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="memory_kit",
        description="Lightweight persistent memory for AI coding agents (SQLite + FTS5).",
    )
    p.add_argument("--db", default=DEFAULT_DB, help="SQLite database path (default: %(default)s)")
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("add", help="Store a memory")
    a.add_argument("content", nargs="+")
    a.add_argument("-t", "--tag", action="append", default=[], help="tag(s), repeatable or comma separated")
    a.add_argument("--scope", default=DEFAULT_SCOPE)
    a.add_argument("--source", default="manual")
    a.add_argument("--json", action="store_true")

    s = sub.add_parser("search", help="Full-text search memories")
    s.add_argument("query", nargs="+")
    s.add_argument("-t", "--tag")
    s.add_argument("--scope")
    s.add_argument("-n", "--limit", type=int, default=10)
    s.add_argument("--json", action="store_true")

    l = sub.add_parser("list", help="List recent memories")
    l.add_argument("--scope")
    l.add_argument("-t", "--tag")
    l.add_argument("-n", "--limit", type=int, default=20)
    l.add_argument("--json", action="store_true")

    d = sub.add_parser("delete", help="Delete one memory by id")
    d.add_argument("id", type=int)

    sub.add_parser("stats", help="Show statistics").add_argument("--json", action="store_true")

    e = sub.add_parser("export", help="Export all memories as JSON")
    e.add_argument("output", nargs="?", help="file path (default: stdout)")

    i = sub.add_parser("import", help="Import memories from JSON / JSONL")
    i.add_argument("file")

    pr = sub.add_parser("prune", help="Delete memories older than N days")
    pr.add_argument("--days", type=int, default=90)

    c = sub.add_parser("context", help="Print a prompt-ready memory block")
    c.add_argument("query", nargs="*")
    c.add_argument("--scope")
    c.add_argument("-n", "--limit", type=int, default=8)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    store = MemoryStore(args.db)
    try:
        if args.command == "add":
            content = " ".join(args.content)
            mid = store.add(content, tags=args.tag, scope=args.scope, source=args.source)
            if args.json:
                print(json.dumps(store.get(mid), ensure_ascii=False, indent=2))
            else:
                print(f"stored memory #{mid}")
        elif args.command == "search":
            items = store.search(
                " ".join(args.query),
                scope=args.scope,
                tag=args.tag,
                limit=args.limit,
            )
            if args.json:
                print(json.dumps(items, ensure_ascii=False, indent=2))
            else:
                _print_table(items)
        elif args.command == "list":
            items = store.list(scope=args.scope, tag=args.tag, limit=args.limit)
            if args.json:
                print(json.dumps(items, ensure_ascii=False, indent=2))
            else:
                _print_table(items)
        elif args.command == "delete":
            ok = store.delete(args.id)
            print(json.dumps({"deleted": ok, "id": args.id}))
            return 0 if ok else 1
        elif args.command == "stats":
            st = store.stats()
            if args.json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print(f"total: {st['total']}  fts5: {st['fts5']}  db: {st['db']} ({st['db_bytes']} bytes)")
                for scope, count in st["scopes"].items():
                    print(f"  scope {scope}: {count}")
                if st["top_tags"]:
                    print("  top tags: " + ", ".join(f"{t['tag']}({t['count']})" for t in st["top_tags"]))
        elif args.command == "export":
            data = store.export()
            text = json.dumps(data, ensure_ascii=False, indent=2)
            if args.output:
                Path(args.output).write_text(text + "\n", encoding="utf-8")
                print(f"exported {len(data)} memories -> {args.output}")
            else:
                print(text)
        elif args.command == "import":
            raw = Path(args.file).read_text(encoding="utf-8").strip()
            if not raw:
                print("empty file")
                return 1
            if raw.startswith("["):
                data = json.loads(raw)
            else:
                data = [json.loads(line) for line in raw.splitlines() if line.strip()]
            n = store.import_data(data)
            print(f"imported {n} memories")
        elif args.command == "prune":
            n = store.prune(args.days)
            print(f"pruned {n} memories older than {args.days} days")
        elif args.command == "context":
            print(
                store.build_context(
                    " ".join(args.query) if args.query else None,
                    limit=args.limit,
                    scope=args.scope,
                )
            )
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())