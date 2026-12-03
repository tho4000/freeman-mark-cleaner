import argparse
import ctypes
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
import typing
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import torch


ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
FFMPEG = ROOT.parent / "ffmpeg" / "ffmpeg-9.1-essentials_build" / "bin" / "ffmpeg.exe"
SIZE = (640, 360)
FPS = 12
FRAMES = 72
CROP = (256, 192)
MIB = 1024**2
FONT_DIR = Path(os.environ["SystemRoot"]) / "Fonts"


@dataclass(frozen=True)
class Segment:
    first: int
    stop: int
    x: int
    y: int
    width: int
    height: int

    @property
    def roi(self):
        return np.s_[self.y:self.y + self.height, self.x:self.x + self.width]


SEGMENTS = (Segment(6, 30, 50, 100, 82, 30), Segment(42, 66, 458, 240, 126, 46))


class ProcessMemory(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [
        (name, ctypes.c_size_t) for name in (
            "peak_rss", "rss", "peak_paged_pool", "paged_pool", "peak_nonpaged_pool",
            "nonpaged_pool", "commit", "peak_commit", "private",
        )
    ]


def memory():
    counters = ProcessMemory()
    counters.cb = ctypes.sizeof(counters)
    get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
    get_memory.argtypes = [ctypes.c_void_p, ctypes.POINTER(ProcessMemory), ctypes.c_ulong]
    if not get_memory(ctypes.c_void_p(-1), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError()
    return {name + "_mib": round(getattr(counters, name) / MIB, 2)
            for name in ("rss", "peak_rss", "private", "peak_commit")}


def training_mapping(*_):
    return {}


def load_model(device):
    sys.path.insert(0, str(ASSETS / "upstream"))
    from saicinpainting.training.modules.ffc import FFCResNetGenerator

    # Big LaMa preset from configs/training/big-lama.yaml, with references resolved.
    model = FFCResNetGenerator(
        input_nc=4, output_nc=3, ngf=64, n_downsampling=3, n_blocks=18,
        add_out_act="sigmoid",
        init_conv_kwargs={"ratio_gin": 0, "ratio_gout": 0, "enable_lfu": False},
        downsample_conv_kwargs={"ratio_gin": 0, "ratio_gout": 0, "enable_lfu": False},
        resnet_conv_kwargs={"ratio_gin": 0.75, "ratio_gout": 0.75, "enable_lfu": False},
    )
    checkpoint = ASSETS / "big-lama" / "models" / "best.ckpt"
    # The original archive also stores training metadata. Restore those records
    # into inert classes, and load the actual tensors with the restricted loader.
    training_types = (
        "pytorch_lightning.callbacks.model_checkpoint.ModelCheckpoint",
        "omegaconf.base.ContainerMetadata",
        "omegaconf.base.Metadata",
        "omegaconf.dictconfig.DictConfig",
        "omegaconf.listconfig.ListConfig",
        "omegaconf.nodes.AnyNode",
    )
    placeholders = [(type(path.rsplit(".", 1)[-1], (), {}), path) for path in training_types]
    with torch.serialization.safe_globals([
        dict, list, int, typing.Any, (training_mapping, "collections.defaultdict"), *placeholders,
    ]):
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)["state_dict"]
    generator = {key.removeprefix("generator."): value for key, value in state.items()
                 if key.startswith("generator.")}
    model.load_state_dict(generator, strict=True)
    model = model.eval().to(device)
    return lambda image, mask: model(torch.cat((image * (1 - mask), mask), dim=1))


def make_frames():
    x = np.linspace(0, 1, SIZE[0])
    y = np.linspace(0, 1, SIZE[1])[:, None]
    title = ImageFont.truetype(FONT_DIR / "segoeuib.ttf", 27)
    label = ImageFont.truetype(FONT_DIR / "segoeui.ttf", 17)
    code = ImageFont.truetype(FONT_DIR / "consola.ttf", 15)
    for frame in range(FRAMES):
        t = frame / FPS
        sweep = np.sin(6 * x - t * 1.5) * 5
        rgb = np.stack((34 + 15 * x + 16 * y + sweep, 69 + 15 * x + 11 * y + sweep,
                        99 + 9 * x + 19 * y + sweep), axis=2).astype(np.uint8)
        clean = Image.fromarray(rgb)
        draw = ImageDraw.Draw(clean)
        draw.rectangle((26, 22, 613, 74), fill="#142c43")
        draw.text((42, 31), "Signals and motion", font=title, fill="#f3f7ff")
        draw.line((35, 121, 295, 121), fill="#77a5ba", width=2)
        draw.text((45, 153), "Sampling a moving signal", font=label, fill="#f0f5fc")
        draw.line((53, 205, 53, 304, 303, 304), fill="#9ac4d8", width=2)
        wave = [(px, int(255 + 22 * math.sin(px * .037 - t * 2.1))) for px in range(56, 302)]
        draw.line(wave, fill="#66e3c7", width=3)
        draw.rectangle((390, 175, 610, 320), fill="#223950", outline="#708fa7")
        draw.text((409, 190), "Moving window", font=label, fill="#f0f5fc")
        draw.text((407, 228), "y = sin(x - phase)", font=code, fill="#b6e0f0")
        draw.text((407, 251), "phase = t * 2.1", font=code, fill="#b6e0f0")
        tick = int(462 + 69 * math.sin(t * 2))
        draw.line((407, 282, 590, 282), fill="#718fa5", width=2)
        draw.ellipse((tick - 9, 273, tick + 9, 291), fill="#67e8b4")
        draw.text((28, 329), f"Synthetic lesson  /  {t:04.1f}s", font=label, fill="#e9f2f8")

        marked = clean.copy()
        active = next((segment for segment in SEGMENTS if segment.first <= frame < segment.stop), None)
        if active:
            x0, y0, w, h = active.x, active.y, active.width, active.height
            draw = ImageDraw.Draw(marked)
            draw.rounded_rectangle((x0 + 3, y0 + 3, x0 + w - 4, y0 + h - 4),
                                   radius=6, fill="#f05756", outline="white", width=1)
            draw.text((x0 + w / 2, y0 + h / 2), "DEMO", anchor="mm", font=label, fill="white")
        yield np.asarray(clean), np.asarray(marked), active


@torch.inference_mode()
def predict_crop(model, rgb, mask, device):
    tensor = torch.from_numpy(rgb.transpose(2, 0, 1).copy()).unsqueeze(0).to(device, torch.float32) / 255
    mask_tensor = torch.from_numpy(mask.astype(np.float32, copy=False)[None, None]).to(device)
    result = model(tensor, mask_tensor)[0].permute(1, 2, 0).cpu().numpy()
    if not np.isfinite(result).all():
        raise ValueError("LaMa produced non-finite values")
    return (result.clip(0, 1) * 255).round().astype(np.uint8)


def inpaint(model, image, segment, device):
    w, h = CROP
    left = min(max(0, segment.x + segment.width // 2 - w // 2), SIZE[0] - w)
    top = min(max(0, segment.y + segment.height // 2 - h // 2), SIZE[1] - h)
    crop = image[top:top + h, left:left + w]
    local_x, local_y = segment.x - left, segment.y - top
    roi = np.s_[local_y:local_y + segment.height, local_x:local_x + segment.width]
    mask = np.zeros((h, w), dtype=np.float32)
    mask[roi] = 1
    repaired = image.copy()
    repaired[segment.roi] = predict_crop(model, crop, mask, device)[roi]
    return repaired


def write_video(path, rgb_frames):
    args = [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
            "-pix_fmt", "rgb24", "-s", "640x360", "-r", str(FPS), "-i", "pipe:0",
            "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(path)]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as encoder:
        for frame in rgb_frames:
            encoder.stdin.write(frame.tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError(f"FFmpeg failed for {path.name}")


def contact_sheet(path, rows):
    sheet = Image.new("RGB", (960, 632), "#122237")
    draw = ImageDraw.Draw(sheet)
    label = ImageFont.truetype(FONT_DIR / "segoeui.ttf", 17)
    for column, text in enumerate(("Clean reference", "Logo input", "LaMa output")):
        draw.text((column * 320 + 8, 6), text, font=label, fill="white")
    for row, (index, frames) in enumerate(rows):
        y = 30 + row * 200
        for column, frame in enumerate(frames):
            sheet.paste(Image.fromarray(frame).resize((320, 180), Image.Resampling.LANCZOS),
                        (column * 320, y))
        draw.text((7, y + 179), f"{index / FPS:.2f}s", font=label, fill="white")
    sheet.save(path)


def summarize(samples):
    def psnr(mse):
        return 10 * math.log10(255**2 / mse)

    return {
        "frames": len(samples),
        "input_roi_psnr_db": psnr(statistics.mean(row["in_mse"] for row in samples)),
        "repaired_roi_psnr_db": psnr(statistics.mean(row["out_mse"] for row in samples)),
        "repaired_roi_mae": statistics.mean(row["out_mae"] for row in samples),
        "temporal_residual_mae": statistics.mean(row["temporal"] for row in samples
                                                  if row["temporal"] is not None),
        "median_frame_ms": 1000 * statistics.median(row["seconds"] for row in samples),
        "inference_seconds": sum(row["seconds"] for row in samples),
    }


def configure_torch_runtime(device):
    torch.set_num_threads(4)
    if torch.device(device).type == "cuda":
        torch.backends.fp32_precision = "ieee"
        torch.backends.cuda.matmul.fp32_precision = "ieee"
        torch.backends.cudnn.fp32_precision = "ieee"


def benchmark(device, smoke):
    accelerator = {"xpu": torch.xpu, "cuda": torch.cuda}.get(device)
    if accelerator and not accelerator.is_available():
        raise RuntimeError(f"PyTorch {device.upper()} unavailable")
    configure_torch_runtime(device)
    start = time.perf_counter()
    baseline = memory()
    model = load_model(device)
    loaded = memory()
    load_time = time.perf_counter() - start
    print(f"Loaded Big LaMa on {device} in {load_time:.2f}s", flush=True)

    data = list(make_frames())
    start_warm = time.perf_counter()
    _, example, active = data[SEGMENTS[0].first]
    inpaint(model, example, active, device)
    warmup = time.perf_counter() - start_warm
    print(f"Warmup passed in {warmup:.2f}s", flush=True)
    if smoke:
        return
    after_warmup = memory()
    if accelerator:
        accelerator.synchronize()
        accelerator.reset_peak_memory_stats()

    samples = {segment: [] for segment in SEGMENTS}
    residuals = {}
    restored = []
    for index, (clean, marked, active) in enumerate(data):
        frame_start = time.perf_counter()
        repaired = inpaint(model, marked, active, device) if active else marked
        duration = time.perf_counter() - frame_start
        if active:
            roi = active.roi
            outside = np.ones(marked.shape[:2], dtype=bool)
            outside[roi] = False
            np.testing.assert_array_equal(repaired[outside], marked[outside])
            in_error = marked[roi].astype(np.float32) - clean[roi]
            out_error = repaired[roi].astype(np.float32) - clean[roi]
            previous = residuals.get(active)
            samples[active].append({
                "frame": index, "seconds": duration, "in_mse": float((in_error**2).mean()),
                "out_mse": float((out_error**2).mean()), "out_mae": float(np.abs(out_error).mean()),
                "temporal": None if previous is None else float(np.abs(out_error - previous).mean()),
            })
            residuals[active] = out_error
        else:
            np.testing.assert_array_equal(repaired, clean)
        restored.append(repaired)
        if (index + 1) % 12 == 0:
            print(f"Checked {index + 1}/{FRAMES} frames", flush=True)

    after_inference = memory()
    gpu = ({"allocated_peak_mib": accelerator.max_memory_allocated() / MIB,
            "reserved_peak_mib": accelerator.max_memory_reserved() / MIB}
           if accelerator else None)
    output = ROOT / ("results-cuda" if device == "cuda" else "results")
    output.mkdir(exist_ok=True)
    export_start = time.perf_counter()
    write_video(output / "clean.mp4", (clean for clean, _, _ in data))
    write_video(output / "with-logo.mp4", (marked for _, marked, _ in data))
    write_video(output / "repaired.mp4", restored)
    export_time = time.perf_counter() - export_start
    contact_sheet(output / "comparison.png", [(i, (*data[i][:2], restored[i])) for i in (12, 36, 53)])

    metrics = {
        "device": device, "weights": "original", "torch": torch.__version__, "fps": FPS, "frames": FRAMES,
        "frame_size": SIZE, "crop_size": CROP, "passthrough_frames": FRAMES - sum(map(len, samples.values())),
        "inference_seconds": sum(row["seconds"] for rows in samples.values() for row in rows),
        "load_seconds": load_time, "warmup_seconds": warmup,
        "export_three_mp4_seconds": export_time, "total_seconds": time.perf_counter() - start,
        "process_memory": {"baseline": baseline, "loaded": loaded,
                           "after_warmup": after_warmup, "after_inference": after_inference,
                           "after_export": memory()},
        f"{device}_tensor_allocator": gpu,
        "device_name": accelerator.get_device_name() if accelerator else None,
        "cuda_version": torch.version.cuda,
        "segments": [{**segment.__dict__, **summarize(rows), "per_frame": rows}
                     for segment, rows in samples.items()],
    }
    (output / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in metrics.items() if key != "segments"}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", choices=("cpu", "xpu", "cuda"), default="xpu")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--fixtures-only", action="store_true")
    args = parser.parse_args()
    if args.fixtures_only:
        output = ROOT / "results"
        output.mkdir(exist_ok=True)
        data = list(make_frames())
        write_video(output / "clean.mp4", (clean for clean, _, _ in data))
        write_video(output / "with-logo.mp4", (marked for _, marked, _ in data))
    else:
        benchmark(args.device, args.smoke)
