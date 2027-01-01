"""用户和训练记录的存储。

只存最少的信息：
- 用户：用户名（网站生成的编号）、昵称、头像链接、认证来源、创建时间。
  不存微信 openid / unionid 原值，只用它们的 SHA-256 摘要推出用户名。
- 训练记录：时间、动作类型、得分。不存视频，也不存分析细节。

两个实现接口相同：SQLite（本地开发和测试）、Firestore（Cloud Run 线上，免费额度内）。
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

MAX_RECORDS = 500  # 每人最多返回最近 500 条；小范围使用足够，也限制了单次读取的费用


@dataclass
class User:
    username: str
    nickname: str
    avatar: str
    source: str        # 认证来源："wechat"（微信），本地开发时为 "dev"
    created_at: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Record:
    id: str
    time: str          # ISO 8601，UTC
    technique: str
    score: int

    def to_dict(self) -> dict:
        return asdict(self)


def username_for(source: str, subject: str) -> str:
    """由登录方式和第三方用户标识推出用户名。同一个人每次登录得到同一个用户名，
    而库里只有摘要，拿不回原来的 openid。"""
    digest = hashlib.sha256(f"{source}:{subject}".encode()).hexdigest()
    return f"wy_{digest[:12]}"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Store(Protocol):
    def upsert_user(self, username: str, nickname: str, avatar: str, source: str) -> User: ...
    def get_user(self, username: str) -> User | None: ...
    def delete_user(self, username: str) -> None: ...
    def add_record(self, username: str, record: Record) -> Record: ...
    def list_records(self, username: str) -> list[Record]: ...
    def delete_record(self, username: str, record_id: str) -> bool: ...


class SQLiteStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._conn() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY, nickname TEXT NOT NULL, avatar TEXT NOT NULL,
                    source TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS records (
                    username TEXT NOT NULL, id TEXT NOT NULL, time TEXT NOT NULL,
                    technique TEXT NOT NULL, score INTEGER NOT NULL,
                    PRIMARY KEY (username, id));
            """)

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def upsert_user(self, username, nickname, avatar, source):
        with self._lock, self._conn() as c:
            row = c.execute("SELECT created_at FROM users WHERE username=?", (username,)).fetchone()
            created = row[0] if row else now_iso()
            c.execute("INSERT OR REPLACE INTO users VALUES (?,?,?,?,?)",
                      (username, nickname, avatar, source, created))
        return User(username, nickname, avatar, source, created)

    def get_user(self, username):
        with self._conn() as c:
            row = c.execute("SELECT username,nickname,avatar,source,created_at FROM users WHERE username=?",
                            (username,)).fetchone()
        return User(*row) if row else None

    def delete_user(self, username):
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM records WHERE username=?", (username,))
            c.execute("DELETE FROM users WHERE username=?", (username,))

    def add_record(self, username, record):
        with self._lock, self._conn() as c:
            c.execute("INSERT OR IGNORE INTO records VALUES (?,?,?,?,?)",
                      (username, record.id, record.time, record.technique, int(record.score)))
        return record

    def list_records(self, username):
        with self._conn() as c:
            rows = c.execute("SELECT id,time,technique,score FROM records WHERE username=? "
                             "ORDER BY time DESC LIMIT ?", (username, MAX_RECORDS)).fetchall()
        return [Record(*r) for r in rows]

    def delete_record(self, username, record_id):
        with self._lock, self._conn() as c:
            cur = c.execute("DELETE FROM records WHERE username=? AND id=?", (username, record_id))
        return cur.rowcount > 0


class FirestoreStore:
    """users/{username} 存用户，users/{username}/records/{id} 存训练记录。

    按动作筛选在服务端内存里做（每人最多读最近 500 条），这样不需要建复合索引。
    """

    def __init__(self, client=None):
        if client is None:
            from google.cloud import firestore  # 只在线上需要，本地和测试不必安装凭据
            client = firestore.Client()
        self.db = client

    def _user(self, username):
        return self.db.collection("users").document(username)

    def upsert_user(self, username, nickname, avatar, source):
        ref = self._user(username)
        snap = ref.get()
        created = (snap.to_dict() or {}).get("created_at") if snap.exists else None
        created = created or now_iso()
        ref.set({"nickname": nickname, "avatar": avatar, "source": source, "created_at": created})
        return User(username, nickname, avatar, source, created)

    def get_user(self, username):
        snap = self._user(username).get()
        if not snap.exists:
            return None
        d = snap.to_dict() or {}
        return User(username, d.get("nickname", ""), d.get("avatar", ""), d.get("source", ""),
                    d.get("created_at", ""))

    def delete_user(self, username):
        ref = self._user(username)
        while True:  # 先删子集合里的记录（每批最多 400 条），再删用户本身
            docs = list(ref.collection("records").limit(400).stream())
            if not docs:
                break
            batch = self.db.batch()
            for d in docs:
                batch.delete(d.reference)
            batch.commit()
        ref.delete()

    def add_record(self, username, record):
        data = {"time": record.time, "technique": record.technique, "score": int(record.score)}
        self._user(username).collection("records").document(record.id).set(data)
        return record

    def list_records(self, username):
        from google.cloud import firestore

        q = (self._user(username).collection("records")
             .order_by("time", direction=firestore.Query.DESCENDING).limit(MAX_RECORDS))
        out = []
        for d in q.stream():
            v = d.to_dict() or {}
            out.append(Record(d.id, v.get("time", ""), v.get("technique", ""), int(v.get("score", 0))))
        return out

    def delete_record(self, username, record_id):
        ref = self._user(username).collection("records").document(record_id)
        if not ref.get().exists:
            return False
        ref.delete()
        return True


_store: Store | None = None
_store_lock = threading.Lock()


def get_store(settings) -> Store:
    global _store
    with _store_lock:
        if _store is None:
            _store = FirestoreStore() if settings.store == "firestore" else SQLiteStore(settings.sqlite_path)
        return _store


def set_store(store: Store | None) -> None:
    """测试用：换成临时存储。"""
    global _store
    with _store_lock:
        _store = store
