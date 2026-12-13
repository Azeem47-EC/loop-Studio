from __future__ import annotations

import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


TOKEN_RE = re.compile(r"[A-Za-z0-9_.:/<>=-]{3,}")


class FailureMemory:
    """SQLite store of verified (PDK + error rule -> fix) lessons and bad snippets."""

    def __init__(self, db_path: str | Path = "data/failure_memory.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS fixes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pdk TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    rule_key TEXT NOT NULL,
                    error_summary TEXT NOT NULL,
                    fix_summary TEXT NOT NULL,
                    code_patch TEXT NOT NULL,
                    bad_snippet TEXT NOT NULL DEFAULT '',
                    uses INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(fixes)").fetchall()}
            if "bad_snippet" not in columns:
                conn.execute("ALTER TABLE fixes ADD COLUMN bad_snippet TEXT NOT NULL DEFAULT ''")
            if "uses" not in columns:
                conn.execute("ALTER TABLE fixes ADD COLUMN uses INTEGER NOT NULL DEFAULT 0")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fixes_pdk_rule ON fixes(pdk, rule_key)")
            conn.commit()

    def record_fix(
        self,
        pdk: str,
        tool: str,
        rule_key: str,
        error_summary: str,
        fix_summary: str,
        code_patch: str,
        bad_snippet: str = "",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                """
                INSERT INTO fixes
                    (pdk, tool, rule_key, error_summary, fix_summary, code_patch, bad_snippet, uses, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    pdk,
                    tool,
                    rule_key[:160],
                    error_summary[:1200],
                    fix_summary[:1200],
                    code_patch[:5000],
                    bad_snippet[:5000],
                    now,
                ),
            )
            conn.commit()

    @staticmethod
    def _tokens(text: str) -> list[str]:
        return [token.lower() for token in TOKEN_RE.findall(text)]

    @classmethod
    def _cosine(cls, left: str, right: str) -> float:
        a = Counter(cls._tokens(left))
        b = Counter(cls._tokens(right))
        if not a or not b:
            return 0.0
        dot = sum(value * b.get(key, 0) for key, value in a.items())
        norm_a = math.sqrt(sum(value * value for value in a.values()))
        norm_b = math.sqrt(sum(value * value for value in b.values()))
        return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0

    def retrieve(self, pdk: str, error_text: str, limit: int = 4) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, pdk, tool, rule_key, error_summary, fix_summary, code_patch, bad_snippet, uses "
                "FROM fixes WHERE pdk = ? ORDER BY id DESC LIMIT 200",
                (pdk,),
            ).fetchall()

        query = error_text.lower()
        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            item = dict(row)
            haystack = f"{item['rule_key']} {item['error_summary']} {item['bad_snippet']}"
            score = self._cosine(query, haystack)
            if item["rule_key"] and item["rule_key"].lower() in query:
                score += 0.75
            if score >= 0.08:
                scored.append((score, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        matches = [item for _, item in scored[:limit]]
        if matches:
            ids = [item["id"] for item in matches]
            with closing(sqlite3.connect(self.db_path)) as conn:
                conn.executemany("UPDATE fixes SET uses = uses + 1 WHERE id = ?", [(item_id,) for item_id in ids])
                conn.commit()
        return matches

    def format_for_prompt(self, pdk: str, error_text: str) -> str:
        hits = self.retrieve(pdk, error_text)
        if not hits:
            return ""
        lines = ["### Verified Past Fixes From Failure Memory (apply if relevant):"]
        for index, hit in enumerate(hits, 1):
            lines.append(
                f"{index}. [{hit['tool']} / {hit['rule_key']}] Error: {hit['error_summary']}\n"
                f"   Verified Fix: {hit['fix_summary']}\n"
                f"   Patch Snippet:\n```python\n{hit['code_patch']}\n```"
            )
        return "\n".join(lines)
