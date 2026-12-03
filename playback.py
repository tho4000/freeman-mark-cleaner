from collections import deque
import ctypes as ct
from ctypes import wintypes as w
from fractions import Fraction
from queue import Empty, Full, Queue
import subprocess
from threading import Event, Lock, Thread
import time

from video import FF, FLAGS

AUDIO_RATE = 48000
AUDIO_BYTES = 4
BLOCK_BYTES = AUDIO_RATE * AUDIO_BYTES // 25
BUFFER_COUNT = 5


class WaveFormat(ct.Structure):
    _pack_ = 1
    _fields_ = [("format", w.WORD), ("channels", w.WORD), ("rate", w.DWORD),
                ("bytes_per_second", w.DWORD), ("block_align", w.WORD),
                ("bits", w.WORD), ("extra", w.WORD)]


class WaveHeader(ct.Structure):
    _fields_ = [("data", ct.c_void_p), ("length", w.DWORD), ("recorded", w.DWORD),
                ("user", ct.c_size_t), ("flags", w.DWORD), ("loops", w.DWORD),
                ("next", ct.c_void_p), ("reserved", ct.c_size_t)]


class MediaTime(ct.Structure):
    _fields_ = [("kind", w.UINT), ("value", w.DWORD), ("reserved", w.DWORD)]


class AudioOutput:
    def __init__(self):
        self.winmm = ct.windll.winmm
        self.handle = ct.c_void_p()
        self.buffers = deque()
        fmt = WaveFormat(1, 2, AUDIO_RATE, AUDIO_RATE * AUDIO_BYTES, AUDIO_BYTES, 16, 0)
        result = self.winmm.waveOutOpen(ct.byref(self.handle), w.UINT(-1), ct.byref(fmt), 0, 0, 0)
        if result:
            raise RuntimeError(f"Windows 音频设备不可用（{result}）。")

    def call(self, name, *args):
        result = getattr(self.winmm, name)(self.handle, *args)
        if result:
            raise RuntimeError(f"Windows 音频播放错误（{result}）。")

    def submit(self, pcm):
        data = ct.create_string_buffer(pcm)
        header = WaveHeader(ct.addressof(data), len(pcm))
        self.call("waveOutPrepareHeader", ct.byref(header), ct.sizeof(header))
        self.buffers.append((header, data))
        self.call("waveOutWrite", ct.byref(header), ct.sizeof(header))

    def collect(self):
        while self.buffers and self.buffers[0][0].flags & 1:  # WHDR_DONE
            header, _ = self.buffers.popleft()
            self.call("waveOutUnprepareHeader", ct.byref(header), ct.sizeof(header))

    def seconds(self):
        position = MediaTime(2)  # TIME_SAMPLES
        self.call("waveOutGetPosition", ct.byref(position), ct.sizeof(position))
        divisor = {1: 1000, 2: AUDIO_RATE, 4: AUDIO_RATE * AUDIO_BYTES}.get(position.kind)
        return position.value / divisor if divisor else 0

    def close(self):
        self.winmm.waveOutReset(self.handle)
        for header, _ in self.buffers:
            self.winmm.waveOutUnprepareHeader(self.handle, ct.byref(header), ct.sizeof(header))
        self.winmm.waveOutClose(self.handle)
        self.buffers.clear()


class Playback:
    """Continuous FFmpeg playback with a bounded RGB queue and a device-based audio clock."""

    def __init__(self, media, start_frame):
        self.media = media
        self.start = float(start_frame / media.rate)
        self.rate = min(media.rate, Fraction(30))
        width = min(960, media.width) // 2 * 2
        height = max(2, round(width * media.height / media.width / 2) * 2)
        self.size = (width, height)
        seek = max(0, self.start + float(media.start - media.origin) - 0.00006)
        self.command = FF + ["-ss", f"{seek:.8f}", "-threads", "2", "-i", str(media.path)]
        self.stop = Event()
        self.ready = Event()
        self.video_done = Event()
        self.frames = Queue(maxsize=6)
        self.pending = None
        self.initial_clock = None
        self.video_ready_at = None
        self.audio_clock = None
        self.audio_finished = None
        self.warnings = Queue()
        self.processes = []
        self.lock = Lock()
        self.workers = [Thread(target=self.decode_video, daemon=True)]
        if media.audio:
            self.workers.append(Thread(target=self.play_audio, daemon=True))
        for worker in self.workers:
            worker.start()

    def spawn(self, args):
        with self.lock:
            if self.stop.is_set():
                return None
            process = subprocess.Popen(self.command + args, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, creationflags=FLAGS)
            self.processes.append(process)
            return process

    def close(self):
        self.stop.set()
        with self.lock:
            for process in self.processes:
                if process.poll() is None:
                    process.kill()

    def finish(self, process):
        if process is not None:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()

    def decode_video(self):
        process = None
        try:
            width, height = self.size
            filters = f"fps={self.rate}:start_time=0,scale={width}:{height}:flags=fast_bilinear"
            process = self.spawn(["-map", f"0:{self.media.stream}", "-an", "-filter_threads", "2",
                                  "-vf", filters, "-fps_mode", "passthrough",
                                  "-pix_fmt", "rgb24", "-c:v", "rawvideo", "-threads", "1",
                                  "-f", "rawvideo", "pipe:1"])
            if process is None:
                return
            size = width * height * 3
            index = 0
            while not self.stop.is_set():
                data = process.stdout.read(size)
                if len(data) != size:
                    break
                while not self.stop.is_set():
                    try:
                        self.frames.put((float(index / self.rate), data), timeout=0.05)
                        break
                    except Full:
                        continue
                index += 1
                if not self.ready.is_set():
                    self.video_ready_at = time.monotonic()
                    if not self.media.audio:
                        self.initial_clock = self.video_ready_at
                    self.ready.set()
            if process.wait() and not self.stop.is_set():
                self.warnings.put("视频预览中断。")
        except (OSError, RuntimeError) as error:
            if not self.stop.is_set():
                self.warnings.put(str(error))
        finally:
            self.finish(process)
            self.ready.set()
            self.video_done.set()

    def play_audio(self):
        output = process = None
        try:
            output = AudioOutput()
            output.call("waveOutPause")
            process = self.spawn(["-map", "0:a:0", "-vn", "-af", "aresample=async=1:first_pts=0",
                                  "-ac", "2", "-ar", str(AUDIO_RATE), "-f", "s16le", "pipe:1"])
            if process is None:
                return
            eof = False
            playing = False
            while not self.stop.is_set():
                output.collect()
                while not eof and not self.stop.is_set() and len(output.buffers) < BUFFER_COUNT:
                    pcm = process.stdout.read(BLOCK_BYTES)
                    if pcm:
                        output.submit(pcm)
                    eof = len(pcm) < BLOCK_BYTES
                if not playing:
                    if not self.ready.wait(0.02):
                        continue
                    output.call("waveOutRestart")
                    playing = True
                self.audio_clock = output.seconds()
                if eof and not output.buffers:
                    break
                self.stop.wait(0.008)
        except (OSError, RuntimeError) as error:
            if not self.stop.is_set():
                self.warnings.put(f"{error} 正在静音预览。")
        finally:
            self.audio_finished = (self.audio_clock or 0, time.monotonic())
            if output is not None:
                output.close()
            self.finish(process)

    def clock(self):
        if self.audio_finished and self.ready.is_set():
            position, stamp = self.audio_finished
            return position + time.monotonic() - max(stamp, self.video_ready_at or stamp)
        if self.audio_clock is not None:
            return self.audio_clock
        if self.initial_clock is not None:
            return time.monotonic() - self.initial_clock
        return None

    def display_frame(self, clock):
        latest = None
        while True:
            if self.pending is None:
                try:
                    self.pending = self.frames.get_nowait()
                except Empty:
                    break
            if self.pending[0] > clock:
                break
            latest, self.pending = self.pending, None
        return latest

    @property
    def finished(self):
        return self.video_done.is_set() and self.pending is None and self.frames.empty()
