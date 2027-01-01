"""存储契约测试：SQLite 和 Firestore 两个实现行为一致。

Firestore 用一个只实现本项目用到的那部分接口的内存替身（集合/文档/子集合、按时间倒序、
分批删除），验证调用方式；真实的 Firestore 只能在部署后验证。
"""

import pytest

from weiyu.store import FirestoreStore, Record, SQLiteStore, username_for


# ---------- 内存版 Firestore 替身 ----------

class _Snap:
    def __init__(self, ref, data):
        self.reference, self.id, self._data = ref, ref.id, data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _Doc:
    def __init__(self, db, path):
        self.db, self.path, self.id = db, path, path[-1]

    def get(self):
        return _Snap(self, self.db.data.get(self.path))

    def set(self, data):
        self.db.data[self.path] = dict(data)

    def delete(self):
        self.db.data.pop(self.path, None)

    def collection(self, name):
        return _Coll(self.db, self.path + (name,))


class _Coll:
    def __init__(self, db, path, order=None, desc=False, n=None):
        self.db, self.path, self._order, self._desc, self._n = db, path, order, desc, n

    def document(self, doc_id):
        return _Doc(self.db, self.path + (doc_id,))

    def order_by(self, field, direction=None):
        return _Coll(self.db, self.path, field, direction == "DESCENDING", self._n)

    def limit(self, n):
        return _Coll(self.db, self.path, self._order, self._desc, n)

    def stream(self):
        docs = [_Doc(self.db, p) for p in self.db.data if len(p) == len(self.path) + 1 and p[:-1] == self.path]
        snaps = [d.get() for d in docs]
        if self._order:
            snaps.sort(key=lambda s: s.to_dict()[self._order], reverse=self._desc)
        return iter(snaps[: self._n] if self._n else snaps)


class _Batch:
    def __init__(self):
        self.ops = []

    def delete(self, ref):
        self.ops.append(ref)

    def commit(self):
        for r in self.ops:
            r.delete()


class FakeFirestore:
    def __init__(self):
        self.data = {}

    def collection(self, name):
        return _Coll(self, (name,))

    def batch(self):
        return _Batch()


# ---------- 契约 ----------

@pytest.fixture(params=["sqlite", "firestore"])
def store(request, tmp_path):
    if request.param == "sqlite":
        return SQLiteStore(tmp_path / "s.db")
    return FirestoreStore(client=FakeFirestore())


def rec(i, t="clear", s=80):
    return Record(f"{i:020x}", f"2027-01-{i:02d}T10:00:00+00:00", t, s)


def test_user_upsert_keeps_created_at(store):
    u1 = store.upsert_user("wy_a", "小明", "https://x/a.png", "wechat")
    u2 = store.upsert_user("wy_a", "小明改名", "", "wechat")
    got = store.get_user("wy_a")
    assert (got.nickname, got.avatar, got.source) == ("小明改名", "", "wechat")
    assert u2.created_at == u1.created_at == got.created_at
    assert store.get_user("wy_missing") is None


def test_records_newest_first_and_idempotent(store):
    store.upsert_user("wy_a", "a", "", "dev")
    for i in (1, 3, 2):
        store.add_record("wy_a", rec(i))
    store.add_record("wy_a", rec(3))
    assert [r.id for r in store.list_records("wy_a")] == [rec(3).id, rec(2).id, rec(1).id]


def test_records_are_per_user(store):
    store.add_record("wy_a", rec(1))
    assert store.list_records("wy_b") == []
    assert store.delete_record("wy_b", rec(1).id) is False
    assert store.delete_record("wy_a", rec(1).id) is True
    assert store.list_records("wy_a") == []


def test_delete_user_removes_records(store):
    store.upsert_user("wy_a", "a", "", "dev")
    for i in range(1, 6):
        store.add_record("wy_a", rec(i))
    store.upsert_user("wy_b", "b", "", "dev")
    store.add_record("wy_b", rec(1))
    store.delete_user("wy_a")
    assert store.get_user("wy_a") is None and store.list_records("wy_a") == []
    assert len(store.list_records("wy_b")) == 1


def test_username_is_stable_and_opaque():
    a = username_for("wechat", "wxA:openid-1")
    assert a == username_for("wechat", "wxA:openid-1") and a.startswith("wy_")
    assert "openid" not in a and a != username_for("wechat", "wxA:openid-2")
