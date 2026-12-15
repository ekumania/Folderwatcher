"""ไอคอนข้างนาฬิกา (system tray)"""
from __future__ import annotations

import pystray

from . import APP_NAME
from .winsys import make_icon


class Tray:
    def __init__(self, on_open, on_check, on_ack_all, on_quit):
        menu = pystray.Menu(
            pystray.MenuItem("เปิดหน้าต่าง", lambda: on_open(), default=True),
            pystray.MenuItem("ตรวจตอนนี้", lambda: on_check()),
            pystray.MenuItem("รับทราบทั้งหมด", lambda: on_ack_all()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("ออกจากโปรแกรม", lambda: on_quit()),
        )
        self._count = 0
        self.icon = pystray.Icon("FolderWatch", make_icon(0), APP_NAME, menu)

    def start(self):
        self.icon.run_detached()

    def update(self, count: int, offline: int = 0):
        title = APP_NAME
        if count:
            title += f" – มีความเคลื่อนไหวใหม่ {count} รายการ"
        else:
            title += " – ไม่มีอะไรใหม่"
        if offline:
            title += f" (เข้าถึงไม่ได้ {offline} โฟลเดอร์)"
        if count != self._count:
            self._count = count
            self.icon.icon = make_icon(count)
        self.icon.title = title[:127]

    def stop(self):
        try:
            self.icon.stop()
        except Exception:
            pass
