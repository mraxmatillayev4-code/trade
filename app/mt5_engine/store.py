"""SQLite saqlash qatlami. Holat faqat shu yerda saqlanadi (xotira emas).

Restart bo'lsa ham ochiq bitimlar shu bazadan qayta tiklanadi.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Iterator, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    signal_id    INTEGER PRIMARY KEY,
    symbol       TEXT NOT NULL,
    side         TEXT NOT NULL,
    sl           REAL NOT NULL,
    tp1          REAL,
    tp2          REAL,
    pip_size     REAL NOT NULL,
    entry        REAL,
    state        TEXT NOT NULL,
    outcome      TEXT,
    net_profit   REAL,
    pips         REAL,
    be_attempts  INTEGER NOT NULL DEFAULT 0,
    display_no   INTEGER NOT NULL DEFAULT 0,  -- v8: kanal signal raqami
    note         TEXT NOT NULL DEFAULT '',
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS legs (
    signal_id    INTEGER NOT NULL,
    leg          INTEGER NOT NULL,          -- 1..N (ketma-ket raqam)
    grp          INTEGER NOT NULL,          -- TP guruhi: 1 yoki 2
    comment      TEXT NOT NULL UNIQUE,      -- broker tomonidan qayta ishlatilmaydigan kalit
    state        TEXT NOT NULL,
    ticket       INTEGER,
    volume       REAL NOT NULL,
    tp           REAL NOT NULL,
    sl           REAL NOT NULL,
    open_price   REAL,
    exit_price   REAL,
    profit       REAL,
    close_reason TEXT,
    missing_ticks INTEGER NOT NULL DEFAULT 0,
    notified     INTEGER NOT NULL DEFAULT 0,   -- v7: TP kartasi yuborilganmi
    PRIMARY KEY (signal_id, leg),
    FOREIGN KEY (signal_id) REFERENCES trades(signal_id)
);
CREATE INDEX IF NOT EXISTS idx_trades_state ON trades(state);
"""


class Store:
    def __init__(self, path: str = ":memory:") -> None:
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL" if path != ":memory:" else "PRAGMA journal_mode=MEMORY")
        self._conn.executescript(SCHEMA)
        for stmt in ("ALTER TABLE legs ADD COLUMN notified INTEGER NOT NULL DEFAULT 0",
                     "ALTER TABLE trades ADD COLUMN display_no INTEGER NOT NULL DEFAULT 0"):
            try:  # v7/v8: eski bazaga ustun qo'shish (yangi bazada bu allaqachon bor)
                self._conn.execute(stmt)
            except sqlite3.OperationalError:
                pass

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    # --- trades ---------------------------------------------------------
    def insert_trade(self, **f) -> bool:
        """Yangi bitim. Agar shu signal_id bor bo'lsa False (dublikat)."""
        now = time.time()
        cols = ["signal_id", "symbol", "side", "sl", "pip_size", "state", "created_at", "updated_at"]
        vals = [f["signal_id"], f["symbol"], f["side"], f["sl"], f["pip_size"], "NEW", now, now]
        with self.tx() as c:
            cur = c.execute("SELECT 1 FROM trades WHERE signal_id=?", (f["signal_id"],))
            if cur.fetchone():
                return False
            c.execute(f"INSERT INTO trades ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        return True

    def get_trade(self, signal_id: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM trades WHERE signal_id=?", (signal_id,)).fetchone()
            return dict(r) if r else None

    def update_trade(self, signal_id: int, **f) -> None:
        f["updated_at"] = time.time()
        sets = ",".join(f"{k}=?" for k in f)
        with self.tx() as c:
            c.execute(f"UPDATE trades SET {sets} WHERE signal_id=?", (*f.values(), signal_id))

    def closed_trades(self) -> list[dict]:
        """Yopilgan savdolar (MT5 kvitansiyasi asosida) — statistika uchun."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM trades WHERE state='CLOSED' ORDER BY signal_id"
            ).fetchall()
            return [dict(r) for r in rows]

    def open_trades(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM trades WHERE state IN ('OPEN','TP1_HIT','BE_SET','BE_SKIPPED','NEEDS_REVIEW')"
                " ORDER BY signal_id"
            ).fetchall()
            return [dict(r) for r in rows]

    # --- legs -----------------------------------------------------------
    def insert_leg(self, signal_id: int, leg: int, grp: int, comment: str, volume: float,
                   tp: float, sl: float) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO legs (signal_id, leg, grp, comment, state, volume, tp, sl)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (signal_id, leg, grp, comment, "PENDING", volume, tp, sl),
            )

    def get_legs(self, signal_id: int) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM legs WHERE signal_id=? ORDER BY leg", (signal_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_leg(self, signal_id: int, leg: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM legs WHERE signal_id=? AND leg=?", (signal_id, leg)
            ).fetchone()
            return dict(r) if r else None

    def update_leg(self, signal_id: int, leg: int, **f) -> None:
        sets = ",".join(f"{k}=?" for k in f)
        with self.tx() as c:
            c.execute(f"UPDATE legs SET {sets} WHERE signal_id=? AND leg=?",
                      (*f.values(), signal_id, leg))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
