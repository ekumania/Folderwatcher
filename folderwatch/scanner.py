"""สแกนโฟลเดอร์และเทียบหาความเปลี่ยนแปลง (เพิ่ม / ลบ / แก้ไข)

ไฟล์ถือว่า "แก้ไข" เมื่อขนาดหรือเวลาแก้ไขล่าสุดเปลี่ยน ไม่ต้องอ่านเนื้อหาไฟล์
จึงเร็วแม้โฟลเดอร์อยู่บน share drive
"""
from __future__ import annotations

import fnmatch
import os

# ไฟล์ชั่วคราวของ Office / Adobe / เบราว์เซอร์ / Windows ที่ไม่ต้องสนใจ
DEFAULT_IGNORE = (
    "~$*",
    "*.tmp",
    ".~lock.*",
    "*.crdownload",
    "*.part",
    "*.partial",
    "thumbs.db",
    "desktop.ini",
    ".ds_store",
)

Signature = tuple[int, int]  # (size, mtime_ns)
Snapshot = dict[str, Signature]  # relpath -> signature
Change = tuple[str, "Signature | None"]  # (kind, signature) kind: added|modified|deleted


class FolderUnavailable(Exception):
    """โฟลเดอร์หลักเข้าถึงไม่ได้ (ไดรฟ์หลุด, server ปิด, ไม่มีสิทธิ์)"""


def parse_patterns(text: str | None) -> tuple[str, ...]:
    """'*.pdf; *.docx' -> ('*.pdf', '*.docx')  ค่าว่าง = ทุกไฟล์"""
    if not text:
        return ()
    parts = text.replace(",", ";").split(";")
    return tuple(p.strip().lower() for p in parts if p.strip())


def _match(name_lower: str, patterns) -> bool:
    return any(fnmatch.fnmatchcase(name_lower, p) for p in patterns)


def scan(
    root: str,
    recursive: bool = True,
    include: tuple[str, ...] = (),
    ignore: tuple[str, ...] = DEFAULT_IGNORE,
) -> tuple[Snapshot, list[str]]:
    """คืน (snapshot, failed)

    failed = relpath ของโฟลเดอร์ย่อย/ไฟล์ที่อ่านไม่ได้ในรอบนี้ ไฟล์ใต้ path เหล่านี้
    จะไม่ถูกนับว่า "ถูกลบ" (กันแจ้งเตือนผิดเวลาเครือข่ายสะดุด)
    """
    entries: Snapshot = {}
    failed: list[str] = []
    stack = [""]
    while stack:
        rel = stack.pop()
        full = os.path.join(root, rel) if rel else root
        try:
            with os.scandir(full) as it:
                for de in it:
                    child = os.path.join(rel, de.name) if rel else de.name
                    try:
                        if de.is_dir(follow_symlinks=False):
                            if recursive:
                                stack.append(child)
                            continue
                        if not de.is_file():
                            continue
                        lname = de.name.lower()
                        if _match(lname, ignore):
                            continue
                        if include and not _match(lname, include):
                            continue
                        st = de.stat()
                        entries[child] = (st.st_size, st.st_mtime_ns)
                    except OSError:
                        failed.append(child)
        except OSError as e:
            if not rel:
                raise FolderUnavailable(str(e)) from e
            failed.append(rel)

    # ถ้าไดรฟ์หลุดระหว่างสแกน อย่าเชื่อผลรอบนี้
    if not os.path.isdir(root):
        raise FolderUnavailable(f"เข้าถึง {root} ไม่ได้")
    return entries, failed


def diff(old: Snapshot, new: Snapshot, failed=()) -> dict[str, Change]:
    changes: dict[str, Change] = {}
    for rel, sig in new.items():
        o = old.get(rel)
        if o is None:
            changes[rel] = ("added", sig)
        elif tuple(o) != tuple(sig):
            changes[rel] = ("modified", sig)

    failed_set = set(failed)
    prefixes = tuple(f + os.sep for f in failed)
    for rel in old:
        if rel in new or rel in failed_set:
            continue
        if prefixes and rel.startswith(prefixes):
            continue
        changes[rel] = ("deleted", None)
    return changes
