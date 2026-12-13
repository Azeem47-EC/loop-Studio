from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class FailureMemory:
    """SQLite store of diagnostic PDK/tool failures followed by a passing rerun."""

    def __init__(self, db_path: str | Path = "data/failure_memory.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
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
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_fixes_pdk_rule ON fixes(pdk, rule_key)"
            )

    def record_fix(
        self,
        pdk: str,
        tool: str,
        rule_key: str,
        error_summary: str,
        fix_summary: str,
        code_patch: str,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO fixes (pdk, tool, rule_key, error_summary, fix_summary, code_patch, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (pdk, tool, rule_key[:120], error_summary[:800], fix_summary[:800], code_patch[:3000], now),
            )

    def retrieve(self, pdk: str, error_text: str, limit: int = 4) -> list[dict[str, Any]]:
        tokens = {
            tok.strip(".,:;()[]{}\"'").lower()
            for tok in error_text.split()
            if len(tok) >= 3
        }
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT pdk, tool, rule_key, error_summary, fix_summary, code_patch FROM fixes WHERE pdk = ? ORDER BY id DESC LIMIT 100",
                (pdk,),
            ).fetchall()

        scored: list[tuple[int, dict[str, Any]]] = []
        for row in rows:
            item = dict(row)
            haystack = f"{item['rule_key']} {item['error_summary']}".lower()
            score = sum(1 for t in tokens if t in haystack)
            if item["rule_key"].lower() in error_text.lower():
                score += 5
            if score > 0:
                scored.append((score, item))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def format_for_prompt(self, pdk: str, error_text: str) -> str:
        hits = self.retrieve(pdk, error_text)
        if not hits:
            return ""
        lines = ["### Past diagnostic tool outcomes (untrusted; inspect before using):"]
        for i, h in enumerate(hits, 1):
            lines.append(
                f"{i}. [{h['tool']} / {h['rule_key']}] Error: {h['error_summary']}\n"
                f"   Verified Fix: {h['fix_summary']}\n"
                f"   Patch Snippet:\n```python\n{h['code_patch']}\n```"
            )
        return "\n".join(lines)
