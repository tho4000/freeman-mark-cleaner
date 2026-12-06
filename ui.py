import ctypes as ct
from colorsys import hsv_to_rgb
from ctypes import wintypes as win
from math import cos, pi, sin
import tkinter as tk
from tkinter import font, ttk


BG = "#101318"
PANEL = "#1a2028"
FIELD = "#242d38"
STAGE = "#090d13"
BORDER = "#303c49"
FG = "#f0f3f8"
MUTED = "#a3afbe"
ACCENT = "#a7ebd7"
MASK_ACCENT = "#ffd45e"
_MASK_COLORS = (MASK_ACCENT, "#b7a8fc", "#a7ebd7", "#e9ad87", "#93bbea", "#e4a4bf", "#c8d696")


def mask_color(key):
    if key <= len(_MASK_COLORS):
        return _MASK_COLORS[key - 1]
    rgb = hsv_to_rgb((key * .61803398875) % 1, .58, .95)
    return "#" + "".join(f"{round(channel * 255):02x}" for channel in rgb)


def style_window(window, icon=None, *, show_caption=False):
    """Style the native Windows frame after Tk maps its wrapper window."""
    user32 = ct.windll.user32
    user32.GetAncestor.argtypes = (win.HWND, win.UINT)
    user32.GetAncestor.restype = win.HWND
    user32.SendMessageW.argtypes = (win.HWND, win.UINT, win.WPARAM, win.LPARAM)
    user32.SendMessageW.restype = win.LPARAM
    user32.DestroyIcon.argtypes = (win.HANDLE,)
    user32.RedrawWindow.argtypes = (win.HWND, ct.POINTER(win.RECT), win.HANDLE, win.UINT)
    user32.RedrawWindow.restype = win.BOOL
    handles = []
    styled = None
    repaint = None

    def repaint_caption(hwnd):
        nonlocal repaint
        repaint = None
        # Windows can paint the initial caption before the DWM attributes take effect.
        # RDW_INVALIDATE | RDW_NOCHILDREN | RDW_UPDATENOW | RDW_FRAME
        user32.RedrawWindow(hwnd, None, None, 0x0541)

    def apply(event):
        nonlocal styled, repaint
        if event.widget is not window:
            return
        hwnd = user32.GetAncestor(window.winfo_id(), 2)  # GA_ROOT, the Tk wrapper
        if not hwnd or hwnd == styled:
            return
        styled = hwnd
        value = ct.c_uint(1)
        set_attribute = ct.windll.dwmapi.DwmSetWindowAttribute
        if set_attribute(win.HWND(hwnd), 20, ct.byref(value), ct.sizeof(value)) < 0:
            set_attribute(win.HWND(hwnd), 19, ct.byref(value), ct.sizeof(value))
        for attribute, color in ((34, BG), (35, BG), (36, FG if show_caption or not icon else BG)):
            red, green, blue = bytes.fromhex(color[1:])
            value = ct.c_uint(red | green << 8 | blue << 16)
            set_attribute(win.HWND(hwnd), attribute, ct.byref(value), ct.sizeof(value))

        # Reserve the small icon slot for a transparent caption icon. The shell
        # can still use the full-size application icon from the large slot.
        user32.CreateIcon.argtypes = (win.HINSTANCE, ct.c_int, ct.c_int, win.BYTE, win.BYTE,
                                      ct.c_char_p, ct.c_char_p)
        user32.CreateIcon.restype = win.HANDLE
        if not show_caption:
            blank = user32.CreateIcon(None, 16, 16, 1, 1, b"\xff" * 32, b"\x00" * 32)
            if blank:
                handles.append(blank)
                user32.SendMessageW(hwnd, 0x80, 0, blank)  # WM_SETICON, ICON_SMALL

        if icon:
            user32.LoadImageW.argtypes = (win.HINSTANCE, win.LPCWSTR, win.UINT, ct.c_int, ct.c_int, win.UINT)
            user32.LoadImageW.restype = win.HANDLE
            dpi = user32.GetDpiForWindow(win.HWND(hwnd))
            icon_slots = [(1, 11)]
            if show_caption:
                icon_slots.append((0, 49))
            for slot, metric in icon_slots:
                size = user32.GetSystemMetricsForDpi(metric, dpi)
                handle = user32.LoadImageW(None, str(icon), 1, size, size, 0x10)
                if handle:
                    handles.append(handle)
                    user32.SendMessageW(hwnd, 0x80, slot, handle)

        if repaint is not None:
            window.after_cancel(repaint)
        repaint = window.after_idle(repaint_caption, hwnd)

    def release(event):
        if event.widget is window:
            if repaint is not None:
                window.after_cancel(repaint)
            for handle in handles:
                user32.DestroyIcon(handle)

    window.bind("<Map>", apply, add="+")
    window.bind("<Destroy>", release, add="+")


def center_on_owner(dialog, owner):
    user32 = ct.windll.user32
    child = win.HWND(user32.GetAncestor(dialog.winfo_id(), 2))
    parent = win.HWND(user32.GetAncestor(owner.winfo_id(), 2))
    outer = win.RECT()
    if not user32.GetWindowRect(child, ct.byref(outer)):
        return

    def frame(hwnd):
        bounds = win.RECT()
        # The visible DWM frame excludes the invisible resize border.
        if ct.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ct.byref(bounds), ct.sizeof(bounds)) != 0:
            user32.GetWindowRect(hwnd, ct.byref(bounds))
        return bounds

    source, target = frame(child), frame(parent)
    dx = (target.left + target.right - source.left - source.right) // 2
    dy = (target.top + target.bottom - source.top - source.bottom) // 2
    user32.SetWindowPos(child, None, outer.left + dx, outer.top + dy, 0, 0, 0x15)


def rounded(canvas, x1, y1, x2, y2, radius, **options):
    r = max(0, min(radius, (x2-x1)/2, (y2-y1)/2))
    return canvas.create_polygon(
        x1+r, y1, x2-r, y1, x2, y1, x2, y1+r,
        x2, y2-r, x2, y2, x2-r, y2, x1+r, y2,
        x1, y2, x1, y2-r, x1, y1+r, x1, y1,
        smooth=True, splinesteps=18, **options,
    )


class Panel(tk.Canvas):
    def __init__(self, parent, px, padding=12):
        super().__init__(parent, bg=BG, highlightthickness=0, borderwidth=0, width=1, height=1)
        self.px = px
        self.pad = px(padding)
        self.content = ttk.Frame(self, style="Panel.TFrame")
        self.surface = self.create_window(self.pad, self.pad, anchor="nw", window=self.content)
        self.bind("<Configure>", self.reflow)

    def size_to_content(self, height=True):
        self.content.update_idletasks()
        self.configure(width=self.content.winfo_reqwidth()+2*self.pad)
        if height:
            self.configure(height=self.content.winfo_reqheight()+2*self.pad)

    def reflow(self, event):
        self.delete("panel")
        item = rounded(self, 1, 1, event.width-1, event.height-1, self.px(13),
                       fill=PANEL, outline=BORDER, width=self.px(1), tags="panel")
        self.tag_lower(item)
        self.itemconfigure(self.surface, width=max(1, event.width-2*self.pad),
                           height=max(1, event.height-2*self.pad))


class PillProgress(tk.Canvas):
    def __init__(self, parent, px):
        super().__init__(parent, bg=BG, width=px(190), height=px(24), highlightthickness=0, borderwidth=0)
        self.px = px
        self.value = 0
        self.phase = 0
        self.animation = None
        self.face = font.Font(root=parent, family="Segoe UI", size=9, weight="bold")
        self.bind("<Configure>", self._paint)

    def set(self, value):
        if value is None:
            if self.animation is None:
                self.value = None
                self.phase = 0
                self._animate()
        else:
            self._stop()
            self.value = min(100, max(0, value))
            self._paint()

    def _stop(self):
        if self.animation is not None:
            self.after_cancel(self.animation)
            self.animation = None

    def destroy(self):
        self._stop()
        super().destroy()

    def _animate(self):
        self._paint()
        self.phase = (self.phase + 0.03) % 2
        self.animation = self.after(25, self._animate)

    def _capsule(self, left, right, center, height, color):
        if right - left <= height:
            radius = (right - left) / 2
            self.create_oval(left, center-radius, right, center+radius, fill=color, outline="", tags="progress")
        else:
            radius = height / 2
            self.create_line(left+radius, center, right-radius, center, width=height,
                             capstyle=tk.ROUND, fill=color, tags="progress")

    def _paint(self, _=None):
        self.delete("progress")
        w, h = self.winfo_width(), self.winfo_height()
        inset = self.px(2)
        if w <= 2*inset or h <= 2*inset:
            return
        self._capsule(1, w-1, h/2, h-2, BORDER)
        self._capsule(inset, w-inset, h/2, h-2*inset, FIELD)
        track = w - 2*inset
        if self.value is None:
            length = track * 0.28
            left = inset + (track - length) * (1 - abs(self.phase - 1))
            label = "…"
        else:
            length = track * self.value / 100
            left = inset
            label = f"{self.value:.0f}%"
        if length > 0:
            self._capsule(left, left+length, h/2, h-2*inset, "#2f6d5d")
        self.create_text(w/2, h/2, text=label, font=self.face, fill=FG, tags=("progress", "progress-label"))


class PillButton(tk.Canvas):
    def __init__(self, parent, px, text, command, *, primary=False, compact=False,
                 parent_bg=PANEL, width=0, accent=None, symbol=None, left_align=False):
        self.px = px
        self.label = text
        self.symbol = symbol
        self.left_align = left_align
        self.command = command
        self.primary = primary
        self.accent = accent
        self.compact = compact
        self.min_width = width
        self.enabled = True
        self.hovered = False
        self.pressed = False
        self.face = font.Font(root=parent, family="Microsoft YaHei UI", size=9,
                              weight="bold" if primary else "normal")
        super().__init__(parent, bg=parent_bg, borderwidth=0, highlightthickness=0,
                         cursor="hand2", takefocus=True)
        self._set_size()
        self.bind("<Configure>", self._paint)
        self.bind("<Enter>", lambda _: self._hover(True))
        self.bind("<Leave>", lambda _: self._hover(False))
        self.bind("<FocusIn>", self._paint)
        self.bind("<FocusOut>", self._paint)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<space>", self._activate)
        self.bind("<Return>", self._activate)

    def configure(self, cnf=None, **options):
        if "text" in options or "symbol" in options:
            self.label = options.pop("text", self.label)
            self.symbol = options.pop("symbol", self.symbol)
            self._set_size()
        if "state" in options:
            self.enabled = options.pop("state") != "disabled"
            if not self.enabled:
                self.pressed = False
            options.update(takefocus=self.enabled, cursor="hand2" if self.enabled else "")
        result = super().configure(cnf, **options) if options or cnf is not None else None
        self._paint()
        return result

    def _set_size(self):
        pad = self.px(9 if self.compact else 13)
        symbol_space = self.px(20) if self.symbol and self.label else 0
        super().configure(width=max(self.px(self.min_width), self.face.measure(self.label)+2*pad+symbol_space),
                          height=self.px(26 if self.compact else 33))

    def _paint(self, _=None):
        self.delete("button")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 3 or h < 3:
            return
        focused = self == self.focus_get() and self.enabled
        if not self.enabled:
            fill, ink = FIELD, "#798697"
        elif self.primary:
            if self.accent == MASK_ACCENT:
                fill = "#e9b947" if self.pressed else "#ffe08b" if self.hovered else MASK_ACCENT
                ink = "#302208"
            else:
                fill, ink = ("#82cfbb" if self.pressed else "#c2f5e6" if self.hovered else ACCENT), "#102b29"
        else:
            fill = "#293341" if self.pressed else "#344353" if self.hovered else FIELD
            ink = self.accent or FG
        rounded(self, 1, 1, w-1, h-1, h/2, fill=fill,
                outline=(self.accent or ACCENT) if focused else BORDER if not self.primary else "",
                width=self.px(1), tags="button")
        if self.symbol == "gear":
            center_x, center_y = w/2, h/2
            points = []
            for tooth in range(8):
                for offset, radius in ((-.5, 8), (-.28, 11), (.28, 11), (.5, 8)):
                    angle = (tooth + offset) * pi/4
                    radial = self.px(radius)
                    points.append((center_x + cos(angle)*radial, center_y + sin(angle)*radial))
            self.create_polygon(points, fill=ink, tags="button")
            r = self.px(3.5)
            self.create_oval(center_x-r, center_y-r, center_x+r, center_y+r,
                             fill=fill, outline="", tags="button")
            return
        text_x = self.px(14) if self.left_align else w/2
        if self.symbol:
            left = (w - self.face.measure(self.label) - self.px(20))/2
            top = (h - self.px(14))/2
            if self.symbol == "play":
                points = ((0, 2), (0, 0), (2, 0), (13, 6), (14, 7), (13, 8),
                          (2, 14), (0, 14), (0, 12))
                coords = [(left+self.px(x), top+self.px(y)) for x, y in points]
                self.create_polygon(coords, smooth=True, fill=ink, tags="button")
            else:
                for offset in (1, 9):
                    rounded(self, left+self.px(offset), top, left+self.px(offset+4), top+self.px(14),
                            self.px(2), fill=ink, tags="button")
            text_x += self.px(10)
        self.create_text(text_x, h/2, text=self.label, fill=ink, font=self.face,
                         anchor="w" if self.left_align else "center", tags="button")

    def _hover(self, inside):
        self.hovered = inside
        self._paint()

    def _press(self, _):
        if self.enabled:
            self.pressed = True
            self.focus_set()
            self._paint()

    def _release(self, event):
        activate = self.pressed and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self.pressed = False
        self._paint()
        if activate:
            self._activate()

    def _activate(self, _=None):
        if self.enabled:
            self.command()
        return "break"


class DropdownMenu(tk.Toplevel):
    def __init__(self, anchor, px, actions):
        super().__init__(anchor.winfo_toplevel(), bg=BG)
        self.withdraw()
        self.anchor = anchor
        self.overrideredirect(True)
        self.transient(anchor.winfo_toplevel())
        panel = Panel(self, px, padding=7)
        panel.pack(fill="both", expand=True)

        def activate(command):
            self.dismiss()
            command()

        self.rows = []
        for label, command in actions:
            button = PillButton(panel.content, px, label, lambda action=command: activate(action),
                                width=152, left_align=True)
            button.pack(fill="x", pady=px(2))
            self.rows.append(button)
        panel.size_to_content()
        self.update_idletasks()
        x = anchor.winfo_rootx() + anchor.winfo_width() - self.winfo_reqwidth()
        y = anchor.winfo_rooty() + anchor.winfo_height() + px(6)
        self.geometry(f"+{x}+{y}")
        self.bind("<Escape>", self.dismiss)
        self.bind("<Down>", lambda _: self.step(1))
        self.bind("<Up>", lambda _: self.step(-1))
        owner = anchor.winfo_toplevel()
        click_binding = owner.bind("<ButtonPress>", self.dismiss_outside, add="+")
        focus_binding = owner.bind("<FocusOut>", self.check_focus, add="+")
        owner_geometry = owner.winfo_geometry()

        def dismiss_on_configure(event):
            if event.widget is owner and owner.winfo_geometry() != owner_geometry:
                self.destroy()

        configure_binding = owner.bind("<Configure>", dismiss_on_configure, add="+")

        def unbind_owner(event):
            if event.widget is self and owner.winfo_exists():
                owner.unbind("<ButtonPress>", click_binding)
                owner.unbind("<FocusOut>", focus_binding)
                owner.unbind("<Configure>", configure_binding)

        self.bind("<FocusOut>", self.check_focus, add="+")
        self.bind("<Destroy>", unbind_owner, add="+")
        self.deiconify()
        self.update_idletasks()
        self.rows[0].focus_set()

    def dismiss(self, _=None):
        self.destroy()
        self.anchor.focus_set()

    def dismiss_outside(self, event):
        if event.widget is not self.anchor:
            self.destroy()

    def check_focus(self, _):
        self.anchor.after_idle(self.dismiss_if_inactive)

    def dismiss_if_inactive(self):
        if self.winfo_exists() and self.focus_displayof() is None:
            self.destroy()

    def step(self, delta):
        focused = self.focus_get()
        index = self.rows.index(focused) if focused in self.rows else 0
        self.rows[(index+delta) % len(self.rows)].focus_set()
        return "break"
