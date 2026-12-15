"""SQLite 存储 + 核心状态机。所有渠道共用，渠道层只负责"怎么说话"。

一条收藏的生命周期：

    active ──(到期)──> asking ──看完了──> archived
       ^                 │  └──不要了──> dropped
       └────留下─────────┘  └──不理我──> expired（默认结局）
"""
import functools
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import config
from .linkparse import parse

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    channel       TEXT NOT NULL,
    chat_id       TEXT NOT NULL,
    url           TEXT NOT NULL,
    platform      TEXT,
    title         TEXT,
    raw_text      TEXT,
    status        TEXT NOT NULL DEFAULT 'active',
    keep_count    INTEGER NOT NULL DEFAULT 0,
    created_at    REAL NOT NULL,
    due_at        REAL NOT NULL,
    ask_deadline  REAL,
    closed_at     REAL,
    prompt_msg_id TEXT,
    last_reason   TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_due ON items(channel, status, due_at);

-- 等用户写"留下理由"的会话状态
CREATE TABLE IF NOT EXISTS pending_reasons (
    channel TEXT NOT NULL,
    chat_id TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    PRIMARY KEY (channel, chat_id)
);

-- 埋点：产品经理的命根子
CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER,
    channel TEXT,
    chat_id TEXT,
    type    TEXT NOT NULL,
    at      REAL NOT NULL,
    payload TEXT
);
"""


@dataclass
class Item:
    id: int
    channel: str
    chat_id: str
    url: str
    platform: str
    title: str
    raw_text: str
    status: str
    keep_count: int
    created_at: float
    due_at: float
    ask_deadline: float | None
    closed_at: float | None
    prompt_msg_id: str | None
    last_reason: str | None

    @property
    def needs_reason(self) -> bool:
        return self.keep_count >= config.REASON_REQUIRED_AFTER

    @property
    def unlock_seconds(self) -> int:
        seq = config.KEEP_UNLOCK_SECONDS
        return seq[min(self.keep_count, len(seq) - 1)]


def _locked(fn):
    """飞书端是多线程的（长连接 + 调度器 + 定时解锁），串行化数据库访问。"""
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        with self._lock:
            return fn(self, *a, **kw)
    return wrapper


class Store:
    def __init__(self, path: str = config.DB_PATH):
        self._lock = threading.RLock()
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # 两个渠道进程共用一个文件，WAL 模式避免互相锁死
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.executescript(SCHEMA)

    # —— 内部工具 ——
    def _item(self, row) -> Item | None:
        return Item(**dict(row)) if row else None

    def _log(self, item: Item | None, type_: str, payload: dict | None = None,
             channel: str | None = None, chat_id: str | None = None):
        self.db.execute(
            "INSERT INTO events(item_id, channel, chat_id, type, at, payload) VALUES (?,?,?,?,?,?)",
            (item.id if item else None,
             item.channel if item else channel,
             item.chat_id if item else chat_id,
             type_, time.time(), json.dumps(payload or {}, ensure_ascii=False)),
        )

    @_locked
    def get(self, item_id: int) -> Item | None:
        return self._item(self.db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone())

    # —— 收藏 ——
    @_locked
    def save(self, channel: str, chat_id: str, text: str) -> tuple[Item | None, bool]:
        """返回 (item, is_duplicate)。没有链接则返回 (None, False)。"""
        p = parse(text)
        if not p:
            return None, False
        dup = self.db.execute(
            "SELECT * FROM items WHERE channel=? AND chat_id=? AND url=? AND status IN ('active','asking')",
            (channel, chat_id, p.url),
        ).fetchone()
        if dup:
            return self._item(dup), True
        now = time.time()
        cur = self.db.execute(
            "INSERT INTO items(channel, chat_id, url, platform, title, raw_text, created_at, due_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (channel, chat_id, p.url, p.platform, p.title, text, now, now + config.EXPIRE_SECONDS),
        )
        item = self.get(cur.lastrowid)
        self._log(item, "saved")
        return item, False

    # —— 调度器用 ——
    @_locked
    def due_items(self, channel: str, now: float | None = None) -> list[Item]:
        now = now or time.time()
        rows = self.db.execute(
            "SELECT * FROM items WHERE channel=? AND status='active' AND due_at<=? ORDER BY due_at",
            (channel, now),
        ).fetchall()
        return [self._item(r) for r in rows]

    @_locked
    def asking_items(self, channel: str) -> list[Item]:
        rows = self.db.execute(
            "SELECT * FROM items WHERE channel=? AND status='asking'", (channel,)
        ).fetchall()
        return [self._item(r) for r in rows]

    @_locked
    def overdue_asks(self, channel: str, now: float | None = None) -> list[Item]:
        now = now or time.time()
        rows = self.db.execute(
            "SELECT * FROM items WHERE channel=? AND status='asking' AND ask_deadline<=?",
            (channel, now),
        ).fetchall()
        return [self._item(r) for r in rows]

    @_locked
    def mark_asking(self, item_id: int, prompt_msg_id: str | None):
        now = time.time()
        self.db.execute(
            "UPDATE items SET status='asking', ask_deadline=?, prompt_msg_id=? WHERE id=?",
            (now + config.GRACE_SECONDS, prompt_msg_id, item_id),
        )
        self._log(self.get(item_id), "asked")

    # —— 用户决定 ——
    @_locked
    def _close(self, item_id: int, status: str):
        self.db.execute(
            "UPDATE items SET status=?, closed_at=? WHERE id=?", (status, time.time(), item_id)
        )
        item = self.get(item_id)
        self.db.execute(
            "DELETE FROM pending_reasons WHERE channel=? AND chat_id=? AND item_id=?",
            (item.channel, item.chat_id, item_id),
        )
        self._log(item, status)
        return item

    def archive(self, item_id: int) -> Item:
        return self._close(item_id, "archived")

    def drop(self, item_id: int) -> Item:
        return self._close(item_id, "dropped")

    def expire(self, item_id: int) -> Item:
        return self._close(item_id, "expired")

    @_locked
    def keep(self, item_id: int, reason: str | None = None) -> Item:
        self.db.execute(
            "UPDATE items SET status='active', keep_count=keep_count+1, due_at=?,"
            " ask_deadline=NULL, last_reason=COALESCE(?, last_reason) WHERE id=?",
            (time.time() + config.EXPIRE_SECONDS, reason, item_id),
        )
        item = self.get(item_id)
        self._log(item, "kept", {"reason": reason, "keep_count": item.keep_count})
        return item

    # —— 等理由 ——
    @_locked
    def await_reason(self, item: Item):
        self.db.execute(
            "INSERT OR REPLACE INTO pending_reasons(channel, chat_id, item_id) VALUES (?,?,?)",
            (item.channel, item.chat_id, item.id),
        )

    @_locked
    def pop_pending_reason(self, channel: str, chat_id: str) -> Item | None:
        row = self.db.execute(
            "SELECT item_id FROM pending_reasons WHERE channel=? AND chat_id=?", (channel, chat_id)
        ).fetchone()
        if not row:
            return None
        self.db.execute(
            "DELETE FROM pending_reasons WHERE channel=? AND chat_id=?", (channel, chat_id)
        )
        item = self.get(row["item_id"])
        return item if item and item.status == "asking" else None

    # —— 查询 ——
    @_locked
    def list_open(self, channel: str, chat_id: str) -> list[Item]:
        rows = self.db.execute(
            "SELECT * FROM items WHERE channel=? AND chat_id=? AND status IN ('active','asking')"
            " ORDER BY due_at",
            (channel, chat_id),
        ).fetchall()
        return [self._item(r) for r in rows]

    @_locked
    def stats(self, channel: str, chat_id: str) -> dict:
        rows = self.db.execute(
            "SELECT status, COUNT(*) n FROM items WHERE channel=? AND chat_id=? GROUP BY status",
            (channel, chat_id),
        ).fetchall()
        s = {r["status"]: r["n"] for r in rows}
        s["total"] = sum(s.values())
        return s
