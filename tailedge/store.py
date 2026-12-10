"""SQLite persistence for TailEdge Paper Trading & Paper LP Decision Log."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class PaperLogStore:
    """Thread-safe SQLite store for paper trades and simulated LP positions."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_positions (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    mint TEXT NOT NULL,
                    pool_address TEXT NOT NULL,
                    pool_name TEXT NOT NULL,
                    capital_usd REAL NOT NULL,
                    entry_price_usd REAL NOT NULL,
                    summary_json TEXT NOT NULL,
                    wallet_address TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def create_position(
        self,
        kind: str,
        symbol: str,
        mint: str,
        pool_address: str,
        pool_name: str,
        capital_usd: float,
        entry_price_usd: float,
        summary: dict[str, Any],
        wallet_address: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        pos_id = f"pos-{uuid.uuid4().hex[:8]}"
        now = _utc_now()
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO paper_positions (
                    id, kind, symbol, mint, pool_address, pool_name,
                    capital_usd, entry_price_usd, summary_json, wallet_address, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pos_id,
                    kind,
                    symbol.strip().upper(),
                    mint.strip(),
                    pool_address.strip(),
                    pool_name.strip(),
                    round(float(capital_usd), 2),
                    float(entry_price_usd),
                    json.dumps(summary),
                    wallet_address.strip(),
                    notes.strip(),
                    now,
                ),
            )
            conn.commit()
        return self.get_position(pos_id)  # type: ignore[return-value]

    def get_position(self, pos_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM paper_positions WHERE id = ?", (pos_id,)).fetchone()
        return self._row_to_dict(row) if row else None

    def list_positions(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM paper_positions ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def delete_position(self, pos_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM paper_positions WHERE id = ?", (pos_id,))
            conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["summary"] = json.loads(d.pop("summary_json", "{}"))
        except json.JSONDecodeError:
            d["summary"] = {}
        return d
