"""หน้าต่างหลัก + หน้าต่างเพิ่ม/แก้ไขโฟลเดอร์ + หน้าต่างตั้งค่า"""
from __future__ import annotations

import os
import queue
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk
from PIL import ImageTk

from . import APP_NAME, __version__
from .engine import Engine, get_unc_path
from .store import Folder, Store
from . import winsys

FONT_FAMILY = "Leelawadee UI"

KIND_TEXT = {"added": "●  เพิ่ม", "modified": "●  แก้ไข", "deleted": "●  ลบ"}
KIND_COLOR = {"added": "#15803d", "modified": "#b45309", "deleted": "#b91c1c"}

STATUS_TEXT = {
    "online": "✔ ปกติ",
    "offline": "⚠ เข้าถึงไม่ได้",
    "pending": "… กำลังตรวจครั้งแรก",
}

INTERVALS = [("30 วินาที", 30), ("1 นาที", 60), ("2 นาที", 120), ("5 นาที", 300), ("10 นาที", 600)]


def fmt_time(ts: float | None) -> str:
    if not ts:
        return "-"
    dt = datetime.fromtimestamp(ts)
    if dt.date() == datetime.now().date():
        return dt.strftime("วันนี้ %H:%M:%S")
    return dt.strftime("%d/%m/%Y %H:%M")


def fmt_size(n: int | None) -> str:
    if n is None:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def folder_label(path: str) -> str:
    """S:\\เอกสาร\\สัญญา -> 'สัญญา  (S:\\เอกสาร)'"""
    p = path.rstrip("\\/")
    name, parent = os.path.basename(p), os.path.dirname(p)
    if not name or not parent:
        return path
    return f"{name}   ({parent})"


def folder_status_text(f: Folder) -> str:
    if not f.enabled:
        return "⏸ หยุดชั่วคราว"
    return STATUS_TEXT.get(f.status, f.status)


class MainWindow(ctk.CTk):
    def __init__(self, store: Store, engine: Engine, start_hidden: bool = False):
        super().__init__()
        self.store = store
        self.engine = engine
        self.tray = None
        self.ui_queue: queue.Queue = queue.Queue()
        self._seen_version = -1
        self._folders: dict[int, Folder] = {}
        self._event_rows: dict[str, object] = {}
        self._quitting = False

        self.title(f"{APP_NAME} – ติดตามความเคลื่อนไหวไฟล์ในโฟลเดอร์")
        self.geometry("1180x660")
        self.minsize(900, 480)
        self.protocol("WM_DELETE_WINDOW", self.hide)
        self.bind("<Unmap>", self._on_unmap)

        self._icon_img = ImageTk.PhotoImage(winsys.make_icon(0, 64))
        self.after(300, lambda: self.iconphoto(True, self._icon_img))

        self.font = ctk.CTkFont(FONT_FAMILY, 14)
        self.font_bold = ctk.CTkFont(FONT_FAMILY, 14, "bold")
        self.font_title = ctk.CTkFont(FONT_FAMILY, 17, "bold")
        self._style_treeview()
        self._build()

        if start_hidden:
            self.withdraw()
        self.after(200, self._tick)

    # ------------------------------------------------------------------ layout
    def _style_treeview(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        f = tkfont.Font(family=FONT_FAMILY, size=11)
        fb = tkfont.Font(family=FONT_FAMILY, size=11, weight="bold")
        self._tv_font, self._tv_font_bold = f, fb
        rowh = int(f.metrics("linespace") * 1.75)
        style.configure(
            "Treeview",
            font=f,
            rowheight=rowh,
            background="#ffffff",
            fieldbackground="#ffffff",
            foreground="#1f2937",
            borderwidth=0,
        )
        style.configure(
            "Treeview.Heading",
            font=fb,
            background="#e5e7eb",
            foreground="#111827",
            relief="flat",
            padding=(6, 4),
        )
        style.map("Treeview", background=[("selected", "#bfdbfe")], foreground=[("selected", "#111827")])
        style.map("Treeview.Heading", background=[("active", "#d1d5db")])

    def _make_tree(self, parent, columns, show="headings"):
        frame = ctk.CTkFrame(parent, fg_color="#ffffff", corner_radius=8, border_width=1, border_color="#d1d5db")
        tree = ttk.Treeview(frame, columns=columns, show=show, selectmode="extended")
        sb = ctk.CTkScrollbar(frame, command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.grid(row=0, column=0, sticky="nsew", padx=(2, 0), pady=2)
        sb.grid(row=0, column=1, sticky="ns", pady=2)
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        empty = ctk.CTkLabel(frame, text="", font=self.font, text_color="#6b7280", fg_color="#ffffff")
        return frame, tree, empty

    def _build(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # ---------- ซ้าย: โฟลเดอร์ ----------
        left = ctk.CTkFrame(self, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(14, 7), pady=14)
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(left, text="โฟลเดอร์ที่ติดตาม", font=self.font_title).grid(row=0, column=0, sticky="w", pady=(0, 6))
        ff, self.folder_tree, self.folder_empty = self._make_tree(left, ("status", "unseen"), show="tree headings")
        ff.grid(row=1, column=0, sticky="nsew")
        t = self.folder_tree
        t.configure(selectmode="browse")
        t.heading("#0", text="โฟลเดอร์")
        t.heading("status", text="สถานะ")
        t.heading("unseen", text="ใหม่")
        t.column("#0", width=190, minwidth=120)
        t.column("status", width=115, minwidth=90, stretch=False)
        t.column("unseen", width=50, minwidth=40, anchor="center", stretch=False)
        t.tag_configure("has_new", font=self._tv_font_bold)
        t.tag_configure("offline", foreground="#b91c1c")
        t.tag_configure("disabled", foreground="#9ca3af")
        t.bind("<<TreeviewSelect>>", lambda e: self.refresh_events())
        t.bind("<Double-1>", self._on_folder_double)

        fb = ctk.CTkFrame(left, fg_color="transparent")
        fb.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        for i in range(3):
            fb.grid_columnconfigure(i, weight=1)
        ctk.CTkButton(fb, text="+ เพิ่ม", font=self.font, command=self.add_folder).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ctk.CTkButton(fb, text="แก้ไข", font=self.font, fg_color="#6b7280", hover_color="#4b5563", command=self.edit_folder).grid(row=0, column=1, sticky="ew", padx=4)
        ctk.CTkButton(fb, text="ลบ", font=self.font, fg_color="#6b7280", hover_color="#4b5563", command=self.delete_folder).grid(row=0, column=2, sticky="ew", padx=(4, 0))
        fb2 = ctk.CTkFrame(left, fg_color="transparent")
        fb2.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        fb2.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(fb2, text="⟳ ตรวจตอนนี้", font=self.font, fg_color="#0f766e", hover_color="#115e59", command=self.check_now).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        ctk.CTkButton(fb2, text="⚙ ตั้งค่า", font=self.font, fg_color="#6b7280", hover_color="#4b5563", command=self.open_settings).grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # ---------- ขวา: ความเคลื่อนไหว ----------
        right = ctk.CTkFrame(self, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(7, 14), pady=14)
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(right, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        top.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(top, text="ความเคลื่อนไหว", font=self.font_title).grid(row=0, column=0, sticky="w")
        self.view_mode = ctk.CTkSegmentedButton(
            top, values=["ยังไม่ได้ดู", "ทั้งหมด"], font=self.font, command=lambda _v: self.refresh_events()
        )
        self.view_mode.set("ยังไม่ได้ดู")
        self.view_mode.grid(row=0, column=2, padx=(10, 8))
        self.search_entry = ctk.CTkEntry(top, placeholder_text="ค้นหาชื่อไฟล์…", width=220, font=self.font)
        self.search_entry.grid(row=0, column=3)
        self.search_entry.bind("<KeyRelease>", lambda e: self.refresh_events())

        ef, self.event_tree, self.event_empty = self._make_tree(right, ("time", "kind", "file", "size", "folder"))
        ef.grid(row=1, column=0, sticky="nsew")
        t = self.event_tree
        for col, text, w, stretch in (
            ("time", "พบเมื่อ", 135, False),
            ("kind", "ประเภท", 80, False),
            ("file", "ไฟล์", 260, True),
            ("size", "ขนาด", 75, False),
            ("folder", "โฟลเดอร์", 160, True),
        ):
            t.heading(col, text=text)
            t.column(col, width=w, minwidth=60, stretch=stretch)
        t.column("size", anchor="e")
        for kind, color in KIND_COLOR.items():
            t.tag_configure(kind, foreground=color)
        t.tag_configure("unseen", font=self._tv_font_bold)
        t.bind("<Double-1>", lambda e: self.open_selected_file())
        t.bind("<Button-3>", self._on_event_right_click)
        t.bind("<Return>", lambda e: self.open_selected_file())

        self.ctx = tk.Menu(self, tearoff=0, font=(FONT_FAMILY, 10))
        self.ctx.add_command(label="เปิดไฟล์", command=self.open_selected_file)
        self.ctx.add_command(label="เปิดโฟลเดอร์ที่เก็บไฟล์", command=self.reveal_selected)
        self.ctx.add_separator()
        self.ctx.add_command(label="รับทราบรายการที่เลือก", command=self.ack_selected)

        bottom = ctk.CTkFrame(right, fg_color="transparent")
        bottom.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        bottom.grid_columnconfigure(2, weight=1)
        ctk.CTkButton(bottom, text="เปิดไฟล์", width=90, font=self.font, fg_color="#6b7280", hover_color="#4b5563", command=self.open_selected_file).grid(row=0, column=0, padx=(0, 6))
        ctk.CTkButton(bottom, text="เปิดโฟลเดอร์ที่เก็บ", width=140, font=self.font, fg_color="#6b7280", hover_color="#4b5563", command=self.reveal_selected).grid(row=0, column=1)
        ctk.CTkButton(bottom, text="รับทราบที่เลือก", width=130, font=self.font, command=self.ack_selected).grid(row=0, column=3, padx=(0, 6))
        ctk.CTkButton(bottom, text="✔ รับทราบทั้งหมด", width=150, font=self.font_bold, fg_color="#15803d", hover_color="#166534", command=self.ack_all).grid(row=0, column=4)

        self.status = ctk.CTkLabel(self, text="", font=ctk.CTkFont(FONT_FAMILY, 12), text_color="#6b7280", anchor="w")
        self.status.grid(row=1, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 8))

    # ------------------------------------------------------------------ refresh
    def _tick(self):
        try:
            while True:
                fn = self.ui_queue.get_nowait()
                fn()
        except queue.Empty:
            pass
        if self._quitting:
            return
        if self.store.version != self._seen_version:
            self._seen_version = self.store.version
            self.refresh_all()
        self._update_statusbar()
        self.after(1000, self._tick)

    def refresh_all(self):
        self.refresh_folders()
        self.refresh_events()

    def selected_folder_id(self) -> int | None:
        sel = self.folder_tree.selection()
        if not sel or sel[0] == "all":
            return None
        return int(sel[0])

    def refresh_folders(self):
        t = self.folder_tree
        folders = self.store.list_folders()
        counts = self.store.unseen_counts()
        self._folders = {f.id: f for f in folders}
        prev = t.selection()
        prev_id = prev[0] if prev else "all"
        t.delete(*t.get_children())
        total = sum(counts.values())
        t.insert("", "end", iid="all", text="ทุกโฟลเดอร์", values=("", total or ""), tags=("has_new",) if total else ())
        for f in folders:
            n = counts.get(f.id, 0)
            tags = []
            if n:
                tags.append("has_new")
            if not f.enabled:
                tags.append("disabled")
            elif f.status == "offline":
                tags.append("offline")
            t.insert("", "end", iid=str(f.id), text=folder_label(f.path), values=(folder_status_text(f), n or ""), tags=tags)
        t.selection_set(prev_id if t.exists(prev_id) else "all")

        if folders:
            self.folder_empty.place_forget()
        else:
            self.folder_empty.configure(text="ยังไม่มีโฟลเดอร์\nกด “+ เพิ่ม” ด้านล่าง")
            self.folder_empty.place(relx=0.5, rely=0.5, anchor="center")

        offline = sum(1 for f in folders if f.enabled and f.status == "offline")
        title = f"{APP_NAME} – ติดตามความเคลื่อนไหวไฟล์ในโฟลเดอร์"
        self.title(f"({total}) {title}" if total else title)
        if self.tray:
            self.tray.update(total, offline)

    def refresh_events(self):
        t = self.event_tree
        unseen_only = self.view_mode.get() == "ยังไม่ได้ดู"
        rows = self.store.list_events(self.selected_folder_id(), unseen_only, self.search_entry.get().strip())
        prev = set(t.selection())
        t.delete(*t.get_children())
        self._event_rows = {}
        for r in rows:
            iid = str(r["id"])
            tags = [r["kind"]]
            if not r["seen"]:
                tags.append("unseen")
            t.insert(
                "", "end", iid=iid,
                values=(fmt_time(r["ts"]), KIND_TEXT.get(r["kind"], r["kind"]), r["relpath"], fmt_size(r["size"]), r["folder_path"]),
                tags=tags,
            )
            self._event_rows[iid] = r
        keep = [i for i in prev if t.exists(i)]
        if keep:
            t.selection_set(keep)

        if rows:
            self.event_empty.place_forget()
        else:
            if not self._folders:
                msg = "เพิ่มโฟลเดอร์ที่ต้องการติดตามทางซ้ายก่อน"
            elif self.search_entry.get().strip():
                msg = "ไม่พบไฟล์ที่ค้นหา"
            elif unseen_only:
                msg = "✔  ไม่มีความเคลื่อนไหวใหม่"
            else:
                msg = "ยังไม่มีประวัติความเคลื่อนไหว"
            self.event_empty.configure(text=msg)
            self.event_empty.place(relx=0.5, rely=0.5, anchor="center")

    def _update_statusbar(self):
        folders = [f for f in self.store.list_folders() if f.enabled]
        interval = self.engine.interval()
        label = next((n for n, v in INTERVALS if v == interval), f"{interval} วินาที")
        parts = [f"เวอร์ชัน {__version__}", f"ตรวจอัตโนมัติทุก {label}"]
        last = max((f.last_scan or 0 for f in folders), default=0)
        if last:
            parts.append(f"ตรวจล่าสุด {datetime.fromtimestamp(last).strftime('%H:%M:%S')}")
        busy = self.engine.busy_folder
        if busy is not None and busy in self._folders:
            parts.append(f"กำลังตรวจ {self._folders[busy].path} …")
        offline = [f.path for f in folders if f.status == "offline"]
        if offline:
            parts.append("⚠ เข้าถึงไม่ได้: " + ", ".join(offline))
        self.status.configure(text="   ·   ".join(parts))

    # ------------------------------------------------------------------ folder actions
    def add_folder(self):
        dlg = FolderDialog(self, None)
        self.wait_window(dlg)
        if not dlg.result:
            return
        path, recursive, patterns, enabled = dlg.result
        fid = self.store.add_folder(path, get_unc_path(path), recursive, patterns, enabled)
        self.engine.poke(fid)
        self.refresh_all()
        self.folder_tree.selection_set(str(fid))

    def edit_folder(self):
        fid = self.selected_folder_id()
        if fid is None:
            messagebox.showinfo(APP_NAME, "เลือกโฟลเดอร์ที่ต้องการแก้ไขก่อน", parent=self)
            return
        f = self.store.get_folder(fid)
        dlg = FolderDialog(self, f)
        self.wait_window(dlg)
        if not dlg.result:
            return
        path, recursive, patterns, enabled = dlg.result
        unc = get_unc_path(path) or (f.unc_path if path == f.path else None)
        self.store.update_folder(fid, path, unc, recursive, patterns, enabled)
        self.engine.reset(fid)
        self.refresh_all()

    def delete_folder(self):
        fid = self.selected_folder_id()
        if fid is None:
            messagebox.showinfo(APP_NAME, "เลือกโฟลเดอร์ที่ต้องการลบก่อน", parent=self)
            return
        f = self._folders.get(fid)
        if not messagebox.askyesno(
            APP_NAME,
            f"เลิกติดตามโฟลเดอร์นี้?\n\n{f.path}\n\nประวัติความเคลื่อนไหวของโฟลเดอร์นี้จะถูกลบด้วย\n(ไฟล์จริงในโฟลเดอร์ไม่ถูกแตะต้อง)",
            parent=self,
        ):
            return
        self.store.delete_folder(fid)
        self.engine.reset(fid)
        self.folder_tree.selection_set("all")
        self.refresh_all()

    def check_now(self):
        self.engine.poke(self.selected_folder_id())
        self.status.configure(text="กำลังตรวจ…")

    def _on_folder_double(self, _e):
        fid = self.selected_folder_id()
        if fid is not None and fid in self._folders:
            path = self._folders[fid].path
            if os.path.isdir(path):
                winsys.open_path(path)

    def open_settings(self):
        dlg = SettingsDialog(self, self.store)
        self.wait_window(dlg)
        if dlg.changed:
            self.engine.poke()
            self._update_statusbar()

    # ------------------------------------------------------------------ event actions
    def _selected_events(self):
        return [self._event_rows[i] for i in self.event_tree.selection() if i in self._event_rows]

    def _full_path(self, r) -> str:
        f = self._folders.get(r["folder_id"])
        base = f.path if f else r["folder_path"]
        if f and not os.path.isdir(base) and f.unc_path:
            base = f.unc_path
        return os.path.join(base, r["relpath"])

    def open_selected_file(self):
        rows = self._selected_events()
        if not rows:
            return
        r = rows[0]
        path = self._full_path(r)
        if os.path.exists(path):
            winsys.open_path(path)
        else:
            messagebox.showinfo(APP_NAME, f"ไม่พบไฟล์นี้แล้ว (อาจถูกลบหรือเปลี่ยนชื่อ)\n\n{path}\n\nจะเปิดโฟลเดอร์ที่เคยเก็บไฟล์แทน", parent=self)
            winsys.reveal_in_explorer(path)
        self.store.mark_seen([r["id"]])

    def reveal_selected(self):
        rows = self._selected_events()
        if rows:
            winsys.reveal_in_explorer(self._full_path(rows[0]))

    def ack_selected(self):
        rows = self._selected_events()
        if rows:
            self.store.mark_seen([r["id"] for r in rows])

    def ack_all(self):
        fid = self.selected_folder_id()
        self.store.mark_seen(folder_id=fid) if fid is not None else self.store.mark_seen()

    def _on_event_right_click(self, e):
        iid = self.event_tree.identify_row(e.y)
        if iid:
            if iid not in self.event_tree.selection():
                self.event_tree.selection_set(iid)
            self.ctx.tk_popup(e.x_root, e.y_root)

    # ------------------------------------------------------------------ window / tray
    def show(self):
        self.deiconify()
        self.state("normal")
        self.lift()
        self.attributes("-topmost", True)
        self.after(200, lambda: self.attributes("-topmost", False))
        self.focus_force()

    def _on_unmap(self, event):
        """กดปุ่มย่อ (_) แล้ว: ถ้าเปิดตัวเลือกไว้ ให้หายจาก taskbar ไปอยู่ที่ไอคอนข้างนาฬิกา"""
        if event.widget is not self or self._quitting:
            return
        if self.store.get_setting("minimize_to_tray", "1") != "1":
            return
        self.after_idle(self._minimize_to_tray)

    def _minimize_to_tray(self):
        if self.state() == "iconic":
            self.hide()

    def hide(self):
        self.withdraw()
        if self.store.get_setting("hint_shown") != "1":
            self.store.set_setting("hint_shown", "1")
            winsys.notify(APP_NAME, "โปรแกรมยังทำงานอยู่ที่ไอคอนข้างนาฬิกา\nคลิกขวาที่ไอคอนเพื่อออกจากโปรแกรม")

    def quit_app(self):
        self._quitting = True
        self.quit()

    def post(self, fn):
        """เรียกจาก thread อื่นให้ทำงานใน UI thread"""
        self.ui_queue.put(fn)


class FolderDialog(ctk.CTkToplevel):
    def __init__(self, master: MainWindow, folder: Folder | None):
        super().__init__(master)
        self.result = None
        self.title("แก้ไขโฟลเดอร์" if folder else "เพิ่มโฟลเดอร์ที่จะติดตาม")
        self.geometry("620x330")
        self.resizable(False, False)
        self.transient(master)
        self._master = master
        self._folder = folder
        font = master.font

        self.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(self, text="โฟลเดอร์", font=master.font_bold).grid(row=0, column=0, sticky="w", padx=(20, 10), pady=(22, 6))
        self.path_var = tk.StringVar(value=folder.path if folder else "")
        ctk.CTkEntry(self, textvariable=self.path_var, font=font).grid(row=0, column=1, sticky="ew", pady=(22, 6))
        ctk.CTkButton(self, text="เลือก…", width=80, font=font, command=self._browse).grid(row=0, column=2, padx=(8, 20), pady=(22, 6))

        self.rec_var = tk.BooleanVar(value=folder.recursive if folder else True)
        ctk.CTkCheckBox(self, text="รวมโฟลเดอร์ย่อยทั้งหมด", variable=self.rec_var, font=font).grid(row=1, column=1, sticky="w", pady=8)

        ctk.CTkLabel(self, text="ชนิดไฟล์", font=master.font_bold).grid(row=2, column=0, sticky="w", padx=(20, 10), pady=(8, 0))
        self.pat_entry = ctk.CTkEntry(self, font=font, placeholder_text="เว้นว่าง = ทุกไฟล์")
        if folder and folder.patterns:
            self.pat_entry.insert(0, folder.patterns)
        self.pat_entry.grid(row=2, column=1, sticky="ew", pady=(8, 0))
        ctk.CTkLabel(self, text="ตัวอย่าง: *.pdf  หรือ  *.pdf; *.docx", font=ctk.CTkFont(FONT_FAMILY, 12), text_color="#6b7280").grid(row=3, column=1, sticky="w")

        self.en_var = tk.BooleanVar(value=folder.enabled if folder else True)
        ctk.CTkCheckBox(self, text="เปิดการติดตาม", variable=self.en_var, font=font).grid(row=4, column=1, sticky="w", pady=10)

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.grid(row=5, column=0, columnspan=3, sticky="e", padx=20, pady=(10, 20))
        ctk.CTkButton(btns, text="ยกเลิก", width=100, font=font, fg_color="#6b7280", hover_color="#4b5563", command=self.destroy).pack(side="right")
        ctk.CTkButton(btns, text="บันทึก", width=100, font=master.font_bold, command=self._ok).pack(side="right", padx=8)

        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.after(150, self._grab)

    def _grab(self):
        try:
            self.lift()
            self.focus_force()
            self.grab_set()
        except tk.TclError:
            pass

    def _browse(self):
        p = filedialog.askdirectory(parent=self, initialdir=self.path_var.get() or None, title="เลือกโฟลเดอร์ที่จะติดตาม")
        if p:
            self.path_var.set(os.path.normpath(p))

    def _ok(self):
        path = self.path_var.get().strip().strip('"')
        if not path:
            messagebox.showwarning(APP_NAME, "กรุณาเลือกโฟลเดอร์", parent=self)
            return
        path = os.path.normpath(path)
        if len(path) == 2 and path[1] == ":":
            path += "\\"
        existing = self._master.store.find_folder_by_path(path)
        if existing and (self._folder is None or existing.id != self._folder.id):
            messagebox.showwarning(APP_NAME, "โฟลเดอร์นี้อยู่ในรายการแล้ว", parent=self)
            return
        if not os.path.isdir(path):
            if not messagebox.askyesno(APP_NAME, f"ตอนนี้เข้าถึงโฟลเดอร์นี้ไม่ได้\n\n{path}\n\nยังต้องการบันทึกไว้หรือไม่?", parent=self):
                return
        self.result = (path, bool(self.rec_var.get()), self.pat_entry.get().strip(), bool(self.en_var.get()))
        self.destroy()


class SettingsDialog(ctk.CTkToplevel):
    def __init__(self, master: MainWindow, store: Store):
        super().__init__(master)
        self.store = store
        self.changed = False
        self.title("ตั้งค่า")
        self.geometry("480x330")
        self.resizable(False, False)
        self.transient(master)
        font = master.font

        cur = int(store.get_setting("interval", "60"))
        names = [n for n, _ in INTERVALS]
        ctk.CTkLabel(self, text="ตรวจอัตโนมัติทุก", font=master.font_bold).grid(row=0, column=0, sticky="w", padx=(24, 12), pady=(26, 8))
        self.interval = ctk.CTkOptionMenu(self, values=names, font=font, dropdown_font=font)
        self.interval.set(next((n for n, v in INTERVALS if v == cur), "1 นาที"))
        self.interval.grid(row=0, column=1, sticky="w", pady=(26, 8))
        ctk.CTkLabel(self, text="(มีการเปลี่ยนแปลงจะตรวจเร็วขึ้นเองถ้า Windows แจ้งมา)", font=ctk.CTkFont(FONT_FAMILY, 12), text_color="#6b7280").grid(row=1, column=0, columnspan=2, sticky="w", padx=24)

        self.notify_var = tk.BooleanVar(value=store.get_setting("notify", "1") == "1")
        ctk.CTkSwitch(self, text="แสดงการแจ้งเตือนของ Windows", variable=self.notify_var, font=font).grid(row=2, column=0, columnspan=2, sticky="w", padx=24, pady=(18, 6))
        self.auto_var = tk.BooleanVar(value=winsys.autostart_enabled())
        ctk.CTkSwitch(self, text="เปิดโปรแกรมเองเมื่อเข้าสู่ระบบ Windows", variable=self.auto_var, font=font).grid(row=3, column=0, columnspan=2, sticky="w", padx=24, pady=6)
        self.tray_var = tk.BooleanVar(value=store.get_setting("minimize_to_tray", "1") == "1")
        ctk.CTkSwitch(self, text="กดย่อหน้าต่าง (_) แล้วซ่อนไปไว้ที่ไอคอนข้างนาฬิกา", variable=self.tray_var, font=font).grid(row=4, column=0, columnspan=2, sticky="w", padx=24, pady=6)

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.grid(row=5, column=0, columnspan=2, sticky="e", padx=24, pady=(22, 20))
        ctk.CTkButton(btns, text="ยกเลิก", width=100, font=font, fg_color="#6b7280", hover_color="#4b5563", command=self.destroy).pack(side="right")
        ctk.CTkButton(btns, text="บันทึก", width=100, font=master.font_bold, command=self._ok).pack(side="right", padx=8)
        self.after(150, lambda: (self.lift(), self.focus_force(), self.grab_set()))

    def _ok(self):
        sec = dict(INTERVALS)[self.interval.get()]
        self.store.set_setting("interval", str(sec))
        self.store.set_setting("notify", "1" if self.notify_var.get() else "0")
        self.store.set_setting("minimize_to_tray", "1" if self.tray_var.get() else "0")
        try:
            if self.auto_var.get() != winsys.autostart_enabled():
                winsys.set_autostart(bool(self.auto_var.get()))
        except OSError as e:
            messagebox.showerror(APP_NAME, f"ตั้งค่าเปิดอัตโนมัติไม่สำเร็จ\n{e}", parent=self)
        self.changed = True
        self.destroy()
