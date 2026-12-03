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
COLORS = ("#a7ebd7", "#b7a8fc", "#e9ad87", "#93bbea", "#e4a4bf", "#c8d696")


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
                 parent_bg=PANEL, width=0, accent=None):
        self.px = px
        self.label = text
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
        if "text" in options:
            self.label = options.pop("text")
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
        super().configure(width=max(self.px(self.min_width), self.face.measure(self.label)+2*pad),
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
        self.create_text(w/2, h/2, text=self.label, fill=ink, font=self.face, tags="button")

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
