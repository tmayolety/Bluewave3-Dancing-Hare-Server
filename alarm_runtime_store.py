"""
Persistencia runtime de configuración de alarmas.

Separa las escrituras de configuración (inhibit/delay/category) del histórico,
para reducir riesgo de "database is locked" y tener fuente de verdad transaccional.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Dict, Any, Optional


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AlarmRuntimeStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS alarm_runtime_config (
                    alarm_id TEXT PRIMARY KEY,
                    inhibit INTEGER NOT NULL DEFAULT 0,
                    delay INTEGER NOT NULL DEFAULT 0,
                    category INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_alarm_runtime_updated_at
                ON alarm_runtime_config(updated_at DESC)
                """
            )
            conn.commit()

    def _type_to_category(self, t: Any) -> int:
        s = str(t or "").strip().lower()
        if s == "alarm":
            return 1
        if s == "warning":
            return 2
        if s == "caution":
            return 3
        return 1

    def bootstrap_from_alarms_json(self, alarms_config: Dict[str, Any]) -> None:
        """
        Carga inicial y relleno incremental desde alarms.json:
        - Si la tabla está vacía, importa todas.
        - Si faltan IDs nuevas, las agrega.
        """
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) AS n FROM alarm_runtime_config")
            row = cur.fetchone()
            total = int(row["n"]) if row else 0

            now = _utc_now_iso()
            if total == 0:
                for alarm_id, cfg in (alarms_config or {}).items():
                    if not isinstance(cfg, dict):
                        continue
                    cur.execute(
                        """
                        INSERT OR REPLACE INTO alarm_runtime_config
                        (alarm_id, inhibit, delay, category, updated_at, updated_by)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(alarm_id),
                            1 if int(cfg.get("inhibit", 0) or 0) else 0,
                            max(0, int(cfg.get("delay", 0) or 0)),
                            self._type_to_category(cfg.get("type")),
                            now,
                            "bootstrap",
                        ),
                    )
                conn.commit()
                return

            # Relleno incremental: solo IDs nuevas
            cur.execute("SELECT alarm_id FROM alarm_runtime_config")
            existing = {str(r["alarm_id"]) for r in cur.fetchall()}
            for alarm_id, cfg in (alarms_config or {}).items():
                aid = str(alarm_id)
                if aid in existing or not isinstance(cfg, dict):
                    continue
                cur.execute(
                    """
                    INSERT INTO alarm_runtime_config
                    (alarm_id, inhibit, delay, category, updated_at, updated_by)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        aid,
                        1 if int(cfg.get("inhibit", 0) or 0) else 0,
                        max(0, int(cfg.get("delay", 0) or 0)),
                        self._type_to_category(cfg.get("type")),
                        now,
                        "bootstrap-missing",
                    ),
                )
            conn.commit()

    def get_all(self) -> Dict[str, Dict[str, int]]:
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT alarm_id, inhibit, delay, category
                FROM alarm_runtime_config
                """
            )
            out: Dict[str, Dict[str, int]] = {}
            for row in cur.fetchall():
                out[str(row["alarm_id"])] = {
                    "inhibit": int(row["inhibit"] or 0),
                    "delay": int(row["delay"] or 0),
                    "category": int(row["category"] or 1),
                }
            return out

    def upsert_alarm(
        self,
        alarm_id: str,
        *,
        inhibit: Optional[int] = None,
        delay: Optional[int] = None,
        category: Optional[int] = None,
        updated_by: str = "hmi",
    ) -> None:
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT inhibit, delay, category
                FROM alarm_runtime_config
                WHERE alarm_id = ?
                """,
                (str(alarm_id),),
            )
            row = cur.fetchone()
            if row is None:
                cur_inhibit = 0
                cur_delay = 0
                cur_category = 1
            else:
                cur_inhibit = int(row["inhibit"] or 0)
                cur_delay = int(row["delay"] or 0)
                cur_category = int(row["category"] or 1)

            next_inhibit = cur_inhibit if inhibit is None else (1 if int(inhibit) else 0)
            next_delay = cur_delay if delay is None else max(0, int(delay))
            next_category = cur_category if category is None else int(category)
            if next_category not in (1, 2, 3):
                next_category = 1

            cur.execute(
                """
                INSERT INTO alarm_runtime_config
                (alarm_id, inhibit, delay, category, updated_at, updated_by)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(alarm_id) DO UPDATE SET
                    inhibit=excluded.inhibit,
                    delay=excluded.delay,
                    category=excluded.category,
                    updated_at=excluded.updated_at,
                    updated_by=excluded.updated_by
                """,
                (
                    str(alarm_id),
                    next_inhibit,
                    next_delay,
                    next_category,
                    _utc_now_iso(),
                    updated_by,
                ),
            )
            conn.commit()

