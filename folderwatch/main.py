"""จุดเริ่มโปรแกรม: ต่อ Store + Engine + หน้าต่าง + tray เข้าด้วยกัน"""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from . import APP_NAME, winsys
from .engine import Engine
from .store import Store

KIND_TH = {"added": "เพิ่ม", "modified": "แก้ไข", "deleted": "ลบ"}


def setup_logging():
    handler = RotatingFileHandler(winsys.data_dir() / "folderwatch.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=[handler])


def build_message(folder, changes: dict) -> tuple[str, str]:
    counts: dict[str, int] = {}
    for kind, _ in changes.values():
        counts[kind] = counts.get(kind, 0) + 1
    summary = " · ".join(f"{KIND_TH[k]} {counts[k]}" for k in ("modified", "added", "deleted") if k in counts)
    names = [os.path.basename(r) for r in sorted(changes)][:3]
    more = len(changes) - len(names)
    lines = ", ".join(names) + (f" และอีก {more} ไฟล์" if more > 0 else "")
    title = f"มีความเคลื่อนไหว {len(changes)} รายการ"
    return title, f"{folder.path}\n{summary}\n{lines}"


def main():
    start_hidden = "--minimized" in sys.argv
    setup_logging()

    if not winsys.acquire_single_instance():
        import tkinter.messagebox as mb
        import tkinter as tk

        r = tk.Tk()
        r.withdraw()
        mb.showinfo(APP_NAME, "โปรแกรมเปิดอยู่แล้ว\nดูได้ที่ไอคอนข้างนาฬิกา (มุมขวาล่าง)")
        r.destroy()
        return

    import customtkinter as ctk

    from .tray import Tray
    from .ui import MainWindow

    ctk.set_appearance_mode("light")
    ctk.set_default_color_theme("blue")

    store = Store(winsys.data_dir() / "folderwatch.db")

    def on_changes(folder, changes):
        if store.get_setting("notify", "1") == "1":
            title, msg = build_message(folder, changes)
            winsys.notify(title, msg, launch=folder.path if os.path.isdir(folder.path) else None)

    engine = Engine(store, on_changes=on_changes)
    win = MainWindow(store, engine, start_hidden=start_hidden)
    tray = Tray(
        on_open=lambda: win.post(win.show),
        on_check=lambda: engine.poke(),
        on_ack_all=lambda: win.post(store.mark_seen),
        on_quit=lambda: win.post(win.quit_app),
    )
    win.tray = tray

    engine.start()
    tray.start()
    logging.info("started (hidden=%s)", start_hidden)
    try:
        win.mainloop()
    finally:
        tray.stop()
        engine.stop()
        store.close()
        logging.info("stopped")


if __name__ == "__main__":
    main()
