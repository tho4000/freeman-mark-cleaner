from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Lock
from typing import Protocol, TYPE_CHECKING

from release_paths import RUNTIME

if TYPE_CHECKING:
    import numpy as np
FFMPEG = next((RUNTIME / "ffmpeg").glob("*/bin/ffmpeg.exe"), RUNTIME / "ffmpeg/bin/ffmpeg.exe")
FFPROBE = FFMPEG.with_name("ffprobe.exe")
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FF = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-nostdin"]


class ExportCancelled(Exception):
    pass


class MissingRuntime(RuntimeError):
    pass


def require_video_tools():
    if not (FFMPEG.is_file() and FFPROBE.is_file()):
        raise MissingRuntime()


@dataclass(frozen=True)
class Media:
    path: Path
    width: int
    height: int
    rate: Fraction
    duration: float
    origin: Fraction
    start: Fraction
    stream: int
    audio: tuple[str, ...]
    timebase: Fraction
    sar: Fraction

    @property
    def seek_max(self):
        return max(0.0, self.duration - float(1 / self.rate))

    @property
    def track_timescale(self):
        base = self.rate.numerator
        return base * min(1000, (2**31 - 1) // base)


@dataclass(frozen=True)
class Keyframe:
    frame: int
    box: tuple[int, int, int, int]


@dataclass(frozen=True)
class Mask:
    x: int
    y: int
    width: int
    height: int
    start: float
    stop: float
    keyframes: tuple[Keyframe, ...] = ()

    def rectangle(self, frame):
        if not self.keyframes:
            return self.x, self.y, self.width, self.height
        index = bisect_right(self.keyframes, frame, key=lambda point: point.frame)
        if index == 0:
            return self.keyframes[0].box
        left = self.keyframes[index - 1]
        if index == len(self.keyframes):
            return left.box
        right = self.keyframes[index]
        weight = (frame - left.frame) / (right.frame - left.frame)
        x, y, w, h = left.box
        x2, y2, w2, h2 = right.box
        bx, by, br, bb = (round(a + (b - a) * weight) for a, b in zip(
            (x, y, x+w, y+h), (x2, y2, x2+w2, y2+h2)
        ))
        return bx, by, br-bx, bb-by

    def validate(self, media):
        for x, y, width, height in ((self.x, self.y, self.width, self.height),
                                   *(point.box for point in self.keyframes)):
            if x < 0 or y < 0 or width < 2 or height < 2 or x+width > media.width or y+height > media.height:
                raise ValueError("遮罩必须位于画面内，宽和高至少为 2 像素。")
        if not 0 <= self.start < self.stop <= media.duration + 0.00001:
            raise ValueError("起止时间必须位于视频内，且结束晚于开始。")


def timestamp(seconds):
    whole, milli = divmod(round(seconds * 1000), 1000)
    minute, second = divmod(whole, 60)
    hour, minute = divmod(minute, 60)
    return f"{hour:02d}:{minute:02d}:{second:02d}.{milli:03d}"


def parse_time(value):
    parts = value.strip().split(":")
    try:
        if len(parts) > 3 or any(not p.isdecimal() for p in parts[:-1]):
            raise ValueError
        last = float(parts[-1])
        if not math.isfinite(last) or last < 0 or (len(parts) > 1 and last >= 60):
            raise ValueError
        if len(parts) == 3 and int(parts[1]) >= 60:
            raise ValueError
        return sum(int(p) * 60**(len(parts) - i - 1) for i, p in enumerate(parts[:-1])) + last
    except (ValueError, OverflowError) as error:
        raise ValueError("时间请输入秒数或 时:分:秒.毫秒。") from error


def edge_frame(seconds, rate):
    # A frame position shown to 1 ms should still select that same frame.
    exact = seconds * float(rate)
    nearest = round(exact)
    return nearest if abs(nearest - exact) <= float(rate)*0.000501 else math.ceil(exact)


def checked(cmd, timeout=20):
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=FLAGS)
    except FileNotFoundError as error:
        raise RuntimeError("找不到项目内的 FFmpeg 或 ffprobe。") from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("读取视频超时。") from error
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace").strip()[-1200:] or "FFmpeg 操作失败。")
    return result.stdout


def open_media(path):
    data = json.loads(checked([str(FFPROBE), "-v", "error", "-show_streams", "-show_format",
                               "-of", "json", str(path)]))
    stream = next((s for s in data["streams"] if s["codec_type"] == "video"
                   and not s.get("disposition", {}).get("attached_pic")), None)
    if not stream:
        raise ValueError("这个文件没有视频轨道。")
    if any(int(s.get("rotation", 0)) % 360 for s in stream.get("side_data_list", [])):
        raise ValueError("请使用已旋正画面的素材。首版支持无旋转元数据的视频。")
    if stream.get("color_transfer") in {"smpte2084", "arib-std-b67"}:
        raise ValueError("首版支持 SDR 视频。")
    if stream.get("field_order") in {"tt", "bb", "tb", "bt"}:
        raise ValueError("首版支持逐行扫描视频。")
    w, h = stream["width"], stream["height"]
    if not w or not h or w % 2 or h % 2:
        raise ValueError("视频宽度和高度必须为偶数。")
    fmt = data["format"]
    try:
        origin = Fraction(fmt.get("start_time", "0"))
        timebase = Fraction(stream["time_base"])
        start = (int(stream["start_pts"]) * timebase if "start_pts" in stream
                 else Fraction(stream.get("start_time", str(origin))))
        duration = float(stream.get("duration", fmt.get("duration", 0)))
        rate = Fraction(stream["avg_frame_rate"]) or Fraction(stream["r_frame_rate"])
        aspect = stream.get("sample_aspect_ratio", "1:1")
        sar = Fraction(aspect.replace(":", "/")) if aspect not in {"N/A", "0:1", "0:0"} else Fraction(1)
    except (KeyError, ValueError, ZeroDivisionError) as error:
        raise ValueError("无法读取视频的时长、帧率或时间基准。") from error
    if (duration <= 0 or not math.isfinite(duration) or not 0 < rate <= 120
            or rate.numerator > 2**31 - 1):
        raise ValueError("无法读取有效时长，或帧率超过首版支持的 120 fps。")
    audio = tuple(s["codec_name"] for s in data["streams"] if s["codec_type"] == "audio")
    return Media(path, w, h, rate, duration, origin, start, stream["index"], audio, timebase, sar)


def preview(media, seconds, max_width=1920):
    at = max(0.0, seconds + float(media.start - media.origin) - 0.00006)
    image = checked(FF + ["-ss", f"{at:.8f}", "-threads", "2", "-i", str(media.path),
                          "-map", f"0:{media.stream}", "-an", "-frames:v", "1",
                          "-vf", f"scale='min({max_width},iw)':-2:flags=lanczos", "-c:v", "png",
                          "-threads", "1", "-compression_level", "2", "-f", "image2pipe", "pipe:1"], timeout=10)
    if not image:
        raise RuntimeError("该位置没有可预览的画面。")
    return image


class InpaintBackend(Protocol):
    context_frames: int

    def repair(self, rgb: "np.ndarray", mask: "np.ndarray") -> "np.ndarray":
        """Repair uint8 RGB frames (T,H,W,3) using binary masks (T,H,W).

        The exporter provides up to context_frames neighbors on either side
        and composites only the requested frame from this matching result.
        """


@dataclass(frozen=True)
class Processor:
    device: str
    name: str


_processor_detection = Lock()


def available_processors():
    with _processor_detection:
        return _detect_processors()


@lru_cache(maxsize=1)
def _detect_processors():
    try:
        import torch
    except (ImportError, OSError) as error:
        raise MissingRuntime() from error

    processors = []
    for kind in ("cuda", "xpu"):
        api = getattr(torch, kind, None)
        if api and api.is_available():
            processors.extend(Processor(f"{kind}:{index}", api.get_device_name(index))
                              for index in range(api.device_count()))
    return (*processors, Processor("cpu", "CPU"))


def _nvenc_encoder(bitrate):
    return ["-c:v", "h264_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr",
            "-multipass", "fullres", "-b:v", str(bitrate), "-maxrate", str(bitrate * 3),
            "-bufsize", str(bitrate * 4), "-rc-lookahead", "24", "-bf", "3", "-b_ref_mode", "middle"]


@lru_cache(maxsize=1)
def nvenc_available():
    try:
        checked(FF + ["-f", "lavfi", "-i", "color=s=256x144", "-frames:v", "1",
                      *_nvenc_encoder(500_000), "-f", "null", "-"], timeout=8)
        return True
    except RuntimeError:
        return False


class Lama:
    context_frames = 0

    def __init__(self, device):
        try:
            from lama_runtime import CHECKPOINT, UPSTREAM, configure_torch_runtime, load_model, predict_crop
        except (ImportError, OSError) as error:
            raise MissingRuntime() from error
        if not CHECKPOINT.is_file() or not (UPSTREAM / "saicinpainting/training/modules/ffc.py").is_file():
            raise MissingRuntime()

        self.device = device
        configure_torch_runtime(device)
        self.predict_crop = predict_crop
        try:
            self.model = load_model(device)
        except ImportError as error:
            raise MissingRuntime() from error

    def repair(self, rgb, mask):
        import numpy as np

        return np.stack([self.predict_crop(self.model, frame, hole, self.device)
                         for frame, hole in zip(rgb, mask)])


BACKENDS = {"lama": Lama, "lama-xpu": lambda: Lama("xpu:0")}


@lru_cache(maxsize=2)
def backend(name, device=None) -> InpaintBackend:
    factory = BACKENDS[name]
    return factory(device) if device is not None else factory()


def _planes(raw, media):
    import numpy as np

    n = media.width * media.height
    pixels = np.frombuffer(raw, dtype=np.uint8)
    return (pixels[:n].reshape(media.height, media.width),
            *(p.reshape(media.height//2, media.width//2) for p in np.split(pixels[n:], 2)))


def _repair_frame(window, center, media, masks, model):
    import cv2
    import numpy as np

    sources = [_planes(raw, media) for raw in window]
    repaired = bytearray(window[center])
    target = _planes(repaired, media)
    for mask in masks[center]:
        w = min(media.width, max(256, mask.width + 48))
        h = min(media.height, max(192, mask.height + 48))
        w, h = w + w % 2, h + h % 2
        left = min(max(0, mask.x + mask.width//2 - w//2), media.width - w)//2*2
        top = min(max(0, mask.y + mask.height//2 - h//2), media.height - h)//2*2
        chroma = np.s_[top//2:(top+h)//2, left//2:(left+w)//2]
        x1, y1 = mask.x - left, mask.y - top
        x2, y2 = x1 + mask.width, y1 + mask.height
        images, holes = [], []
        for source, active in zip(sources, masks):
            planar = np.concatenate([source[0][top:top+h, left:left+w].ravel(),
                                     source[1][chroma].ravel(), source[2][chroma].ravel()])
            images.append(cv2.cvtColor(planar.reshape(h*3//2, w), cv2.COLOR_YUV2RGB_I420))
            hole = np.zeros((h, w), dtype=np.uint8)
            for region in active:
                ax, ay = max(0, region.x-left), max(0, region.y-top)
                bx, by = min(w, region.x+region.width-left), min(h, region.y+region.height-top)
                if ax < bx and ay < by:
                    hole[ay:by, ax:bx] = 1
            holes.append(hole)
        scale = min(1.0, 512 / max(w, h))
        size = (max(8, math.ceil(w*scale/8)*8), max(8, math.ceil(h*scale/8)*8))
        if size != (w, h):
            images = [cv2.resize(rgb, size, interpolation=cv2.INTER_AREA) for rgb in images]
            holes = [(cv2.resize(hole*255, size, interpolation=cv2.INTER_AREA) > 0).astype(np.uint8)
                     for hole in holes]
        batch = np.stack(images)
        output = model.repair(batch, np.stack(holes))
        if output.shape != batch.shape or output.dtype != np.uint8:
            raise RuntimeError("模型返回的画面格式不正确。")
        patch = output[center]
        if size != (w, h):
            patch = cv2.resize(patch, (w, h), interpolation=cv2.INTER_LINEAR)
        patched = cv2.cvtColor(patch, cv2.COLOR_RGB2YUV_I420).ravel()
        target[0][top+y1:top+y2, left+x1:left+x2] = patched[:w*h].reshape(h, w)[y1:y2, x1:x2]
        for plane, values in zip(target[1:], np.split(patched[w*h:], 2)):
            plane[top//2+y1//2:top//2+(y2+1)//2, left//2+x1//2:left//2+(x2+1)//2] = (
                values.reshape(h//2, w//2)[y1//2:(y2+1)//2, x1//2:(x2+1)//2])
    return repaired


def _frame_windows(stream, count, size, context, cancel):
    frames = deque()
    read = 0
    for frame in range(count):
        _check_cancel(cancel)
        while read < min(count, frame+context+1):
            raw = stream.read(size)
            if len(raw) != size:
                raise RuntimeError(f"视频在第 {read + 1} 帧前结束。")
            frames.append(raw)
            read += 1
        yield frame, max(0, frame-context), tuple(frames)
        if frame >= context:
            frames.popleft()


def _check_cancel(cancel):
    if cancel.is_set():
        raise ExportCancelled


def _wait(process, cancel):
    while True:
        _check_cancel(cancel)
        try:
            return process.wait(timeout=0.15)
        except subprocess.TimeoutExpired:
            continue


def _stop(process):
    if process.poll() is None:
        process.kill()
        process.wait()


def _run_to_file(command, file, cancel, error_file=None):
    with subprocess.Popen(command, stdout=file, stderr=error_file, creationflags=FLAGS) as process:
        try:
            return _wait(process, cancel)
        finally:
            _stop(process)


def _source_video_stats(media, temporary, cancel):
    command = [str(FFPROBE), "-v", "error", "-select_streams", str(media.stream),
               "-show_packets", "-show_entries", "packet=pts,size,duration", "-of", "json", str(media.path)]
    packet_file = temporary / "pts.txt"
    with packet_file.open("wb") as out:
        if _run_to_file(command, out, cancel):
            raise RuntimeError("无法检查源视频的帧时间戳。")
    try:
        packets = sorted(json.loads(packet_file.read_text())["packets"], key=lambda packet: int(packet["pts"]))
        pts = [int(packet["pts"]) for packet in packets]
        payload = sum(int(packet["size"]) for packet in packets)
    except (ValueError, KeyError) as error:
        raise ValueError("视频含缺失的帧时间戳。") from error
    if not pts:
        raise ValueError("视频没有可导出的画面。")
    step = 1 / media.rate / media.timebase
    num, den = step.numerator, step.denominator
    normalized = any(abs((value - pts[0]) * den - n * num) > den for n, value in enumerate(pts))
    tail = int(packets[-1].get("duration") or 0) or step
    duration = (pts[-1] - pts[0] + tail) * media.timebase
    count = max(1, round(duration * media.rate)) if normalized else len(pts)
    return count, round(8 * payload * media.rate / count), normalized


def _prepare_frames(media, spans, model, count, normalized, temporary, progress, cancel, processor,
                    *, nvenc_bitrate=None):
    _check_cancel(cancel)
    if model is not None:
        import cv2

        cv2.setNumThreads(2)
    cadence = (f"setpts=PTS-STARTPTS,fps={media.rate}:start_time=0,tpad=stop_mode=clone:stop_duration=1,"
               if normalized else "")
    cap = ["-frames:v", str(count)] if normalized else []
    decode = FF + ["-copyts", "-threads", "2", "-i", str(media.path), "-map", f"0:{media.stream}", "-an",
                   "-filter_threads", "2", "-vf", cadence +
                   "scale=in_color_matrix=auto:out_color_matrix=bt601:out_range=tv,format=yuv420p",
                   "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads", "1",
                   *cap, "-f", "rawvideo", "pipe:1"]
    writer_cmd = FF + ["-y", "-f", "rawvideo", "-pix_fmt", "yuv420p",
                       "-s", f"{media.width}x{media.height}", "-framerate", str(media.rate),
                       "-i", "pipe:0", "-an"]
    size = media.width*media.height*3//2
    repaired = 0
    phase = f"正在修复 · {processor.name}" if processor else "正在准备画面"
    total = count*3
    if nvenc_bitrate is None:
        output = temporary / "repaired.nut"
        writer_cmd += ["-c:v", "ffv1", "-threads", "4"]
    else:
        output = temporary / "video.mp4"
        total = count + 1
        phase += " · NVENC 编码"
        writer_cmd += ["-vf", f"setsar={media.sar.numerator}/{media.sar.denominator}",
                       "-filter_threads", "2", *_nvenc_encoder(nvenc_bitrate),
                       "-color_range", "tv", "-colorspace", "smpte170m",
                       "-video_track_timescale", str(media.track_timescale)]
    context = model.context_frames if model is not None else 0
    with (temporary / "decode.log").open("w+b") as read_log, (temporary / "encode.log").open("w+b") as write_log:
        with subprocess.Popen(decode, stdout=subprocess.PIPE, stderr=read_log, creationflags=FLAGS) as reader:
            try:
                writer = subprocess.Popen(writer_cmd + [str(output)], stdin=subprocess.PIPE, stderr=write_log,
                                          creationflags=FLAGS)
                try:
                    for frame, first_frame, window in _frame_windows(reader.stdout, count, size, context, cancel):
                        center = frame-first_frame
                        raw = window[center]
                        masks = [
                            [Mask(*mask.rectangle(i), mask.start, mask.stop)
                             for first, end, mask in spans if first <= i < end]
                            for i in range(first_frame, first_frame+len(window))
                        ]
                        if masks[center]:
                            raw = _repair_frame(window, center, media, masks, model)
                            repaired += 1
                        writer.stdin.write(raw)
                        if frame % 12 == 0 or frame + 1 == count:
                            progress(f"{phase} · 已修复 {repaired} 帧", frame + 1, total)
                    if reader.stdout.read(1) or _wait(reader, cancel):
                        raise RuntimeError("实际解码的帧数与时间轴不一致。")
                    writer.stdin.close()
                    if _wait(writer, cancel):
                        raise RuntimeError("视频编码失败。")
                finally:
                    _stop(writer)
                    if not writer.stdin.closed:
                        try:
                            writer.stdin.close()
                        except OSError:
                            # After terminating FFmpeg, flushing the Windows pipe can fail.
                            pass
            except (OSError, RuntimeError) as error:
                _check_cancel(cancel)
                for log in (read_log, write_log):
                    log.seek(0)
                write_detail = write_log.read().decode(errors="replace").strip()
                if nvenc_bitrate is not None and "InitializeEncoder failed" in write_detail:
                    raise RuntimeError("NVENC 无法编码此视频。请在设置中选择「原码率 · 两遍编码」。"
                                       f"\n{write_detail.splitlines()[0]}") from error
                detail = (read_log.read().decode(errors="replace") + "\n" + write_detail).strip()
                if detail:
                    raise RuntimeError(f"{error}\n{detail[-800:]}") from error
                raise
            finally:
                _stop(reader)
    return output, repaired


def _match_bitrate(media, frames, bitrate, count, temporary, progress, cancel):
    output = temporary / "video.mp4"
    common = FF + ["-y", "-progress", "pipe:1", "-stats_period", "0.25", "-filter_threads", "2",
                   "-threads", "4", "-i", str(frames), "-an", "-fps_mode", "passthrough",
                   "-vf", f"setsar={media.sar.numerator}/{media.sar.denominator}",
                   "-c:v", "libx264", "-threads", "4", "-preset", "medium",
                   "-b:v", str(bitrate), "-color_range", "tv", "-colorspace", "smpte170m",
                   "-passlogfile", "bitrate"]
    for pass_number, tail, label in (
        (1, ["-f", "null", "-"], "正在分析原码率导出"),
        (2, ["-video_track_timescale", str(media.track_timescale), str(output)], "正在按原码率编码"),
    ):
        start = count * pass_number
        progress(label, start, count*3)
        _check_cancel(cancel)
        log = temporary / f"pass-{pass_number}.log"
        status_file = temporary / f"pass-{pass_number}.progress"
        with log.open("w+b") as errors, status_file.open("wb") as signals, status_file.open("rb") as updates:
            with subprocess.Popen(common + ["-pass", str(pass_number)] + tail, cwd=temporary,
                                  stdout=signals, stderr=errors, creationflags=FLAGS) as child:
                try:
                    while child.poll() is None:
                        _check_cancel(cancel)
                        positions = [int(line.split(b"=", 1)[1]) for line in updates.read().splitlines()
                                     if line.startswith(b"frame=") and line[6:].strip().isdigit()]
                        if positions:
                            progress(label, start + min(count, positions[-1]), count*3)
                        cancel.wait(0.15)
                    if child.returncode:
                        errors.seek(0)
                        raise RuntimeError(errors.read().decode(errors="replace")[-1000:] or "原码率编码失败。")
                finally:
                    _stop(child)
        progress(label, start+count, count*3)
    return output


def export(media, masks, destination, progress, cancel, backend_name="lama", processor_id=None, *, encoding="x264"):
    require_video_tools()
    if masks:
        try:
            import cv2
        except (ImportError, OSError) as error:
            raise MissingRuntime() from error
    if media.path.resolve() == destination.resolve():
        raise ValueError("请选择不同的输出文件，以保留源视频。")
    suffix = destination.suffix.lower()
    if suffix not in {".mp4", ".mkv"}:
        raise ValueError("请选择 MP4 或 MKV 输出。")
    if suffix == ".mp4" and any(codec not in {"aac", "mp3", "alac", "ac3", "eac3"}
                                for codec in media.audio):
        raise ValueError("该音轨请用 MKV 导出，以保留源音频编码。")
    for mask in masks:
        mask.validate(media)
    if encoding not in {"x264", "nvenc"}:
        raise ValueError("未知的视频编码模式。")
    fast = encoding == "nvenc"
    if fast:
        progress("正在检测 NVIDIA NVENC", 0, 0)
        if not nvenc_available():
            raise RuntimeError("NVIDIA NVENC 当前不可用。请在设置中选择「原码率 · 两遍编码」。")
    with tempfile.TemporaryDirectory(prefix=".video-export-", dir=destination.parent) as temp:
        temporary = Path(temp)
        progress("正在检查视频时间轴", 0, 0)
        count, bitrate, normalized = _source_video_stats(media, temporary, cancel)
        spans = []
        for mask in masks:
            first = max(0, edge_frame(mask.start, media.rate))
            end = min(count, edge_frame(mask.stop, media.rate))
            if first >= end:
                raise ValueError("有遮罩区间未覆盖任何视频帧。请调整起止时间。")
            spans.append((first, end, mask))
        _check_cancel(cancel)
        processor = None
        model = None
        if spans and backend_name == "lama":
            progress("正在检测视频处理器", 0, 0)
            choices = available_processors()
            processor = next((p for p in choices if p.device == processor_id), None) if processor_id else choices[0]
            if processor is None:
                raise RuntimeError("上次选定的显卡当前不可用。请到「设置」重新选择处理器。")
            _check_cancel(cancel)
            progress(f"正在加载 Big LaMa · {processor.name}", 0, 0)
            model = backend(backend_name, processor.device)
        elif spans:
            progress("正在加载修复模型", 0, 0)
            model = backend(backend_name)
        if normalized:
            progress("正在对齐视频时间戳", 0, 0)
        frames, repaired = _prepare_frames(
            media, spans, model, count, normalized, temporary, progress, cancel, processor,
            nvenc_bitrate=bitrate if fast else None,
        )
        video = frames if fast else _match_bitrate(media, frames, bitrate, count, temporary, progress, cancel)
        progress("正在合并原音轨", count if fast else count*3, count + 1 if fast else count*3)
        origin = min(media.origin, media.start)
        result = temporary / ("completed" + suffix)
        mux = FF + ["-y", "-copyts", "-itsoffset", f"{float(media.start-origin):.9f}", "-i",
                    str(video), "-itsoffset", f"{-float(origin):.9f}", "-i", str(media.path),
                    "-map", "0:v:0", "-map", "1:a?", "-map_metadata", "1", "-map_chapters", "-1",
                    "-c", "copy", "-avoid_negative_ts", "disabled"]
        if suffix == ".mp4":
            # NVENC can produce a deeper reorder queue. Signed composition offsets
            # preserve a positive video start when remuxing those B-frames.
            movflags = "+faststart+negative_cts_offsets" if fast else "+faststart"
            mux += ["-movflags", movflags, "-video_track_timescale", str(media.track_timescale)]
        with (temporary / "mux.log").open("w+b") as log:
            if _run_to_file(mux + [str(result)], subprocess.DEVNULL, cancel, log):
                log.seek(0)
                raise RuntimeError(log.read().decode(errors="replace")[-1000:] or "合并音轨失败。")
        _check_cancel(cancel)
        os.replace(result, destination)
    return {"frames": count, "repaired": repaired, "target_bitrate": bitrate, "normalized": normalized,
            "processor": processor.name if processor else None}
