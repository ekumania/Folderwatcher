"""เก็บข้อมูลทั้งหมดใน SQLite ไฟล์เดียว: รายการโฟลเดอร์, snapshot, ประวัติ, การตั้งค่า"""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders(
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    path          TEXT NOT NULL,
    unc_path      TEXT,
    recursive     INTEGER NOT NULL DEFAULT 1,
    patterns      TEXT NOT NULL DEFAULT '',
    enabled       INTEGER NOT NULL DEFAULT 1,
    initialized   INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'pending',
    status_detail TEXT,
    last_scan     REAL
);
CREATE TABLE IF NOT EXISTS files(
    folder_id INTEGER NOT NULL,
    relpath   TEXT NOT NULL,
    size      INTEGER NOT NULL,
    mtime_ns  INTEGER NOT NULL,
    PRIMARY KEY(folder_id, relpath)
);
CREATE TABLE IF NOT EXISTS events(
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_id INTEGER NOT NULL,
    relpath   TEXT NOT NULL,
    kind      TEXT NOT NULL,
    ts        REAL NOT NULL,
    size      INTEGER,
    seen      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_events_folder_seen ON events(folder_id, seen);
CREATE TABLE IF NOT EXISTS settings(
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass
class Folder:
    id: int
    path: str
    unc_path: str | None
    recursive: bool
    patterns: str
    enabled: bool
    initialized: bool
    status: str
    status_detail: str | None
    last_scan: float | None


def _to_folder(r) -> Folder:
    return Folder(
        id=r["id"],
        path=r["path"],
        unc_path=r["unc_path"],
        recursive=bool(r["recursive"]),
        patterns=r["patterns"],
        enabled=bool(r["enabled"]),
        initialized=bool(r["initialized"]),
        status=r["status"],
        status_detail=r["status_detail"],
        last_scan=r["last_scan"],
    )


class Store:
    def __init__(self, db_path):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(db_path), check_same_thread=False, isolation_level=None, timeout=10
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        # เพิ่มขึ้นทุกครั้งที่ข้อมูลที่หน้าจอต้องแสดงเปลี่ยน -> UI ใช้ตัดสินใจว่าต้อง refresh ไหม
        self.version = 0

    def close(self):
        with self._lock:
            self._conn.close()

    @contextmanager
    def _tx(self):
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def _all(self, sql, params=()):
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def _bump(self):
        self.version += 1

    # ---------- folders ----------
    def list_folders(self) -> list[Folder]:
        return [_to_folder(r) for r in self._all("SELECT * FROM folders ORDER BY path COLLATE NOCASE")]

    def get_folder(self, fid: int) -> Folder | None:
        rows = self._all("SELECT * FROM folders WHERE id=?", (fid,))
        return _to_folder(rows[0]) if rows else None

    def find_folder_by_path(self, path: str) -> Folder | None:
        for f in self.list_folders():
            if f.path.lower().rstrip("\\/") == path.lower().rstrip("\\/"):
                return f
        return None

    def add_folder(self, path, unc_path, recursive=True, patterns="", enabled=True) -> int:
        with self._tx() as c:
            cur = c.execute(
                "INSERT INTO folders(path, unc_path, recursive, patterns, enabled) VALUES (?,?,?,?,?)",
                (path, unc_path, int(recursive), patterns, int(enabled)),
            )
            fid = cur.lastrowid
        self._bump()
        return fid

    def update_folder(self, fid, path, unc_path, recursive, patterns, enabled):
        """ถ้าเปลี่ยน path / โฟลเดอร์ย่อย / ชนิดไฟล์ จะสร้างข้อมูลตั้งต้นใหม่ (ไม่แจ้งเตือนรอบแรก)"""
        with self._tx() as c:
            old = c.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()
            if old is None:
                return
            rebaseline = (
                old["path"] != path
                or bool(old["recursive"]) != bool(recursive)
                or old["patterns"] != patterns
            )
            c.execute(
                "UPDATE folders SET path=?, unc_path=?, recursive=?, patterns=?, enabled=? WHERE id=?",
                (path, unc_path, int(recursive), patterns, int(enabled), fid),
            )
            if rebaseline:
                c.execute("DELETE FROM files WHERE folder_id=?", (fid,))
                c.execute("UPDATE folders SET initialized=0, status='pending', status_detail=NULL WHERE id=?", (fid,))
        self._bump()

    def delete_folder(self, fid: int):
        with self._tx() as c:
            c.execute("DELETE FROM events WHERE folder_id=?", (fid,))
            c.execute("DELETE FROM files WHERE folder_id=?", (fid,))
            c.execute("DELETE FROM folders WHERE id=?", (fid,))
        self._bump()

    def set_status(self, fid: int, status: str, detail: str | None = None, last_scan: float | None = None):
        with self._tx() as c:
            old = c.execute("SELECT status, status_detail FROM folders WHERE id=?", (fid,)).fetchone()
            if old is None:
                return
            c.execute(
                "UPDATE folders SET status=?, status_detail=?, last_scan=COALESCE(?, last_scan) WHERE id=?",
                (status, detail, last_scan, fid),
            )
        if (old["status"], old["status_detail"]) != (status, detail):
            self._bump()

    # ---------- snapshot ----------
    def load_snapshot(self, fid: int) -> dict:
        rows = self._all("SELECT relpath, size, mtime_ns FROM files WHERE folder_id=?", (fid,))
        return {r["relpath"]: (r["size"], r["mtime_ns"]) for r in rows}

    def replace_snapshot(self, fid: int, entries: dict):
        with self._tx() as c:
            c.execute("DELETE FROM files WHERE folder_id=?", (fid,))
            c.executemany(
                "INSERT INTO files(folder_id, relpath, size, mtime_ns) VALUES (?,?,?,?)",
                [(fid, rel, s, m) for rel, (s, m) in entries.items()],
            )
            c.execute("UPDATE folders SET initialized=1 WHERE id=?", (fid,))
        self._bump()

    def apply_changes(self, fid: int, changes: dict, ts: float | None = None):
        """บันทึกความเปลี่ยนแปลงที่ยืนยันแล้ว: อัปเดต snapshot + เพิ่มประวัติ"""
        ts = ts or time.time()
        with self._tx() as c:
            for rel, (kind, sig) in sorted(changes.items()):
                if kind == "deleted":
                    c.execute("DELETE FROM files WHERE folder_id=? AND relpath=?", (fid, rel))
                    size = None
                else:
                    c.execute(
                        "INSERT OR REPLACE INTO files(folder_id, relpath, size, mtime_ns) VALUES (?,?,?,?)",
                        (fid, rel, sig[0], sig[1]),
                    )
                    size = sig[0]
                c.execute(
                    "INSERT INTO events(folder_id, relpath, kind, ts, size) VALUES (?,?,?,?,?)",
                    (fid, rel, kind, ts, size),
                )
        self._bump()

    # ---------- events ----------
    def list_events(self, folder_id=None, unseen_only=False, search="", limit=1000):
        sql = (
            "SELECT e.id, e.folder_id, e.relpath, e.kind, e.ts, e.size, e.seen, f.path AS folder_path "
            "FROM events e JOIN folders f ON f.id = e.folder_id WHERE 1=1"
        )
        params: list = []
        if folder_id is not None:
            sql += " AND e.folder_id=?"
            params.append(folder_id)
        if unseen_only:
            sql += " AND e.seen=0"
        if search:
            esc = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql += " AND e.relpath LIKE ? ESCAPE '\\'"
            params.append(f"%{esc}%")
        sql += " ORDER BY e.id DESC LIMIT ?"
        params.append(limit)
        return self._all(sql, params)

    def mark_seen(self, ids=None, folder_id=None):
        with self._tx() as c:
            if ids is not None:
                ids = list(ids)
                for i in range(0, len(ids), 500):
                    chunk = ids[i : i + 500]
                    c.execute(
                        f"UPDATE events SET seen=1 WHERE seen=0 AND id IN ({','.join('?' * len(chunk))})",
                        chunk,
                    )
            elif folder_id is not None:
                c.execute("UPDATE events SET seen=1 WHERE seen=0 AND folder_id=?", (folder_id,))
            else:
                c.execute("UPDATE events SET seen=1 WHERE seen=0")
        self._bump()

    def unseen_counts(self) -> dict[int, int]:
        rows = self._all("SELECT folder_id, COUNT(*) AS n FROM events WHERE seen=0 GROUP BY folder_id")
        return {r["folder_id"]: r["n"] for r in rows}

    # ---------- settings ----------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        rows = self._all("SELECT value FROM settings WHERE key=?", (key,))
        return rows[0]["value"] if rows else default

    def set_setting(self, key: str, value: str):
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?,?)", (key, str(value)))
        self._bump()
