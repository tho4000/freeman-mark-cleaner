from threading import Event, Thread
import shutil
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

from release_paths import APP_DISPLAY_VERSION
from ui import PANEL, PillButton, PillProgress, center_on_owner, style_window
import updates


def show_about(app, icon):
    root, px = app.root, app.px
    dialog = tk.Toplevel(root, bg=PANEL)
    dialog.withdraw()
    dialog.title("关于")
    style_window(dialog)
    dialog.transient(root)
    dialog.resizable(False, False)
    body = ttk.Frame(dialog, style="Panel.TFrame", padding=px(18))
    body.pack(fill="both", expand=True)
    with Image.open(icon) as art:
        art.thumbnail((px(54), px(54)), Image.Resampling.LANCZOS)
        image = ImageTk.PhotoImage(art, master=dialog)
    badge = ttk.Label(body, image=image, style="Panel.TLabel")
    badge.image = image
    badge.pack()
    ttk.Label(body, text="Freeman Mark Cleaner", style="Completion.TLabel").pack(pady=(px(6), 0))
    ttk.Label(body, text=f"版本 {APP_DISPLAY_VERSION}", style="PanelMuted.TLabel").pack()
    ttk.Label(body, text="© 2026 Freeman Mark Cleaner 项目 · 保留所有权利",
              style="PanelMuted.TLabel").pack(pady=(px(6), 0))
    ttk.Label(body, text="第三方组件适用各自的许可。", style="PanelMuted.TLabel").pack()
    status = tk.StringVar(dialog)
    ttk.Label(body, textvariable=status, style="Panel.TLabel", wraplength=px(390),
              justify="center").pack(pady=(px(10), px(5)))
    progress = PillProgress(body, px)
    progress.configure(bg=PANEL)
    actions = ttk.Frame(body, style="Panel.TFrame")
    actions.pack()
    candidate = None
    cancel = Event()
    mode = "idle"

    def post(callback, *args):
        app.events.put(("update_ui", dialog, callback, args))

    def close():
        if mode == "download":
            cancel.set()
            status.set("正在取消下载…")
        elif mode != "install":
            dialog.destroy()

    def release_busy(text):
        nonlocal mode
        mode = "idle"
        progress.set(0)
        status.set(text)
        action.configure(text="下载并更新" if candidate else "检查更新", state="normal")
        dismiss.configure(text="关闭")

    def found(result):
        nonlocal candidate
        candidate = result
        if result is None:
            release_busy("当前已是最新版本。")
        else:
            size = result.size / 1024**2
            notice = "\n重启会结束当前遮罩编辑。" if app.masks else ""
            release_busy(f"发现 {result.version} · {size:.1f} MB\n{result.notes[:260]}{notice}")

    def report(done, total):
        progress.set(100 * done / total)
        status.set(f"正在下载 · {done / 1024**2:.1f} / {total / 1024**2:.1f} MB")

    def install(work):
        nonlocal mode
        if cancel.is_set():
            shutil.rmtree(work, ignore_errors=True)
            release_busy("已取消下载。")
            return
        mode = "install"
        progress.set(100)
        status.set("验证通过，正在安装并重启…")
        try:
            updates.start_install(work)
        except OSError as error:
            shutil.rmtree(work, ignore_errors=True)
            release_busy(str(error))
        else:
            app.pause()
            app.closing = True
            root.destroy()

    def begin():
        nonlocal mode
        download = candidate
        mode = "download" if download else "check"
        cancel.clear()
        action.configure(state="disabled")
        status.set("正在下载…" if download else "正在检查更新…")
        if download:
            dismiss.configure(text="取消下载")
            progress.pack(before=actions, pady=(0, px(8)))
            progress.set(None)

        def worker():
            try:
                if download:
                    path = updates.download(download, lambda a, b: post(report, a, b), cancel)
                    post(install, path)
                else:
                    post(found, updates.check_update())
            except updates.DownloadCancelled:
                post(release_busy, "已取消下载。")
            except Exception as error:
                post(release_busy, str(error))

        Thread(target=worker, daemon=True).start()

    action = PillButton(actions, px, "检查更新", begin, primary=True, width=104)
    action.pack(side="left", padx=(0, px(6)))
    dismiss = PillButton(actions, px, "关闭", close, width=70)
    dismiss.pack(side="left")
    dialog.protocol("WM_DELETE_WINDOW", close)
    dialog.bind("<Escape>", lambda _: close())

    def activate(event):
        if event.widget is dialog:
            center_on_owner(dialog, root)
            dialog.grab_set()
            action.focus_set()

    dialog.bind("<Map>", activate, add="+")
    dialog.deiconify()
    return dialog
