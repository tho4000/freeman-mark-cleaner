import math
from queue import Empty
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageEnhance, ImageOps, ImageTk

from thumbnails import Thumbnails
from ui import BORDER, MASK_ACCENT, STAGE, PillButton, mask_color, rounded
from video import edge_frame, timestamp


class Timeline(ttk.Frame):
    """A frame-addressed view over the video, with bounded zoom and mask hit areas."""

    def __init__(self, parent, px, palette, seek, select, move_edge, step, remove_keyframe):
        super().__init__(parent, style="Panel.TFrame")
        self.px = px
        self.bg, self.field, self.fg, self.muted = palette
        self.seek = seek
        self.select = select
        self.move_edge = move_edge
        self.step = step
        self.remove_keyframe = remove_keyframe
        self.media = None
        self.count = 1
        self.start = 0.0
        self.span = 1.0
        self.frame = 0
        self.masks = {}
        self.selected = None
        self.editable = False
        self.regions = []
        self.handles = {}
        self.drag = None
        self.pan_origin = None
        self.edge_focus = None
        self.last_hit = None
        self.dirty = True
        self.readout = tk.StringVar()
        self.loader = None
        self.clip = 0
        self.generation = 0
        self.thumb_timer = None
        self.thumb_poll = None
        self.thumb_waiting = None
        self.thumb_key = None
        self.thumb_frames = ()
        self.thumb_images = {}
        self.strip_picture = None
        self.strip_cache_key = None
        self.strip_base_key = None

        bar = ttk.Frame(self, style="Panel.TFrame")
        bar.pack(fill="x", pady=(0, px(6)))
        ttk.Label(bar, text="时间轴", style="Heading.TLabel").pack(side="left", padx=(0, px(12)))
        self.out_button = PillButton(bar, px, "−", lambda: self.zoom(2), compact=True, width=28)
        self.in_button = PillButton(bar, px, "+", lambda: self.zoom(.5), compact=True, width=28)
        self.fit_button = PillButton(bar, px, "全片", self.fit, compact=True)
        self.focus_button = PillButton(bar, px, "聚焦遮罩", self.focus_selection, compact=True,
                                       accent=MASK_ACCENT)
        for button in (self.out_button, self.in_button, self.fit_button, self.focus_button):
            button.pack(side="left", padx=(0, px(4)))
        ttk.Label(bar, textvariable=self.readout, style="PanelMuted.TLabel").pack(side="right")
        ttk.Label(bar, text="滚轮缩放", style="PanelMuted.TLabel").pack(side="left", padx=px(5))
        self.canvas = tk.Canvas(self, bg=self.bg, height=px(125), highlightthickness=0, takefocus=True)
        self.canvas.pack(fill="x")
        self.scrollbar = ttk.Scrollbar(self, orient="horizontal", command=self.scroll)
        self.scrollbar.pack(fill="x", pady=(0, px(4)))
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.motion)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<Double-Button-1>", self.double_click)
        self.canvas.bind("<ButtonPress-2>", self.start_pan)
        self.canvas.bind("<B2-Motion>", self.pan)
        self.canvas.bind("<ButtonRelease-2>", lambda _: self.end_pan())
        self.canvas.bind("<ButtonPress-3>", self.show_keyframe_menu)
        self.canvas.bind("<MouseWheel>", self.wheel)
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Left>", lambda _: self.jog(-1))
        self.canvas.bind("<Right>", lambda _: self.jog(1))
        self.canvas.bind("<Shift-Left>", lambda _: self.jog(-10))
        self.canvas.bind("<Shift-Right>", lambda _: self.jog(10))
        self.canvas.bind("<Alt-Left>", lambda _: self.nudge(-1))
        self.canvas.bind("<Alt-Right>", lambda _: self.nudge(1))
        self.canvas.bind("<Key-f>", lambda _: self.focus_selection())
        self.keyframe_menu = tk.Menu(self.canvas, tearoff=False, bg=self.bg, fg=self.fg, activeforeground=STAGE)
        self.keyframe_menu.add_command(label="删除关键帧")
        self.bind("<Destroy>", self.destroy_loader)
        self.draw()

    @property
    def left(self):
        return self.px(13)

    @property
    def width(self):
        return max(1, self.canvas.winfo_width() - 2*self.left)

    @property
    def right(self):
        return self.left + self.width

    def set_media(self, media):
        self.media = media
        self.count = max(1, round(media.duration * float(media.rate)))
        self.start = 0.0
        self.span = float(self.count)
        self.drag = None
        self.last_hit = None
        self.edge_focus = None
        self.dirty = True
        self.clip += 1
        self.thumb_key = None
        self.thumb_images = {}
        if not self.loader:
            self.loader = Thumbnails()

    def destroy_loader(self, event):
        if event.widget is not self:
            return
        for timer in (self.thumb_timer, self.thumb_poll):
            if timer:
                self.after_cancel(timer)
        if self.loader:
            self.loader.close()

    def request_thumbnails(self):
        tiles = max(1, min(20, round(self.width/self.px(110)), int(self.span)))
        frames = tuple(min(self.count-1, int(self.start+(i+.5)*self.span/tiles)) for i in range(tiles))
        key = self.clip, frames
        if key == self.thumb_key:
            return
        self.thumb_key = key
        self.thumb_frames = frames
        self.thumb_images = {frame: self.thumb_images[frame] for frame in frames if frame in self.thumb_images}
        self.generation += 1
        self.thumb_waiting = None
        self.loader.supersede(self.generation)
        if self.thumb_timer:
            self.after_cancel(self.thumb_timer)
        self.thumb_timer = self.after(140, self.load_thumbnails)

    def load_thumbnails(self):
        self.thumb_timer = None
        frames = tuple(frame for frame in self.thumb_frames if frame not in self.thumb_images)
        if not frames:
            return
        self.thumb_waiting = self.generation
        self.loader.request(self.generation, self.clip, self.media, frames, self.px(140))
        if not self.thumb_poll:
            self.thumb_poll = self.after(45, self.receive_thumbnails)

    def receive_thumbnails(self):
        self.thumb_poll = None
        changed = done = False
        while True:
            try:
                generation, frame, image = self.loader.results.get_nowait()
            except Empty:
                break
            if generation != self.generation:
                continue
            if frame is None:
                done = True
            else:
                self.thumb_images[frame] = image
                changed = True
        if changed:
            self.paint_strip()
        if done:
            self.thumb_waiting = None
        if self.thumb_waiting is not None:
            self.thumb_poll = self.after(80, self.receive_thumbnails)

    def update_display(self, frame, masks, selected, editable, *, follow=False):
        changed = self.dirty or self.masks != masks or self.selected != selected or self.editable != editable
        advanced = self.frame != frame
        if selected != self.selected:
            self.edge_focus = None
        self.frame, self.selected, self.editable = frame, selected, editable
        if changed:
            self.masks = dict(masks)
        if follow and not self.drag and not self.start <= frame < self.start+self.span:
            start = min(max(0, frame-self.span*.15), self.count-self.span)
            changed = changed or start != self.start
            self.start = start
        if changed:
            self.draw()
        elif advanced and self.media:
            self.draw_playhead()

    def x_of(self, frame):
        return self.left + self.width*(frame-self.start)/self.span

    def at_x(self, x):
        return self.start+(x-self.left)*self.span/self.width

    def endpoints(self, key):
        mask = self.masks[key]
        first = min(self.count-1, edge_frame(mask.start, self.media.rate))
        end = min(self.count, max(first+1, edge_frame(mask.stop, self.media.rate)))
        return first, end

    def set_view(self, start, span):
        if self.drag:
            return
        self.span = min(self.count, max(min(12, self.count), span))
        self.start = min(max(0, start), self.count-self.span)
        self.draw()

    def zoom(self, factor, x=None):
        if not self.media:
            return
        if x is None:
            anchor = self.frame if self.start <= self.frame <= self.start+self.span else self.start+self.span/2
            x = self.x_of(anchor)
        x = min(self.right, max(self.left, x))
        anchor = self.at_x(x)
        span = min(self.count, max(min(12, self.count), self.span*factor))
        self.set_view(anchor-(x-self.left)*span/self.width, span)

    def fit(self):
        self.set_view(0, self.count)

    def focus_selection(self):
        if self.selected not in self.masks:
            return "break"
        first, end = self.endpoints(self.selected)
        span = min(self.count, max(12, round(float(self.media.rate)*2), (end-first)*3))
        self.set_view((first+end-span)/2, span)
        if not first <= self.frame < end:
            self.seek(first)
        self.canvas.focus_set()
        return "break"

    def wheel(self, event):
        if self.media and not self.drag and event.delta:
            steps = event.delta / 120
            if event.state & 1:
                self.set_view(self.start-steps*self.span*.16, self.span)
            else:
                self.zoom(2**(-steps/2), event.x)
        return "break"

    def scroll(self, action, value, amount=None):
        if not self.media or self.drag:
            return
        if action == "moveto":
            self.set_view(float(value)*self.count, self.span)
        else:
            step = .85 if amount == "pages" else .10
            self.set_view(self.start+int(value)*self.span*step, self.span)

    def start_pan(self, event):
        if self.media and not self.drag:
            self.pan_origin = (event.x, self.start)
            self.canvas.configure(cursor="fleur")

    def pan(self, event):
        if self.pan_origin:
            x, start = self.pan_origin
            self.set_view(start-(event.x-x)*self.span/self.width, self.span)

    def end_pan(self):
        self.pan_origin = None
        self.canvas.configure(cursor="")

    def _capsule(self, left, top, right, bottom, fill, tags=()):
        r = min((bottom-top)/2, (right-left)/2)
        if right <= left or bottom <= top:
            return
        self.canvas.create_oval(left, top, left+2*r, bottom, fill=fill, outline="", tags=tags)
        self.canvas.create_oval(right-2*r, top, right, bottom, fill=fill, outline="", tags=tags)
        self.canvas.create_rectangle(left+r, top, right-r, bottom, fill=fill, outline="", tags=tags)

    def _ticks(self):
        fps = float(self.media.rate)
        needed = self.span * self.px(100) / self.width
        if needed < fps:
            step = next((n for n in (1, 2, 5, 10, 15, 20, 25, 30, 45, 60, 90) if n >= needed),
                        math.ceil(needed))
        else:
            seconds = needed/fps
            unit = next((s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)
                         if s >= seconds), math.ceil(seconds/3600)*3600)
            step = unit*fps
        for i in range(math.ceil(self.start/step), math.floor((self.start+self.span)/step)+1):
            pos = step*i
            x = self.x_of(pos)
            self.canvas.create_line(x, self.px(17), x, self.px(22), fill=BORDER)
            label = timestamp(pos/fps)
            if step >= fps:
                label = label.split(".")[0]
            if x <= self.right-self.px(79):
                self.canvas.create_text(x+self.px(2), self.px(9), anchor="w", text=label, fill=self.muted,
                                        font=("Segoe UI", 8))

    def _visible_regions(self):
        lane_widths = [[] for _ in range(3)]
        for key in sorted(self.masks):
            first, end = self.endpoints(key)
            if first >= self.start+self.span or end <= self.start:
                continue
            x1, x2 = max(self.left, self.x_of(first)), min(self.right, self.x_of(end))
            center = (x1+x2)/2
            half = max((x2-x1)/2, self.px(10))
            if x2-x1 < 2*half:
                center = max(self.left+half, min(self.right-half, center))
            left, right = max(self.left, center-half), min(self.right, center+half)
            collisions = [sum(left < end+self.px(3) and right > start-self.px(3) for start, end in lane)
                          for lane in lane_widths]
            lane = min(range(len(lane_widths)), key=collisions.__getitem__)
            lane_widths[lane].append((left, right))
            yield key, first, end, left, right, self.px(82+lane*13)

    def paint_strip(self):
        w = self.width
        h = self.px(53)
        span = None
        if self.selected in self.masks:
            first, end = self.endpoints(self.selected)
            span = tuple(round(max(0, min(w, self.x_of(f)-self.left))) for f in (first, end))
        base_key = self.thumb_key, tuple(self.thumb_images), w
        if base_key != self.strip_base_key:
            strip = Image.new("RGB", (w, h), STAGE)
            pos = 0
            for i, frame in enumerate(self.thumb_frames, 1):
                edge = round(w*i/len(self.thumb_frames))
                if edge <= pos:
                    continue
                image = self.thumb_images.get(frame)
                if image:
                    strip.paste(ImageOps.fit(image, (edge-pos, h), Image.Resampling.LANCZOS), (pos, 0))
                else:
                    strip.paste(self.field, (pos, 0, edge, h))
                if pos:
                    strip.paste(STAGE, (pos, 0, pos+1, h))
                pos = edge
            self.strip_base = strip
            self.strip_dimmed = ImageEnhance.Brightness(strip).enhance(.46)
            self.strip_alpha = Image.new("L", (w, h))
            ImageDraw.Draw(self.strip_alpha).rounded_rectangle((0, 0, w-1, h-1), radius=self.px(7), fill=255)
            self.strip_base_key = base_key
        key = base_key, span
        if key != self.strip_cache_key:
            self.strip_cache_key = key
            if span is None:
                strip = self.strip_base.copy()
            else:
                strip = self.strip_dimmed.copy()
                a, b = span
                if b > a:
                    strip.paste(self.strip_base.crop((a, 0, b, h)), (a, 0))
            strip.putalpha(self.strip_alpha)
            self.strip_picture = ImageTk.PhotoImage(strip, master=self.canvas)
        self.canvas.itemconfigure(self.strip_item, image=self.strip_picture)

    def draw_selection(self):
        if self.selected not in self.masks:
            return
        px = self.px
        color = mask_color(self.selected)
        start, end = self.endpoints(self.selected)
        x1, x2 = self.x_of(start), self.x_of(end)
        if x2 <= self.left or x1 >= self.right:
            return
        if self.left <= x1 and x2 <= self.right:
            rounded(self.canvas, x1, px(23), max(x1+px(1), x2), px(77), px(5),
                    fill="", outline=color, width=px(2), tags="range")
        else:
            left, right = max(self.left, x1), min(self.right, x2)
            for y in (px(23), px(77)):
                self.canvas.create_line(left, y, right, y, fill=color, width=px(2), tags="range")
        if not self.editable:
            return
        grip = px(16)
        anchors = [(is_end, x) for is_end, x in ((False, x1), (True, x2)) if self.left <= x <= self.right]
        centers = [min(self.right-grip/2, max(self.left+grip/2, x + (grip/2 if end else -grip/2)))
                   for end, x in anchors]
        split = len(centers) == 2 and centers[1]-centers[0] < grip
        for (end, _), x in zip(anchors, centers):
            top, bottom = (px(24), px(76)) if not split else ((px(51), px(76)) if end else (px(24), px(49)))
            left, right = x-grip/2, x+grip/2
            self.handles[end] = left, top, right, bottom
            rounded(self.canvas, left, top, right, bottom, px(6), fill=color,
                    outline=self.fg if self.edge_focus == end else "", width=px(1), tags="handle")
            y = (top+bottom)/2
            d = px(3) * (1 if end else -1)
            self.canvas.create_line(x-d, y-px(5), x+d, y, x-d, y+px(5), fill=STAGE,
                                    width=px(2), capstyle="round", joinstyle="round", tags="handle")

    def draw(self):
        self.dirty = False
        self.canvas.delete("all")
        self.regions = []
        self.handles = {}
        can_out = self.media and self.span < self.count
        self.out_button.configure(state="normal" if can_out else "disabled")
        self.in_button.configure(state="normal" if self.media and self.span > min(12, self.count) else "disabled")
        self.fit_button.configure(state="normal" if can_out else "disabled")
        self.focus_button.configure(state="normal" if self.selected in self.masks else "disabled")
        if not self.media:
            self.readout.set("")
            self.scrollbar.set(0, 1)
            rounded(self.canvas, self.left, self.px(23), self.right, self.px(77), self.px(7),
                    fill=STAGE, outline=BORDER)
            self.canvas.create_text((self.left+self.right)/2, self.px(50), text="打开视频后显示画面缩略图",
                                    fill=self.muted, font=("Microsoft YaHei UI", 9))
            return
        self.scrollbar.set(self.start/self.count, min(1, (self.start+self.span)/self.count))
        if self.width < self.px(24):
            return
        self._ticks()
        self.request_thumbnails()
        self.strip_item = self.canvas.create_image(self.left, self.px(24), anchor="nw")
        self.paint_strip()
        rounded(self.canvas, self.left, self.px(80), self.right, self.px(121), self.px(6), fill=STAGE)
        self.regions = list(self._visible_regions())
        ordered = sorted(reversed(self.regions), key=lambda region: region[0] == self.selected)
        for key, first, end, left, right, top in ordered:
            bottom = top+self.px(11)
            color = mask_color(key)
            if key == self.selected:
                self._capsule(left-self.px(1), top-self.px(1), right+self.px(1), bottom+self.px(1), self.fg)
            self._capsule(left, top, right, bottom, color)
            if right-left >= self.px(48):
                self.canvas.create_text((left+right)/2, (top+bottom)/2, text=f"遮罩 {key}",
                                        fill=STAGE, font=("Microsoft YaHei UI", 7, "bold"))
        self.draw_selection()
        for pose in self.visible_keyframes():
            x, y, r = self.x_of(pose.frame), self.px(70), self.px(5)
            color = mask_color(self.selected)
            self.canvas.create_polygon(x-r, y, x, y-r, x+r, y, x, y+r,
                                       fill=color,
                                       outline=color, width=self.px(1))
        self.draw_playhead()

    def visible_keyframes(self):
        if self.selected not in self.masks:
            return ()
        first, end = self.endpoints(self.selected)
        return tuple(pose for pose in self.masks[self.selected].keyframes
                     if first <= pose.frame < end and self.start <= pose.frame <= self.start+self.span)

    def keyframe_at(self, event):
        if abs(event.y-self.px(70)) <= self.px(7):
            nearby = [p for p in self.visible_keyframes() if abs(self.x_of(p.frame)-event.x) <= self.px(8)]
            return min(nearby, key=lambda p: abs(self.x_of(p.frame)-event.x), default=None)
        return None

    def show_keyframe_menu(self, event):
        pose = self.keyframe_at(event)
        if not self.editable or pose is None:
            return
        key = self.selected
        menu = self.keyframe_menu
        menu.configure(activebackground=mask_color(key))
        menu.entryconfigure(0, command=lambda: self.remove_keyframe(key, pose.frame),
                            state="normal" if len(self.masks[key].keyframes) > 1 else "disabled")
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def draw_playhead(self):
        self.readout.set(f"第 {self.frame+1:,} / {self.count:,} 帧  ·  {self.span/float(self.media.rate):.2f} 秒视野")
        self.canvas.delete("playhead")
        if self.start <= self.frame <= self.start+self.span:
            x = self.x_of(self.frame)
            self.canvas.create_line(x, self.px(20), x, self.px(121), fill=self.fg,
                                    width=self.px(1), tags="playhead")
            self._capsule(x-self.px(5), self.px(17), x+self.px(5), self.px(25), self.fg, tags="playhead")
            self.canvas.tag_raise("handle")

    def handle_at(self, event):
        return next((end for end, (left, top, right, bottom) in self.handles.items()
                     if left <= event.x <= right and top <= event.y <= bottom), None)

    def region_at(self, event, cycle=False):
        candidates = [key for key, _, _, left, right, top in self.regions
                      if left <= event.x <= right and top <= event.y <= top+self.px(11)]
        if not candidates:
            self.last_hit = None
            return None
        signature = (tuple(sorted(candidates)), event.x//self.px(4), event.y//self.px(4))
        if cycle and signature == self.last_hit and self.selected in candidates:
            return candidates[(candidates.index(self.selected)+1) % len(candidates)]
        self.last_hit = signature
        return min(candidates, key=lambda key: abs(self.at_x(event.x)-sum(self.endpoints(key))/2))

    def press(self, event):
        if not self.media:
            return
        self.canvas.focus_set()
        pose = self.keyframe_at(event)
        if pose is not None:
            self.seek(pose.frame)
            return
        end = self.handle_at(event)
        if end is not None:
            key = self.selected
            frame = self.endpoints(key)[int(end)]
            self.edge_focus = end
            self.drag = (key, end, frame, event.x, self.span/self.width)
            self.draw()
            self.seek(frame-int(end))
            return
        if self.edge_focus is not None:
            self.edge_focus = None
            self.draw()
        key = self.region_at(event, cycle=True)
        if key is not None:
            self.select(key)
            first, end = self.endpoints(key)
            self.seek(max(first, min(end-1, round(self.at_x(event.x)))))
        else:
            self.drag = ("seek",)
            self.seek(round(self.at_x(event.x)))

    def double_click(self, event):
        if self.media and self.handle_at(event) is None:
            key = self.region_at(event)
            if key is not None:
                self.drag = None
                self.select(key)
                self.seek(self.endpoints(key)[0])
                self.focus_selection()

    def motion(self, event):
        if not self.drag:
            return
        if self.drag == ("seek",):
            self.seek(round(self.at_x(event.x)))
        else:
            key, end, frame, x, frames_per_pixel = self.drag
            delta = round((event.x-x)*frames_per_pixel)
            self.move_edge(key, end, frame+delta)

    def release(self, event):
        self.motion(event)
        self.drag = None

    def hover(self, event):
        if not self.drag and not self.pan_origin:
            cursor = "sb_h_double_arrow" if self.handle_at(event) is not None else ""
            if not cursor and self.keyframe_at(event) is not None:
                cursor = "hand2"
            self.canvas.configure(cursor=cursor)

    def jog(self, amount):
        if self.media:
            self.step(amount)
        return "break"

    def nudge(self, amount):
        if self.editable and self.selected in self.masks and self.edge_focus is not None:
            at = self.endpoints(self.selected)[int(self.edge_focus)]
            self.move_edge(self.selected, self.edge_focus, at+amount)
        return "break"
