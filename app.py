import ctypes
from dataclasses import dataclass, replace
from io import BytesIO
import os
from pathlib import Path
from queue import Empty, Queue
import sys
from threading import Event, Thread
from time import perf_counter
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from playback import Playback
from timeline import Timeline
from update_ui import show_about
from ui import (ACCENT, BG, BORDER, FG, FIELD, MASK_ACCENT, MUTED, PANEL, STAGE,
                DropdownMenu, Panel, PillButton, PillProgress, center_on_owner, mask_color, style_window)
from video import (
    RUNTIME, ExportCancelled, Keyframe, Mask, MissingRuntime, available_processors, edge_frame, export,
    nvenc_available, open_media, parse_time, preview, require_video_tools, timestamp,
)


APP_NAME = "Freeman Mark Cleaner"
APP_ID = "Freeman.MarkCleaner"
APP_ICON = Path(__file__).resolve().parent / "assets" / "freeman-mark-cleaner-3d.ico"
EXPORT_ART = APP_ICON.with_name("export-confetti-3d.png")
PREVIEW_CORNERS = ((-1, -1), (1, -1), (-1, 1), (1, 1))
PREVIEW_CURSORS = {
    (-1, -1): "size_nw_se", (1, 1): "size_nw_se",
    (1, -1): "size_ne_sw", (-1, 1): "size_ne_sw", (0, 0): "fleur",
}


@dataclass(frozen=True)
class PreviewDrag:
    key: int
    frame: int
    corner: tuple[int, int]
    pointer: tuple[float, float]
    box: tuple[int, int, int, int]


class TimeEntry(ttk.Frame):
    def __init__(self, parent, submit):
        super().__init__(parent, style="Panel.TFrame")
        self.parts = [tk.StringVar(self) for _ in range(4)]
        self.entries = []
        for i, (part, digits, separator) in enumerate(zip(self.parts, (4, 2, 2, 3), ("", ":", ":", "."))):
            if separator:
                ttk.Label(self, text=separator, style="Panel.TLabel").pack(side="left")
            validator = self.register(lambda value, limit=digits:
                                      len(value) <= limit and (not value or value.isascii() and value.isdecimal()))
            entry = ttk.Entry(self, width=digits, justify="center", textvariable=part,
                              style="Mask.TEntry",
                              validate="key", validatecommand=(validator, "%P"))
            entry.pack(side="left")
            entry.bind("<FocusIn>", lambda event: event.widget.select_range(0, "end"))
            entry.bind("<Return>", lambda _: submit())
            if i < 3:
                entry.bind("<Tab>", lambda _, next_part=i+1: self.focus_part(next_part))
                for key in ("<colon>", "<period>"):
                    entry.bind(key, lambda _, next_part=i+1: self.focus_part(next_part))
            if i:
                entry.bind("<Shift-Tab>", lambda _, previous=i-1: self.focus_part(previous))
                entry.bind("<ISO_Left_Tab>", lambda _, previous=i-1: self.focus_part(previous))
            self.entries.append(entry)

    def focus_part(self, index):
        self.entries[index].focus_set()
        return "break"

    def set(self, value):
        fields = value.replace(".", ":").split(":") if value else [""]*4
        for part, field in zip(self.parts, fields):
            part.set(field)

    def get(self):
        if not any(part.get() for part in self.parts):
            return ""
        hours, minutes, seconds, milliseconds = (part.get() or "0" for part in self.parts)
        return f"{hours}:{minutes}:{seconds}.{milliseconds.zfill(3)}"

    def configure_state(self, state):
        for entry in self.entries:
            entry.configure(state=state)


class App:
    def __init__(self, root, warm_processors=False):
        self.root = root
        self.warm_processors = warm_processors
        self.display_scale = root.winfo_fpixels("1i") / 96
        root.title(APP_NAME)
        style_window(root, APP_ICON, show_caption=True)
        width = min(self.px(1210), int(root.winfo_screenwidth() * .94))
        height = min(self.px(760), int(root.winfo_screenheight() * .89))
        root.geometry(f"{width}x{height}")
        root.minsize(min(width, self.px(990)), min(height, self.px(665)))
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.events = Queue()
        self.media = None
        self.masks = {}
        self.serial = 0
        self.selected = None
        self.redraw_mask = False
        self.new_mask_draw = False
        self.drag = None
        self.preview_drag = None
        self.preview_boxes = {}
        self.frame = 0
        self.shown = None
        self.image = None
        self.from_playback = False
        self.photo = None
        self.image_box = None
        self.loading = False
        self.preview_busy = False
        self.preview_timer = None
        self.preview_failed = None
        self.player = None
        self.space_held = False
        self.cancel = None
        runtime = Path(sys.prefix).resolve()
        self.processor_preference = runtime / "freeman-processor.txt" if runtime.parent == RUNTIME.resolve() else None
        self.processor_id = None
        self.export_encoding = "x264"
        if self.processor_preference:
            try:
                device, _, mode = self.processor_preference.read_text(encoding="utf-8").strip().partition("\n")
                self.processor_id = device.strip() or None
                if mode.strip() == "nvenc":
                    self.export_encoding = "nvenc"
            except OSError:
                pass
        self.settings_dialog = None
        self.settings_menu = None
        self.about_dialog = None
        self.destination = None
        self.closing = False
        self.status = tk.StringVar(value="打开本地视频开始")
        self.file_title = tk.StringVar(value="未导入视频")
        self.duration_text = tk.StringVar(value="/ 00:00:00.000")
        self.jump_value = tk.StringVar(value="00:00:00.000")
        self.configure_style()
        self.build()
        self.bind_transport_shortcut()
        self.refresh_controls()
        root.after(40, self.poll)

    def px(self, size):
        return round(size * self.display_scale)

    def bind_transport_shortcut(self):
        # Place the transport shortcut before widget bindings, so focusing a
        # control or time field does not turn Space into a button click or text.
        tag = f"FreemanTransport{self.root.winfo_id()}"
        self.root.bind_class(tag, "<KeyPress-space>", self.press_space)
        self.root.bind_class(tag, "<KeyRelease-space>", self.release_space)
        self.root.bind_class(tag, "<FocusOut>", self.release_space)
        self.root.bind_class(tag, "<MouseWheel>", self.dismiss_settings_on_scroll)
        pending = [self.root]
        while pending:
            widget = pending.pop()
            widget.bindtags((tag, *widget.bindtags()))
            pending.extend(widget.winfo_children())

    def press_space(self, _):
        if self.media and not self.loading:
            if not self.space_held:
                self.space_held = True
                self.toggle_play()
            return "break"

    def release_space(self, _):
        self.space_held = False

    def configure_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=("Microsoft YaHei UI", 10), background=PANEL, foreground=FG)
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("Panel.TLabel", background=PANEL, foreground=FG)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED)
        style.configure("PanelMuted.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Timecode.TLabel", background=PANEL, foreground=FG, font=("Segoe UI", 11, "bold"))
        style.configure("File.TLabel", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("Heading.TLabel", background=PANEL, font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("Completion.TLabel", background=PANEL, font=("Microsoft YaHei UI", 18, "bold"))
        px = self.px
        style.configure("Settings.TRadiobutton", background=PANEL, foreground=FG,
                        padding=(px(6), px(4)), indicatorsize=px(19), indicatormargin=(0, 0, px(9), 0),
                        indicatorbackground=FIELD, indicatorforeground=ACCENT,
                        upperbordercolor=MUTED, lowerbordercolor=MUTED)
        style.map("Settings.TRadiobutton", background=[("active", FIELD)],
                  foreground=[("disabled", MUTED)],
                  indicatorbackground=[("disabled", PANEL), ("!disabled", FIELD)],
                  indicatorforeground=[("disabled", MUTED), ("!disabled", ACCENT)])
        style.configure("TEntry", fieldbackground=FIELD, foreground=FG, insertcolor=FG, padding=self.px(4),
                        bordercolor=BORDER, lightcolor=FIELD, darkcolor=FIELD)
        style.map("TEntry", fieldbackground=[("disabled", PANEL)], foreground=[("disabled", MUTED)],
                  bordercolor=[("focus", ACCENT)])
        style.map("Mask.TEntry", fieldbackground=[("disabled", PANEL)], foreground=[("disabled", MUTED)],
                  bordercolor=[("focus", MASK_ACCENT)])
        style.configure("Treeview", background=FIELD, fieldbackground=FIELD, foreground=FG,
                        rowheight=self.px(27), borderwidth=0, bordercolor=BORDER,
                        lightcolor=FIELD, darkcolor=FIELD)
        style.configure("Treeview.Heading", background=PANEL, foreground=MUTED, padding=self.px(5),
                        bordercolor=BORDER, lightcolor=PANEL, darkcolor=PANEL)
        style.map("Treeview.Heading", background=[("active", FIELD)])
        style.map("Treeview", background=[("selected", MASK_ACCENT)], foreground=[("selected", STAGE)])
        style.configure("TScrollbar", background="#3c4a5a", troughcolor=STAGE, arrowcolor=MUTED,
                        bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL, borderwidth=0)
        style.map("TScrollbar", background=[("active", "#536477")])

    def build(self):
        px = self.px
        header = ttk.Frame(self.root, padding=(px(16), px(5)))
        header.pack(fill="x")
        self.settings_button = PillButton(header, px, "", self.show_settings_menu, parent_bg=BG,
                                          width=44, symbol="gear")
        self.settings_button.pack(side="right")
        self.export_button = PillButton(header, px, "导出视频", self.save_dialog,
                                        primary=True, parent_bg=BG, width=108)
        self.export_button.pack(side="right", padx=(0, px(8)))
        self.open_button = PillButton(header, px, "打开视频…", self.open_dialog, parent_bg=BG, width=104)
        self.open_button.pack(side="right", padx=(0, px(8)))

        ttk.Label(header, textvariable=self.file_title, style="File.TLabel").pack(
            side="left", fill="x", expand=True, padx=(0, px(8)))

        body = ttk.Frame(self.root, padding=(px(16), 0))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        preview_panel = Panel(body, px)
        preview_panel.grid(row=0, column=0, sticky="nsew", padx=(0, px(12)))
        left = preview_panel.content
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(left, bg=STAGE, width=1, height=1, highlightthickness=0, cursor="crosshair")
        self.canvas.grid(row=0, sticky="nsew")
        self.empty_open = PillButton(self.canvas, px, "打开视频…", self.open_dialog, primary=True,
                                      parent_bg=STAGE, width=116)
        self.canvas.bind("<Configure>", lambda _: self.resize_preview())
        self.canvas.bind("<ButtonPress-1>", self.begin_draw)
        self.canvas.bind("<B1-Motion>", self.move_draw)
        self.canvas.bind("<ButtonRelease-1>", self.finish_draw)
        self.canvas.bind("<Motion>", self.hover_preview)
        self.canvas.bind("<Escape>", lambda _: self.resize_preview())
        transport = ttk.Frame(left, style="Panel.TFrame")
        transport.grid(row=1, sticky="ew", pady=(px(8), 0))
        self.previous = PillButton(transport, px, "前一帧", lambda: self.step(-1), compact=True)
        self.previous.pack(side="left", padx=(0, px(4)))
        self.play_button = PillButton(transport, px, "播放", self.toggle_play, width=76, symbol="play")
        self.play_button.pack(side="left", padx=(0, px(4)))
        self.next = PillButton(transport, px, "后一帧", lambda: self.step(1), compact=True)
        self.next.pack(side="left")
        self.jump = ttk.Entry(transport, width=15, textvariable=self.jump_value, justify="center")
        self.jump.pack(side="left", padx=(px(10), px(6)))
        self.jump.bind("<FocusIn>", lambda _: self.pause())
        self.jump.bind("<Return>", lambda _: self.jump_to_time())
        ttk.Label(transport, textvariable=self.duration_text, style="PanelMuted.TLabel").pack(side="left")

        inspector = Panel(body, px)
        inspector.grid(row=0, column=1, sticky="nsew")
        right = inspector.content
        masks_header = ttk.Frame(right, style="Panel.TFrame")
        masks_header.pack(fill="x", pady=(0, px(6)))
        ttk.Label(masks_header, text="遮罩", style="Heading.TLabel").pack(side="left")
        self.new_button = PillButton(masks_header, px, "+ 添加遮罩", self.new_mask, compact=True, accent=MASK_ACCENT)
        self.new_button.pack(side="right")
        listing = ttk.Frame(right, style="Panel.TFrame")
        listing.pack(fill="x")
        self.tree = ttk.Treeview(listing, columns=("name", "start", "stop"), show="headings",
                                 selectmode="browse", height=3)
        for key, text, width in (("name", "区域", 68), ("start", "开始", 103), ("stop", "结束", 103)):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=px(width), anchor="center", stretch=False)
        self.tree.pack(side="left", fill="x", expand=True)
        scroll = ttk.Scrollbar(listing, orient="vertical", command=self.tree.yview)
        scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self.select_mask)
        self.tree.bind("<Double-1>", lambda _: self.seek_selected(focus=True))
        form = ttk.Frame(right, style="Panel.TFrame")
        form.pack(fill="x", pady=(px(9), 0))
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="生效时间", style="Heading.TLabel").grid(
            row=0, columnspan=3, sticky="w", pady=(0, px(4)))
        self.time_fields = []
        for index, label in enumerate(("开始", "结束")):
            row = index + 1
            ttk.Label(form, text=label, style="PanelMuted.TLabel").grid(row=row, column=0, sticky="w")
            entry = TimeEntry(form, self.apply_fields)
            entry.grid(row=row, column=1, sticky="w", padx=px(4))
            self.time_fields.append(entry)
        self.start_button = PillButton(form, px, "设为起点", lambda: self.use_playhead(0),
                                       compact=True, accent=MASK_ACCENT)
        self.stop_button = PillButton(form, px, "设为终点", lambda: self.use_playhead(1),
                                      compact=True, accent=MASK_ACCENT)
        self.start_button.grid(row=1, column=2, sticky="e", pady=px(2))
        self.stop_button.grid(row=2, column=2, sticky="e", pady=px(2))

        actions = ttk.Frame(right, style="Panel.TFrame")
        actions.pack(fill="x", pady=(px(5), px(7)))
        self.apply_button = PillButton(actions, px, "应用时间", self.apply_fields, compact=True)
        self.apply_button.pack(side="left")
        self.redraw_button = PillButton(actions, px, "重画", self.redraw_selected, compact=True)
        self.delete_button = PillButton(actions, px, "删除", self.delete_mask, compact=True)
        self.delete_button.pack(side="right")
        self.redraw_button.pack(side="right", padx=px(4))
        inspector.size_to_content(height=False)

        timeline_panel = Panel(body, px, padding=10)
        timeline_panel.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(px(10), 0))
        self.timeline = Timeline(timeline_panel.content, px, (PANEL, FIELD, FG, MUTED),
                                 self.timeline_seek, self.pick_mask, self.move_mask_edge, self.step,
                                 self.remove_keyframe)
        self.timeline.pack(fill="both", expand=True)
        timeline_panel.size_to_content()

        footer = ttk.Frame(self.root, padding=(px(17), px(7)))
        footer.pack(fill="x")
        self.cancel_button = PillButton(footer, px, "取消导出", self.request_cancel, compact=True, parent_bg=BG)
        self.progress = PillProgress(footer, px)
        ttk.Label(footer, textvariable=self.status, style="Muted.TLabel").pack(side="left", fill="x", expand=True)
        self.root.bind("<Control-o>", lambda _: self.open_dialog())
        self.root.bind("<Control-e>", lambda _: self.save_dialog())

    def refresh_controls(self):
        loaded = bool(self.media) and not self.loading
        editable = loaded and not self.cancel
        valid_selection = editable and self.selected in self.masks
        self.open_button.configure(state="disabled" if self.loading or self.cancel else "normal")
        self.settings_button.configure(state="disabled" if self.loading or self.cancel else "normal")
        self.empty_open.configure(state="disabled" if self.loading or self.cancel else "normal")
        self.export_button.configure(state="normal" if editable and self.masks else "disabled")
        self.new_button.configure(state="normal" if editable else "disabled")
        if self.cancel:
            self.cancel_button.configure(state="normal")
            self.cancel_button.pack(side="right")
            self.progress.pack(side="right", padx=self.px(8))
        else:
            self.cancel_button.pack_forget()
            self.progress.pack_forget()
        for widget in (self.jump, self.play_button, self.previous, self.next):
            widget.configure(state="normal" if loaded else "disabled")
        for widget in (self.redraw_button, self.delete_button, self.apply_button,
                       self.start_button, self.stop_button):
            widget.configure(state="normal" if valid_selection else "disabled")
        for entry in self.time_fields:
            entry.configure_state("normal" if valid_selection else "disabled")
        self.draw_timeline()

    def show_settings_menu(self):
        if self.settings_menu and self.settings_menu.winfo_exists():
            self.settings_menu.dismiss()
            return
        self.settings_menu = DropdownMenu(self.settings_button, self.px,
                                          (("视频处理", self.show_settings), ("关于", self.show_about)))

    def dismiss_settings_on_scroll(self, _):
        if self.settings_menu and self.settings_menu.winfo_exists():
            self.settings_menu.destroy()

    def show_about(self):
        if self.about_dialog and self.about_dialog.winfo_exists():
            self.about_dialog.lift()
            return
        self.pause()
        self.about_dialog = show_about(self, APP_ICON.with_suffix(".png"))

    def show_settings(self):
        if self.loading or self.cancel:
            return
        if not self.can_open_video():
            return
        if self.settings_dialog and self.settings_dialog.winfo_exists():
            self.settings_dialog.lift()
            return
        self.pause()
        dialog = tk.Toplevel(self.root, bg=PANEL)
        dialog.withdraw()
        self.settings_dialog = dialog
        dialog.title("视频处理")
        style_window(dialog)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        px = self.px
        body = ttk.Frame(dialog, padding=px(18), style="Panel.TFrame")
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="视频处理器", style="Heading.TLabel").pack(anchor="w")
        details = ttk.Label(body, text="正在检测处理器…", style="PanelMuted.TLabel", wraplength=px(440))
        details.pack(anchor="w", pady=(px(8), px(5)))
        options = ttk.Frame(body, style="Panel.TFrame")
        options.pack(fill="x")
        selected = tk.StringVar(dialog)
        encoding = tk.StringVar(dialog, value=self.export_encoding)
        ttk.Label(body, text="导出编码", style="Heading.TLabel").pack(anchor="w", pady=(px(14), 0))
        normal = ttk.Radiobutton(body, text="原码率 · 两遍编码", value="x264", variable=encoding,
                                 style="Settings.TRadiobutton")
        normal.pack(fill="x")
        fast = ttk.Radiobutton(body, text="快速导出 · NVIDIA NVENC", value="nvenc", variable=encoding,
                               style="Settings.TRadiobutton", state="disabled")
        fast.pack(fill="x")
        ttk.Label(body, text="快速模式的实际码率和画面细节可能与两遍编码有差异。",
                  style="PanelMuted.TLabel", wraplength=px(400)).pack(anchor="w", pady=(px(4), 0))
        actions = ttk.Frame(body, style="Panel.TFrame")
        actions.pack(fill="x", pady=(px(13), 0))
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.bind("<Escape>", lambda _: dialog.destroy())

        def save():
            option = next(p for p in processors if p.device == selected.get())
            mode = encoding.get()
            if self.processor_preference:
                try:
                    self.processor_preference.write_text(f"{option.device}\n{mode}\n", encoding="utf-8")
                except OSError as error:
                    messagebox.showerror("设置", f"无法保存处理器设置。\n{error}", parent=dialog)
                    return
            self.processor_id = option.device
            self.export_encoding = mode
            self.status.set(f"视频处理器 · {option.name}")
            dialog.destroy()

        apply = PillButton(actions, px, "确定", save, primary=True, width=68)
        apply.pack(side="right")
        apply.configure(state="disabled")
        PillButton(actions, px, "取消", dialog.destroy, width=65).pack(side="right", padx=px(6))
        dialog.minsize(px(405), px(120))
        def activate(event):
            if event.widget is dialog:
                center_on_owner(dialog, self.root)
                dialog.grab_set()

        dialog.bind("<Map>", activate, add="+")
        dialog.deiconify()
        processors = ()

        def render(items, hardware_encoding, error):
            nonlocal processors
            if not dialog.winfo_exists():
                return
            if isinstance(error, MissingRuntime):
                dialog.destroy()
                self.show_missing_runtime()
                return
            if error:
                details.configure(text=f"处理器检测失败：{error}")
                dialog.update_idletasks()
                center_on_owner(dialog, self.root)
                return
            processors = items
            choice = next((p.device for p in processors if p.device == self.processor_id), processors[0].device)
            selected.set(choice)
            if self.warm_processors and not any(p.device.startswith("cuda:") for p in processors):
                details.configure(text="当前 CUDA 环境未检测到可用的 NVIDIA 显卡，可选择 CPU。")
            else:
                details.destroy()
            for p in sorted(processors, key=lambda item: item.device != "cpu"):
                label = "CPU" if p.device == "cpu" else f"显卡 · {p.name}"
                ttk.Radiobutton(options, text=label, value=p.device, variable=selected,
                                style="Settings.TRadiobutton").pack(fill="x")
            if hardware_encoding:
                fast.configure(state="normal")
            else:
                encoding.set("x264")
            apply.configure(state="normal")
            dialog.update_idletasks()
            center_on_owner(dialog, self.root)

        def worker():
            try:
                items = available_processors()
                hardware_encoding = any(p.device.startswith("cuda:") for p in items) and nvenc_available()
                self.events.put(("processor_choices", render, items, hardware_encoding, None))
            except (ImportError, OSError, RuntimeError) as error:
                self.events.put(("processor_choices", render, (), False, error))

        Thread(target=worker, daemon=True).start()

    def show_missing_runtime(self):
        self.status.set("尚未安装运行依赖包，无法修复视频。")
        dialog = tk.Toplevel(self.root, bg=BG)
        dialog.withdraw()
        dialog.title("运行依赖")
        style_window(dialog)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        px = self.px
        panel = Panel(dialog, px, padding=20)
        panel.pack(padx=px(9), pady=px(9))
        ttk.Label(panel.content, text=self.status.get(), style="Heading.TLabel",
                  wraplength=px(360)).pack(pady=(0, px(16)))
        close = PillButton(panel.content, px, "确定", dialog.destroy, primary=True, width=100)
        close.pack()
        panel.size_to_content()
        dialog.update_idletasks()

        def activate(event):
            if event.widget is dialog:
                dialog.after_idle(center_on_owner, dialog, self.root)
                dialog.grab_set()
                close.focus_set()

        dialog.bind("<Map>", activate, add="+")
        dialog.deiconify()

    def can_open_video(self):
        try:
            require_video_tools()
        except MissingRuntime:
            self.show_missing_runtime()
            return False
        return True

    def open_dialog(self):
        if self.loading or self.cancel or not self.can_open_video():
            return
        path = filedialog.askopenfilename(parent=self.root, title="打开视频",
                                          filetypes=[("视频", "*.mp4 *.mkv *.mov *.m4v *.avi *.webm *.ts"),
                                                     ("所有文件", "*.*")])
        if path and (not self.masks or messagebox.askyesno("更换视频", "更换视频会清除当前遮罩。继续吗？",
                                                          parent=self.root)):
            self.load_video(Path(path))

    def load_video(self, path):
        self.pause()
        self.loading = True
        self.status.set("正在读取视频")
        self.refresh_controls()

        def worker():
            try:
                media = open_media(path)
                self.events.put(("loaded", media, preview(media, 0)))
            except Exception as error:
                self.events.put(("load_error", str(error)))
        Thread(target=worker, daemon=True).start()

    def on_loaded(self, media, data):
        self.media = media
        self.loading = False
        self.masks.clear()
        self.serial = 0
        self.selected = None
        self.redraw_mask = False
        self.new_mask_draw = False
        self.drag = self.preview_drag = None
        self.tree.delete(*self.tree.get_children())
        for field in self.time_fields:
            field.set("")
        name = media.path.name
        self.file_title.set(name if len(name) <= 32 else f"{name[:20]}…{name[-10:]}")
        self.timeline.set_media(media)
        self.frame = 0
        self.duration_text.set(f"/ {timestamp(media.duration)}")
        self.jump_value.set(timestamp(0))
        self.status.set("拖动时间轴定位。在画面上拖框新建遮罩。")
        self.show_image(media, 0, data)
        self.draw_timeline()
        self.refresh_controls()

    def seek_frame(self, frame, *, follow=True):
        if not self.media or self.loading:
            return
        frame = min(max(round(frame), 0), round(self.media.seek_max * float(self.media.rate)))
        if frame != self.frame and (self.drag or self.preview_drag):
            self.resize_preview()
        self.frame = frame
        position = float(frame / self.media.rate)
        self.jump_value.set(timestamp(position))
        self.draw_timeline(follow=follow)
        if self.preview_timer:
            self.root.after_cancel(self.preview_timer)
        self.preview_timer = self.root.after(45, self.request_preview)

    def request_preview(self):
        self.preview_timer = None
        if self.preview_busy or self.loading or not self.media or self.player:
            return
        media, frame = self.media, self.frame
        if ((self.shown == (media, frame) and not self.from_playback)
                or self.preview_failed == (media, frame)):
            return
        self.preview_busy = True

        def worker():
            try:
                data = preview(media, float(frame / media.rate))
                self.events.put(("preview", media, frame, data, None))
            except Exception as error:
                self.events.put(("preview", media, frame, None, str(error)))
        Thread(target=worker, daemon=True).start()

    def show_image(self, media, frame, data):
        self.shown = (media, frame)
        self.from_playback = False
        with Image.open(BytesIO(data)) as image:
            self.image = image.copy()
        self.draw_frame()

    def timeline_seek(self, frame):
        self.pause()
        self.seek_frame(frame, follow=False)

    def step(self, offset):
        self.pause()
        self.seek_frame(self.frame + offset)

    def move_mask_edge(self, key, is_end, frame):
        if self.cancel or self.loading or key not in self.masks:
            return
        self.pause()
        old = self.masks[key]
        rate = self.media.rate
        first, end = self.timeline.endpoints(key)
        if is_end:
            frame = min(self.timeline.count, max(first+1, frame))
            start = old.start
            stop = min(self.media.duration, float(frame/rate))
        else:
            frame = max(0, min(frame, end-1))
            start = float(frame/rate)
            stop = old.stop
        if (start, stop) == (old.start, old.stop) or start >= stop:
            return
        self.masks[key] = replace(old, start=start, stop=stop)
        self.tree.item(str(key), values=(f"遮罩 {key}", timestamp(start), timestamp(stop)))
        self.populate_fields()
        self.seek_frame(frame-int(is_end), follow=False)
        self.draw_frame()
        self.status.set(f"遮罩 {key} · {timestamp(start)} – {timestamp(stop)}")

    def jump_to_time(self):
        if self.media:
            try:
                value = parse_time(self.jump_value.get())
            except ValueError as error:
                self.status.set(str(error))
                return
            self.pause()
            self.seek_frame(value * float(self.media.rate))

    def toggle_play(self):
        if self.player:
            self.pause(refresh=True)
            return
        if not self.media or self.loading or self.drag or self.preview_drag:
            return
        if self.frame >= round(self.media.seek_max * float(self.media.rate)):
            self.seek_frame(0)
        if self.preview_timer:
            self.root.after_cancel(self.preview_timer)
            self.preview_timer = None
        self.player = Playback(self.media, self.frame)
        self.play_button.configure(text="暂停", symbol="pause")
        self.play_tick(self.player)

    def play_tick(self, player):
        if player is not self.player:
            return
        try:
            self.status.set(player.warnings.get_nowait())
        except Empty:
            pass
        clock = player.clock()
        if clock is not None:
            latest = player.display_frame(clock)
            if latest is not None:
                offset, raw = latest
                position = player.start + offset
                self.frame = min(round(position * float(self.media.rate)),
                                 round(self.media.seek_max * float(self.media.rate)))
                self.jump_value.set(timestamp(position))
                self.shown = (self.media, self.frame)
                self.from_playback = True
                self.image = Image.frombytes("RGB", player.size, raw)
                self.draw_frame()
                self.draw_timeline(follow=True)
        if player.finished:
            self.pause(refresh=True)
        else:
            self.root.after(12, lambda: self.play_tick(player))

    def pause(self, refresh=False):
        if self.player:
            self.player.close()
            self.player = None
        self.play_button.configure(text="播放", symbol="play")
        if refresh:
            self.request_preview()

    def draw_frame(self):
        self.canvas.delete("all")
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if self.image is None:
            self.image_box = None
            self.preview_boxes.clear()
            self.canvas.create_text(w//2, h//2-self.px(45), text="预览画面", fill=FG,
                                    font=("Microsoft YaHei UI", 17, "bold"))
            self.canvas.create_window(w//2, h//2, window=self.empty_open)
            return
        aspect = self.media.width * float(self.media.sar) / self.media.height
        dw = max(1, min(w, round(h*aspect)))
        dh = max(1, min(h, round(dw/aspect)))
        x0, y0 = (w-dw)//2, (h-dh)//2
        self.image_box = x0, y0, dw, dh
        sampling = Image.Resampling.BILINEAR if self.player else Image.Resampling.LANCZOS
        self.photo = ImageTk.PhotoImage(self.image.resize((dw, dh), sampling))
        self.canvas.create_image(x0, y0, anchor="nw", image=self.photo)
        self.paint_preview_masks()

    def resize_preview(self):
        self.drag = self.preview_drag = None
        self.canvas.configure(cursor="crosshair")
        self.draw_frame()

    def paint_preview_masks(self, moving_box=None):
        self.canvas.delete("mask")
        frame = self.shown[1]
        rate = self.media.rate
        self.preview_boxes = {
            key: mask.rectangle(frame) for key, mask in self.masks.items()
            if edge_frame(mask.start, rate) <= frame < edge_frame(mask.stop, rate)
        }
        if moving_box is not None:
            self.preview_boxes[self.preview_drag.key] = moving_box
        for key in sorted(self.preview_boxes, key=lambda value: value == self.selected):
            x1, y1, x2, y2 = self.preview_bounds(self.preview_boxes[key])
            color = mask_color(key)
            selected = key == self.selected
            self.canvas.create_rectangle(x1, y1, x2, y2, outline=color, tags="mask",
                                         width=self.px(3 if selected else 2))
            self.canvas.create_text(x1+4, y1+3, text=str(key), fill=color, anchor="nw",
                                    font=("Segoe UI", 10, "bold"), tags="mask")
            if selected:
                radius = max(1, min(self.px(4), (x2-x1)/5, (y2-y1)/5))
                for x in (x1, x2):
                    for y in (y1, y2):
                        self.canvas.create_rectangle(x-radius, y-radius, x+radius, y+radius,
                                                     fill=color, outline=STAGE, tags="mask")

    def preview_bounds(self, box):
        x, y, width, height = box
        x0, y0, dw, dh = self.image_box
        sx, sy = dw/self.media.width, dh/self.media.height
        return x0 + x*sx, y0 + y*sy, x0 + (x+width)*sx, y0 + (y+height)*sy

    def preview_hit(self, x, y):
        if (not self.media or self.loading or self.cancel
                or self.shown != (self.media, self.frame) or not self.image_box
                or self.new_mask_draw or self.redraw_mask):
            return None
        for key in sorted(reversed(self.preview_boxes), key=lambda value: value != self.selected):
            x1, y1, x2, y2 = self.preview_bounds(self.preview_boxes[key])
            if key == self.selected:
                rx = min(self.px(9), (x2-x1)/3)
                ry = min(self.px(9), (y2-y1)/3)
                for dx, dy in PREVIEW_CORNERS:
                    if abs(x-(x1 if dx < 0 else x2)) <= rx and abs(y-(y1 if dy < 0 else y2)) <= ry:
                        return key, (dx, dy)
            if x1 <= x <= x2 and y1 <= y <= y2:
                return key, (0, 0)
        return None

    def hover_preview(self, event):
        if not self.drag and not self.preview_drag:
            hit = self.preview_hit(event.x, event.y)
            cursor = PREVIEW_CURSORS[hit[1]] if hit else "crosshair"
            if self.canvas.cget("cursor") != cursor:
                self.canvas.configure(cursor=cursor)

    def preview_pointer(self, event):
        x, y, w, h = self.image_box
        return (event.x-x)*self.media.width/w, (event.y-y)*self.media.height/h

    def adjusted_preview_box(self, event, drag):
        x, y = self.preview_pointer(event)
        dx, dy = round(x-drag.pointer[0]), round(y-drag.pointer[1])
        bx, by, bw, bh = drag.box
        hx, hy = drag.corner
        bound_x, bound_y = self.media.width, self.media.height
        if not (hx or hy):
            return min(bound_x-bw, max(0, bx+dx)), min(bound_y-bh, max(0, by+dy)), bw, bh
        left = min(bx+bw-2, max(0, bx+dx)) if hx < 0 else bx
        top = min(by+bh-2, max(0, by+dy)) if hy < 0 else by
        right = min(bound_x, max(bx+2, bx+bw+dx)) if hx > 0 else bx+bw
        bottom = min(bound_y, max(by+2, by+bh+dy)) if hy > 0 else by+bh
        return left, top, right-left, bottom-top

    def draw_timeline(self, *, follow=False):
        self.timeline.update_display(self.frame, self.masks, self.selected,
                                     bool(self.media and not self.loading and not self.cancel),
                                     follow=follow)

    def begin_draw(self, event):
        if (not self.media or self.cancel or self.loading or self.shown != (self.media, self.frame)
                or not self.image_box):
            return
        hit = self.preview_hit(event.x, event.y)
        if hit:
            key, corner = hit
            self.pause()
            self.canvas.focus_set()
            self.pick_mask(key)
            self.preview_drag = PreviewDrag(key, self.frame, corner, self.preview_pointer(event),
                                            self.preview_boxes[key])
            self.canvas.configure(cursor=PREVIEW_CURSORS[corner])
            return
        x0, y0, w, h = self.image_box
        if not (x0 <= event.x <= x0+w and y0 <= event.y <= y0+h):
            return
        self.pause()
        self.canvas.focus_set()
        self.drag = event.x, event.y

    def move_draw(self, event):
        if self.preview_drag:
            self.paint_preview_masks(self.adjusted_preview_box(event, self.preview_drag))
        elif self.drag:
            self.canvas.delete("drag")
            x, y = self.clamp_canvas(event)
            key = self.selected if self.redraw_mask else self.serial+1
            self.canvas.create_rectangle(*self.drag, x, y, outline=mask_color(key), width=self.px(2), tags="drag")

    def clamp_canvas(self, event):
        x, y, w, h = self.image_box
        return min(max(event.x, x), x+w), min(max(event.y, y), y+h)

    def finish_draw(self, event):
        if self.preview_drag:
            drag, self.preview_drag = self.preview_drag, None
            if self.frame == drag.frame and self.selected == drag.key and not self.cancel:
                box = self.adjusted_preview_box(event, drag)
                if box != drag.box:
                    self.set_keyframe(box)
            self.paint_preview_masks()
            self.hover_preview(event)
            return
        if not self.drag:
            return
        x0, y0, dw, dh = self.image_box
        ex, ey = self.clamp_canvas(event)
        x1, x2 = sorted(round((x-x0)*self.media.width/dw) for x in (self.drag[0], ex))
        y1, y2 = sorted(round((y-y0)*self.media.height/dh) for y in (self.drag[1], ey))
        self.drag = None
        self.canvas.delete("drag")
        if x2-x1 < 2 or y2-y1 < 2:
            return
        box = x1, y1, x2-x1, y2-y1
        if self.redraw_mask and self.selected in self.masks:
            self.redraw_mask = False
            self.set_keyframe(box)
            return
        self.serial += 1
        start = float(self.frame / self.media.rate)
        stop = min(self.media.duration, start+2)
        mask = Mask(*box, start, stop, (Keyframe(self.frame, box),))
        self.redraw_mask = self.new_mask_draw = False
        self.store_mask(self.serial, mask)
        self.status.set("遮罩已保存，可在右侧调整起止时间。")

    def store_mask(self, key, mask):
        iid = str(key)
        self.masks[key] = mask
        self.selected = key
        values = (f"遮罩 {key}", timestamp(mask.start), timestamp(mask.stop))
        if self.tree.exists(iid):
            self.tree.item(iid, values=values)
        else:
            self.tree.tag_configure(iid, foreground=mask_color(key))
            self.tree.insert("", "end", iid=iid, values=values, tags=(iid,))
        self.tree.selection_set(iid)
        self.tree.see(iid)
        self.populate_fields()
        self.draw_frame()
        self.draw_timeline()
        self.refresh_controls()

    def select_mask(self, _):
        keys = self.tree.selection()
        if keys:
            self.pick_mask(int(keys[0]))

    def pick_mask(self, key):
        if key in self.masks and key != self.selected:
            self.selected = key
            self.redraw_mask = False
            self.new_mask_draw = False
            self.tree.selection_set(str(key))
            self.tree.see(str(key))
            self.populate_fields()
            self.draw_frame()
            self.draw_timeline()
            self.refresh_controls()

    def populate_fields(self):
        mask = self.masks.get(self.selected)
        if mask:
            ttk.Style(self.root).map("Treeview", background=[("selected", mask_color(self.selected))])
        values = (timestamp(mask.start), timestamp(mask.stop)) if mask else ("", "")
        for field, value in zip(self.time_fields, values):
            field.set(value)

    def new_mask(self):
        self.new_mask_draw = True
        self.selected = None
        self.redraw_mask = False
        self.tree.selection_remove(*self.tree.selection())
        self.populate_fields()
        self.refresh_controls()
        self.draw_frame()
        self.draw_timeline()
        self.status.set("在画面上拖出新遮罩。")

    def redraw_selected(self):
        self.redraw_mask = True
        if self.keyframe_interval() is None:
            self.seek_selected()
        else:
            self.pause()
        self.status.set("拖框替换选中遮罩的位置和大小。")

    def seek_selected(self, *, focus=False):
        if self.selected in self.masks:
            self.pause()
            self.seek_frame(edge_frame(self.masks[self.selected].start, self.media.rate))
            if focus:
                self.timeline.focus_selection()

    def delete_mask(self):
        if not self.cancel and self.selected in self.masks:
            key = self.selected
            self.selected = None
            del self.masks[key]
            self.tree.delete(str(key))
            self.new_mask()
            self.draw_timeline()
            self.status.set("已删除遮罩。")

    def use_playhead(self, index):
        frame = self.frame + int(index == 1)
        self.time_fields[index].set(timestamp(min(self.media.duration, float(frame / self.media.rate))))
        self.apply_fields()

    def apply_fields(self):
        if self.selected not in self.masks or self.cancel:
            return True
        current = self.masks[self.selected]
        try:
            start, stop = (parse_time(field.get()) for field in self.time_fields)
            if abs(stop-self.media.duration) <= 0.000501:
                stop = self.media.duration
            mask = replace(current, start=start, stop=stop)
            mask.validate(self.media)
            first, end = (edge_frame(value, self.media.rate) for value in (start, stop))
            end = min(end, self.timeline.count)
            if first >= end:
                raise ValueError("开始和结束之间至少需要一帧。")
            mask = replace(mask, start=float(first/self.media.rate),
                           stop=min(self.media.duration, float(end/self.media.rate)))
        except ValueError as error:
            self.status.set(str(error))
            return False
        if mask != self.masks[self.selected]:
            self.store_mask(self.selected, mask)
        self.status.set("已应用遮罩设置。")
        return True

    def keyframe_interval(self):
        if self.media and self.selected in self.masks:
            first, end = self.timeline.endpoints(self.selected)
            if first <= self.frame < end:
                return first, end
        return None

    def set_keyframe(self, box):
        interval = self.keyframe_interval()
        if not interval or self.cancel:
            self.status.set("请先将播放头移入遮罩的生效时间。")
            return
        mask = self.masks[self.selected]
        points = {point.frame: point for point in mask.keyframes}
        if not points and self.frame > interval[0]:
            first = interval[0]
            points[first] = Keyframe(first, mask.rectangle(first))
        points[self.frame] = Keyframe(self.frame, box)
        self.store_mask(self.selected, replace(mask, keyframes=tuple(points[f] for f in sorted(points))))
        self.status.set("已保存当前帧的位置。")

    def remove_keyframe(self, key, frame):
        if self.loading or self.cancel or key not in self.masks:
            return
        mask = self.masks[key]
        points = tuple(point for point in mask.keyframes if point.frame != frame)
        if points and points != mask.keyframes:
            self.store_mask(key, replace(mask, keyframes=points))
            self.status.set("已删除该帧的位置记录。")

    def save_dialog(self):
        if not self.media or not self.masks or self.loading or self.cancel or not self.apply_fields():
            return
        initial = f"{self.media.path.stem}-修复.mp4"
        path = filedialog.asksaveasfilename(parent=self.root, title="导出完整视频",
                                            initialfile=initial, defaultextension=".mp4",
                                            filetypes=[("MP4 视频", "*.mp4"), ("Matroska 视频", "*.mkv")])
        if path:
            self.start_export(Path(path))

    def start_export(self, path):
        started = perf_counter()
        self.pause()
        self.cancel = Event()
        cancel = self.cancel
        self.destination = path
        media, masks = self.media, tuple(self.masks.values())
        processor_id = self.processor_id
        encoding = self.export_encoding
        self.status.set("正在初始化视频处理器" if self.warm_processors else "正在准备导出")
        self.progress.set(None)
        self.refresh_controls()

        def worker():
            def progress(message, done, total):
                self.events.put(("progress", message, done, total))
            try:
                if self.warm_processors:
                    require_video_tools()
                    available_processors()
                    if cancel.is_set():
                        raise ExportCancelled()
                result = export(media, masks, path, progress, cancel, processor_id=processor_id, encoding=encoding)
                self.events.put(("export_done", result, None, perf_counter() - started))
            except ExportCancelled:
                self.events.put(("export_done", None, None))
            except Exception as error:
                self.events.put(("export_done", None, error))
        Thread(target=worker, daemon=True).start()

    def request_cancel(self):
        if self.cancel:
            self.cancel.set()
            self.cancel_button.configure(state="disabled")
            self.status.set("正在取消导出")

    def handle_progress(self, message, done, total):
        if self.cancel and self.cancel.is_set():
            return
        self.status.set(message)
        self.progress.set(100*done/total if total else None)

    def finish_export(self, result, error, elapsed=0):
        self.cancel = None
        self.progress.set(100 if result else 0)
        self.refresh_controls()
        if self.closing:
            self.root.destroy()
        elif isinstance(error, MissingRuntime):
            self.show_missing_runtime()
        elif error:
            self.status.set("导出失败")
            messagebox.showerror("导出失败", str(error), parent=self.root)
        elif result:
            timing = " · 已对齐时间戳" if result["normalized"] else ""
            device = f" · {result['processor']}" if result["processor"] else ""
            self.status.set(f"导出完成 · {self.destination.name} · 修复 {result['repaired']} 帧{device}{timing}")
            self.show_export_complete(elapsed)
        else:
            self.status.set("导出已取消")

    def show_export_complete(self, elapsed):
        dialog = tk.Toplevel(self.root, bg=BG)
        dialog.withdraw()
        dialog.title("视频处理完成")
        style_window(dialog)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        px = self.px
        panel = Panel(dialog, px, padding=20)
        panel.pack(padx=px(9), pady=px(9))
        body = panel.content
        try:
            with Image.open(EXPORT_ART) as art:
                size = min(px(64), dialog.winfo_screenheight() // 8)
                art.thumbnail((size, size), Image.Resampling.LANCZOS)
                badge = ttk.Label(body, style="Panel.TLabel")
                badge.photo = ImageTk.PhotoImage(art, master=badge)
                badge.configure(image=badge.photo)
                badge.pack(pady=(0, px(5)))
        except OSError:
            pass

        ttk.Label(body, text="视频处理完成", style="Completion.TLabel").pack(padx=px(38))
        duration = timestamp(round(elapsed)).partition(".")[0]
        ttk.Label(body, text=f"用时 {duration}", style="Timecode.TLabel").pack(pady=(px(8), px(16)))
        close = PillButton(body, px, "确定", dialog.destroy, primary=True, width=100)
        close.pack()
        panel.size_to_content()
        dialog.update_idletasks()

        def activate(event):
            if event.widget is dialog:
                center_on_owner(dialog, self.root)
                dialog.grab_set()
                close.focus_set()

        dialog.bind("<Map>", activate, add="+")
        dialog.deiconify()

    def poll(self):
        while True:
            try:
                event, *args = self.events.get_nowait()
            except Empty:
                break
            if event == "loaded":
                self.on_loaded(*args)
            elif event == "load_error":
                self.loading = False
                self.status.set("导入失败")
                self.refresh_controls()
                messagebox.showerror("导入失败", args[0], parent=self.root)
            elif event == "preview":
                self.preview_busy = False
                media, frame, data, error = args
                if media == self.media and frame == self.frame and not self.player:
                    if data:
                        self.show_image(media, frame, data)
                    else:
                        self.preview_failed = (media, frame)
                        self.status.set(f"预览失败 · {error}")
                if not self.preview_timer:
                    self.request_preview()
            elif event == "progress":
                self.handle_progress(*args)
            elif event == "processor_choices":
                render, items, hardware_encoding, error = args
                render(items, hardware_encoding, error)
            elif event == "update_ui":
                dialog, callback, values = args
                if dialog is self.about_dialog and dialog.winfo_exists():
                    callback(*values)
                    if self.closing:
                        return
            elif event == "export_done":
                self.finish_export(*args)
                if self.closing:
                    return
        self.root.after(40, self.poll)

    def close(self):
        self.pause()
        if not self.cancel:
            self.root.destroy()
        elif messagebox.askyesno("退出", "取消当前导出并退出？", parent=self.root):
            self.closing = True
            self.request_cancel()


def warm_up_processors():
    try:
        available_processors()
    except (ImportError, OSError, RuntimeError):
        # The settings and export paths report errors when the user needs the backend.
        pass


def main(warm_processors=False):
    # Tk 8.6 lays out this window at the primary monitor's DPI. Enable native
    # system-DPI rendering before Tk creates any Windows handles.
    ctypes.windll.user32.SetProcessDPIAware()
    # Group the window under Freeman in the Windows taskbar.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(APP_ID))
    root = tk.Tk()
    App(root, warm_processors=warm_processors)
    if warm_processors:
        def start_probe(event):
            if event.widget is root:
                root.unbind("<Map>", on_map)
                root.after_idle(lambda: Thread(target=warm_up_processors, daemon=True).start())
        on_map = root.bind("<Map>", start_probe, add="+")
    ready = os.environ.pop("FREEMAN_UPDATE_READY", None)
    if ready:
        def mark_ready():
            if root.winfo_viewable():
                Path(ready).touch()
            else:
                root.after(50, mark_ready)
        root.after_idle(mark_ready)
    root.mainloop()


if __name__ == "__main__":
    main()
