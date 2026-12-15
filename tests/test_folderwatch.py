import os
import shutil
import time

import pytest

from folderwatch.engine import Engine
from folderwatch.scanner import FolderUnavailable, diff, parse_patterns, scan
from folderwatch.store import Store


def write(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def bump_mtime(path, seconds=10):
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + seconds * 1_000_000_000))


# ---------------- scanner ----------------
def test_scan_filters_and_recursion(tmp_path):
    write(tmp_path / "a.pdf")
    write(tmp_path / "b.docx")
    write(tmp_path / "~$b.docx")
    write(tmp_path / "x.tmp")
    write(tmp_path / "sub" / "c.PDF")

    entries, failed = scan(str(tmp_path))
    assert set(entries) == {"a.pdf", "b.docx", os.path.join("sub", "c.PDF")}
    assert failed == []

    entries, _ = scan(str(tmp_path), recursive=False)
    assert set(entries) == {"a.pdf", "b.docx"}

    entries, _ = scan(str(tmp_path), include=parse_patterns("*.pdf"))
    assert set(entries) == {"a.pdf", os.path.join("sub", "c.PDF")}


def test_scan_missing_root_raises(tmp_path):
    with pytest.raises(FolderUnavailable):
        scan(str(tmp_path / "nope"))


def test_diff_kinds_and_failed_dirs():
    old = {"a": (1, 1), "b": (1, 1), "c": (1, 1), os.path.join("sub", "d"): (1, 1)}
    new = {"a": (1, 1), "b": (2, 1), "e": (1, 1)}
    ch = diff(old, new, failed=["sub"])
    assert ch == {"b": ("modified", (2, 1)), "e": ("added", (1, 1)), "c": ("deleted", None)}


def test_parse_patterns():
    assert parse_patterns(" *.PDF; *.docx ,*.xlsx ") == ("*.pdf", "*.docx", "*.xlsx")
    assert parse_patterns("") == ()


# ---------------- engine ----------------
@pytest.fixture
def setup(tmp_path):
    root = tmp_path / "share"
    write(root / "สัญญา_A.pdf", "v1")
    write(root / "sub" / "B.pdf", "v1")
    store = Store(tmp_path / "db.sqlite")
    got = []
    engine = Engine(store, on_changes=lambda f, c: got.append(c), use_watchdog=False)
    fid = store.add_folder(str(root), None)
    yield root, store, engine, fid, got
    store.close()


def check(store, engine, fid):
    return engine.check_folder(store.get_folder(fid))


def test_first_scan_is_baseline_without_events(setup):
    root, store, engine, fid, got = setup
    assert check(store, engine, fid) == {}
    assert store.get_folder(fid).status == "online"
    assert len(store.load_snapshot(fid)) == 2
    assert store.list_events() == []


def test_add_modify_delete_need_two_stable_scans(setup):
    root, store, engine, fid, got = setup
    check(store, engine, fid)

    write(root / "new.pdf", "hello")
    with open(root / "สัญญา_A.pdf", "a", encoding="utf-8") as f:
        f.write(" signed")  # save ทับ (ขนาดเปลี่ยน)
    os.remove(root / "sub" / "B.pdf")

    assert check(store, engine, fid) == {}  # รอบแรก: รอให้นิ่ง
    confirmed = check(store, engine, fid)  # รอบสอง: ยืนยัน
    assert {k: v[0] for k, v in confirmed.items()} == {
        "new.pdf": "added",
        "สัญญา_A.pdf": "modified",
        os.path.join("sub", "B.pdf"): "deleted",
    }
    assert len(got) == 1
    assert sum(store.unseen_counts().values()) == 3
    assert check(store, engine, fid) == {}  # ไม่แจ้งซ้ำ


def test_save_over_same_size_detected_by_mtime(setup):
    root, store, engine, fid, got = setup
    check(store, engine, fid)
    bump_mtime(root / "สัญญา_A.pdf")
    check(store, engine, fid)
    assert {k: v[0] for k, v in check(store, engine, fid).items()} == {"สัญญา_A.pdf": "modified"}


def test_file_still_being_written_is_not_reported_until_stable(setup):
    root, store, engine, fid, got = setup
    check(store, engine, fid)
    write(root / "big.pdf", "1")
    check(store, engine, fid)
    write(root / "big.pdf", "12")  # ยังเขียนอยู่
    assert check(store, engine, fid) == {}
    assert {k: v[0] for k, v in check(store, engine, fid).items()} == {"big.pdf": "added"}
    assert len(store.list_events()) == 1


def test_offline_drive_does_not_report_deletions(setup):
    root, store, engine, fid, got = setup
    check(store, engine, fid)
    moved = root.parent / "share_away"
    shutil.move(str(root), str(moved))  # จำลองไดรฟ์หลุด

    for _ in range(3):
        assert check(store, engine, fid) == {}
    assert store.get_folder(fid).status == "offline"
    assert store.list_events() == []

    shutil.move(str(moved), str(root))  # กลับมาเชื่อมต่อ
    check(store, engine, fid)
    assert check(store, engine, fid) == {}
    assert store.get_folder(fid).status == "online"
    assert store.list_events() == []


def test_changes_while_offline_are_reported_after_reconnect(setup):
    root, store, engine, fid, got = setup
    check(store, engine, fid)
    moved = root.parent / "share_away"
    shutil.move(str(root), str(moved))
    check(store, engine, fid)
    write(moved / "while_offline.pdf")
    shutil.move(str(moved), str(root))
    check(store, engine, fid)
    assert set(check(store, engine, fid)) == {"while_offline.pdf"}


def test_mark_seen_and_rebaseline_on_edit(setup):
    root, store, engine, fid, got = setup
    check(store, engine, fid)
    write(root / "n.pdf")
    check(store, engine, fid)
    check(store, engine, fid)
    store.mark_seen()
    assert store.unseen_counts() == {}
    assert len(store.list_events(unseen_only=False)) == 1

    store.update_folder(fid, str(root), None, True, "*.docx", True)
    write(root / "x.docx")
    assert check(store, engine, fid) == {}  # สร้างข้อมูลตั้งต้นใหม่ ไม่แจ้ง
    assert check(store, engine, fid) == {}


def test_background_thread_picks_up_change(setup):
    root, store, engine, fid, got = setup
    engine.settle = 0.3
    store.set_setting("interval", "10")
    engine.start()
    try:
        deadline = time.time() + 5
        while store.get_folder(fid).status != "online" and time.time() < deadline:
            time.sleep(0.05)
        write(root / "late.pdf")
        engine.poke(fid)
        deadline = time.time() + 5
        while not store.list_events() and time.time() < deadline:
            time.sleep(0.05)
        assert [r["relpath"] for r in store.list_events()] == ["late.pdf"]
    finally:
        engine.stop()
