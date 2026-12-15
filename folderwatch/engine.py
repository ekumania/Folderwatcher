"""ตัวตรวจโฟลเดอร์ทำงานเบื้องหลัง

- ตรวจตามรอบ (ค่าเริ่มต้นทุก 60 วินาที) เป็นหลัก เพราะการแจ้งเตือนของ Windows บน share drive ตกหล่นได้
- watchdog เป็นตัวเสริม: มีอะไรเปลี่ยนก็สั่งให้ตรวจเร็วขึ้น
- ความเปลี่ยนแปลงต้องเห็นตรงกัน 2 รอบติด (ห่างกัน settle วินาที) ถึงจะบันทึก
  = รอให้ไฟล์ "นิ่ง" ก่อน กันแจ้งซ้ำตอนไฟล์ใหญ่กำลังถูก save/copy
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time

from .scanner import FolderUnavailable, diff, parse_patterns, scan
from .store import Folder, Store

log = logging.getLogger(__name__)

DEFAULT_INTERVAL = 60


def get_unc_path(path: str) -> str | None:
    """S:\\เอกสาร -> \\\\server\\share\\เอกสาร (ถ้า S: เป็นไดรฟ์ที่ map ไว้)"""
    drive, rest = os.path.splitdrive(path)
    if len(drive) != 2 or drive[1] != ":":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        rc = ctypes.windll.mpr.WNetGetConnectionW(drive, buf, ctypes.byref(n))
        if rc == 0 and buf.value:
            return buf.value.rstrip("\\") + (rest or "\\")
    except Exception:  # ไม่ใช่ Windows หรือไม่ใช่ไดรฟ์เครือข่าย
        pass
    return None


def resolve_path(f: Folder) -> str:
    """ใช้อักษรไดรฟ์ก่อน ถ้าใช้ไม่ได้ลองที่อยู่เครือข่าย (UNC) ที่เก็บไว้"""
    if os.path.isdir(f.path):
        return f.path
    if f.unc_path and os.path.isdir(f.unc_path):
        return f.unc_path
    return f.path


class Engine:
    def __init__(self, store: Store, on_changes=None, settle: float = 3.0, use_watchdog: bool = True):
        self.store = store
        self.on_changes = on_changes  # callback(folder, confirmed_changes) เรียกจาก thread เบื้องหลัง
        self.settle = settle
        self.use_watchdog = use_watchdog
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._pending: dict[int, dict] = {}
        self._next: dict[int, float] = {}
        self._poked: dict[int, float] = {}
        self._resets: set[int] = set()
        self._observers: dict[int, object] = {}
        self.busy_folder: int | None = None

    # ---------- public ----------
    def start(self):
        self._thread = threading.Thread(target=self._run, name="folderwatch-engine", daemon=True)
        self._thread.start()

    def stop(self):
        self._stopping = True
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)
        for fid in list(self._observers):
            self._stop_observer(fid)

    def interval(self) -> int:
        try:
            return max(10, int(self.store.get_setting("interval", str(DEFAULT_INTERVAL))))
        except ValueError:
            return DEFAULT_INTERVAL

    def poke(self, folder_id: int | None = None, delay: float = 0.0):
        """ขอให้ตรวจเร็วกว่ารอบปกติ (None = ทุกโฟลเดอร์)"""
        t = time.time() + delay
        ids = [folder_id] if folder_id is not None else [f.id for f in self.store.list_folders()]
        with self._lock:
            for i in ids:
                self._poked[i] = min(self._poked.get(i, math.inf), t)
        self._wake.set()

    def reset(self, folder_id: int):
        """เรียกหลังแก้ไข/ลบโฟลเดอร์: ล้างสถานะในหน่วยความจำแล้วตรวจใหม่"""
        with self._lock:
            self._resets.add(folder_id)
        self.poke(folder_id)

    # ---------- core ----------
    def check_folder(self, f: Folder) -> dict:
        """ตรวจ 1 โฟลเดอร์ 1 รอบ คืนความเปลี่ยนแปลงที่ยืนยันแล้วในรอบนี้"""
        path = resolve_path(f)
        try:
            entries, failed = scan(path, f.recursive, parse_patterns(f.patterns))
        except FolderUnavailable as e:
            # ไม่แจ้งว่าไฟล์ถูกลบ แค่บอกว่าเข้าถึงไม่ได้
            self._pending.pop(f.id, None)
            self._stop_observer(f.id)
            self.store.set_status(f.id, "offline", str(e), time.time())
            return {}

        now = time.time()
        if not f.initialized:
            # ครั้งแรก: จำสภาพปัจจุบันไว้เป็นจุดตั้งต้น ไม่แจ้งเตือน
            self.store.replace_snapshot(f.id, entries)
            self.store.set_status(f.id, "online", None, now)
            self._ensure_observer(f, path)
            return {}

        old = self.store.load_snapshot(f.id)
        candidates = diff(old, entries, failed)
        prev = self._pending.get(f.id, {})
        confirmed = {r: c for r, c in candidates.items() if prev.get(r) == c}
        pending = {r: c for r, c in candidates.items() if r not in confirmed}
        if pending:
            self._pending[f.id] = pending
        else:
            self._pending.pop(f.id, None)

        if confirmed:
            self.store.apply_changes(f.id, confirmed, now)
        self.store.set_status(f.id, "online", None, now)
        self._ensure_observer(f, path)

        if confirmed and self.on_changes:
            try:
                self.on_changes(f, confirmed)
            except Exception:
                log.exception("on_changes callback failed")
        return confirmed

    def _run(self):
        while not self._stopping:
            self._wake.clear()
            try:
                self._loop_once()
            except Exception:
                log.exception("engine loop error")
            self._wake.wait(self._wait_time())

    def _loop_once(self):
        folders = [f for f in self.store.list_folders() if f.enabled]
        ids = {f.id for f in folders}
        with self._lock:
            resets, self._resets = self._resets, set()
        for fid in list(self._observers):
            if fid not in ids or fid in resets:
                self._stop_observer(fid)
        for fid in resets | (set(self._next) - ids):
            self._pending.pop(fid, None)
            self._next.pop(fid, None)

        for f in folders:
            if self._stopping:
                return
            with self._lock:
                due = min(self._next.get(f.id, 0), self._poked.get(f.id, math.inf))
            if time.time() < due:
                continue
            started = time.time()
            self.busy_folder = f.id
            try:
                self.check_folder(f)
            except Exception:
                log.exception("check failed: %s", f.path)
            finally:
                self.busy_folder = None
            with self._lock:
                p = self._poked.get(f.id)
                if p is not None and p <= started:
                    del self._poked[f.id]
            delay = self.settle if self._pending.get(f.id) else self.interval()
            self._next[f.id] = time.time() + delay

    def _wait_time(self) -> float:
        now = time.time()
        with self._lock:
            ids = set(self._next) | set(self._poked)
            dues = [min(self._next.get(i, 0), self._poked.get(i, math.inf)) for i in ids]
        if not dues:
            return 5.0
        return min(5.0, max(0.2, min(dues) - now))

    # ---------- watchdog ----------
    def _ensure_observer(self, f: Folder, path: str):
        if not self.use_watchdog:
            return
        obs = self._observers.get(f.id)
        if obs is not None:
            if obs.is_alive():
                return
            self._stop_observer(f.id)
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer

            engine, fid = self, f.id

            class Handler(FileSystemEventHandler):
                def on_any_event(self, event):
                    if event.is_directory and event.event_type == "modified":
                        return
                    engine.poke(fid, delay=1.0)

            obs = Observer()
            obs.daemon = True
            obs.schedule(Handler(), path, recursive=f.recursive)
            obs.start()
            self._observers[f.id] = obs
        except Exception as e:  # watchdog ใช้ไม่ได้ก็ไม่เป็นไร ยังมีการตรวจตามรอบ
            log.info("watchdog unavailable for %s: %s", path, e)

    def _stop_observer(self, fid: int):
        obs = self._observers.pop(fid, None)
        if obs is None:
            return
        try:
            obs.stop()
            obs.join(timeout=2)
        except Exception:
            pass
