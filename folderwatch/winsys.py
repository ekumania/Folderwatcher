"""ส่วนที่ผูกกับ Windows: ไอคอน, แจ้งเตือน, เปิดเองตอน login, กันเปิดซ้ำ, ที่เก็บข้อมูล"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import APP_NAME

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "FolderWatch"


def data_dir() -> Path:
    base = os.environ.get("FOLDERWATCH_DATA")
    if base:
        p = Path(base)
    else:
        p = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FolderWatch"
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------- icon ----------
def _font(size: int):
    for name in ("arialbd.ttf", "segoeuib.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_icon(count: int = 0, size: int = 64) -> Image.Image:
    """ไอคอนโฟลเดอร์สีน้ำเงิน มีวงกลมแดงบอกจำนวนที่ยังไม่ได้ดู"""
    s = size / 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4 * s, 10 * s, 30 * s, 22 * s), radius=4 * s, fill=(29, 78, 216))
    d.rounded_rectangle((4 * s, 16 * s, 60 * s, 56 * s), radius=6 * s, fill=(29, 78, 216))
    d.rounded_rectangle((4 * s, 22 * s, 60 * s, 56 * s), radius=6 * s, fill=(59, 130, 246))
    if count > 0:
        text = "9+" if count > 9 else str(count)
        d.ellipse((30 * s, 0, 64 * s - 1, 34 * s), fill=(220, 38, 38), outline=(255, 255, 255), width=max(1, int(2 * s)))
        f = _font(int(22 * s if len(text) == 1 else 17 * s))
        box = d.textbbox((0, 0), text, font=f)
        w, h = box[2] - box[0], box[3] - box[1]
        d.text((47 * s - w / 2 - box[0], 17 * s - h / 2 - box[1]), text, font=f, fill="white")
    return img


def icon_png_path() -> str:
    p = data_dir() / "icon.png"
    if not p.exists():
        make_icon(0, 256).save(p)
    return str(p)


# ---------- notification ----------
def notify(title: str, message: str, launch: str | None = None):
    try:
        from winotify import Notification, audio

        n = Notification(app_id=APP_NAME, title=title, msg=message, icon=icon_png_path())
        n.set_audio(audio.Default, loop=False)
        if launch:
            n.add_actions(label="เปิดโฟลเดอร์", launch=Path(launch).as_uri())
        n.show()
    except Exception:
        log.exception("notification failed")


# ---------- autostart ----------
def autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    script = Path(__file__).resolve().parent.parent / "run.pyw"
    return f'"{pythonw if pythonw.exists() else exe}" "{script}" --minimized'


def autostart_enabled() -> bool:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_VALUE)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_VALUE)
            except FileNotFoundError:
                pass


# ---------- single instance ----------
_mutex = None


def acquire_single_instance() -> bool:
    global _mutex
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        _mutex = kernel32.CreateMutexW(None, False, "Local\\FolderWatch.SingleInstance")
        return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def open_path(path: str):
    os.startfile(path)  # noqa: S606 - เปิดไฟล์/โฟลเดอร์ด้วยโปรแกรมเริ่มต้นของ Windows


def reveal_in_explorer(path: str):
    import subprocess

    if os.path.exists(path):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    else:
        parent = os.path.dirname(path)
        while parent and not os.path.isdir(parent):
            nxt = os.path.dirname(parent)
            if nxt == parent:
                break
            parent = nxt
        if parent and os.path.isdir(parent):
            os.startfile(parent)
