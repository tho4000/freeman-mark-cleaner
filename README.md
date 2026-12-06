# Freeman Mark Cleaner 0.3

Windows 视频局部修复工具。用 Big LaMa 修复遮罩区域，用 FFmpeg 导出整片并复制原音轨。

![0.2 版主界面示意](assets/main-window-0.2.png)

## 版本记录

- **0.3**：预览中拖动或缩放遮罩自动保存关键帧，统一列表、时间轴和预览颜色。精简遮罩面板。完整 EXE 支持缺依赖启动，CUDA 检测移至窗口显示后。更新错误分开提示。
- **0.22 beta**：改进齿轮菜单和设置弹窗。
- **0.21**：加入轻量 EXE 和签名更新。
- **0.1–0.2**：加入多段遮罩、Big LaMa 修复和原音轨导出，整理了界面与应用图标。

## 启动

- **轻量 EXE**：完整解压 Windows x64 ZIP，再运行 `Freeman Mark Cleaner.exe`。保留同级 `ui-runtime/`，缺少处理依赖时仍可打开界面和「关于」。
- **视频处理依赖**：在 EXE 同级的 `.phase02/` 放置本机的 Python 环境、FFmpeg 和 Big LaMa。依赖安装后重启。可在「齿轮 → 视频处理」选择设备。
- **源码开发版**：按下方步骤准备依赖，再运行 `Start-MVP.cmd`。

## 使用

1. 打开视频。空格播放或暂停，也可逐帧定位，或直接输入播放时间后按 Enter 跳转。
2. 在预览中框选遮罩。拖框内移动，拖四角缩放，松手自动保存当前帧的位置和大小。多个关键帧之间自动过渡，时间轴菱形可左键定位、右键删除。
3. 用时间轴左右拖柄或右侧时间输入设置生效区间。Logo 消失时在最后一帧设为终点，重新出现时新建遮罩。
4. 导出 MP4 或 MKV。默认保持原分辨率，以源视频平均码率为目标进行两遍 H.264 编码。通过硬件检测的 NVIDIA 电脑可选择 NVENC。MP4 不兼容的音轨可以用 MKV 原样保留。

时间轴支持滚轮缩放、Shift 加滚轮平移。遮罩和关键帧保存在当前会话中。

## 从源码运行

使用带 Tk 的 Windows x64 Python 3.14.3。任选与本机匹配的一组：

```powershell
# Intel XPU，也可用于 CPU 回退
py -3.14 -m venv .phase02/venv
& .phase02/venv/Scripts/python.exe -m pip install 'torch==2.15.0+xpu' --index-url https://download.pytorch.org/whl/xpu
& .phase02/venv/Scripts/python.exe -m pip install -r requirements.txt

# NVIDIA CUDA
py -3.14 -m venv .phase02/venv-cuda
& .phase02/venv-cuda/Scripts/python.exe -m pip install 'torch==2.15.0+cu132' --index-url https://download.pytorch.org/whl/cu132
& .phase02/venv-cuda/Scripts/python.exe -m pip install -r requirements.txt
```

1. 将含 `ffmpeg.exe`、`ffprobe.exe` 和 `libx264` 的 Windows FFmpeg 构建解压到 `.phase02/ffmpeg/`。 [FFmpeg 下载页](https://ffmpeg.org/download.html#build-windows)
2. 固定 LaMa 源码版本并应用项目补丁。

   ```powershell
   git clone https://github.com/advimman/lama.git .phase02/lama-probe/assets/upstream
   git -C .phase02/lama-probe/assets/upstream checkout 786f5936b27fb3dacd2b1ad799e4de968ea697e7
   $patch = (Resolve-Path .phase02/lama-probe/upstream-inference.patch).Path
   git -C .phase02/lama-probe/assets/upstream apply $patch
   ```

3. 将 Big LaMa 的 `best.ckpt` 放到 `.phase02/lama-probe/assets/big-lama/models/`。 [LaMa 下载说明](https://github.com/advimman/lama)

## 构建与更新

用 `build_release.py build` 构建轻量 Windows x64 ZIP 和更新 ZIP。构建环境需要 Windows x64 Python 3.14、Tk、Pillow，并在 `.phase02/release-build-tools/` 准备 Cython 和 LLVM-MinGW。用 `build_release.py sign` 生成 `update.json`。完整参数见两个子命令的 `--help`。

- **完整 ZIP**包含 EXE、应用模块和 `ui-runtime/`。旧版首次升级以取得新版启动器及独立界面运行环境时，请用完整 ZIP。
- **更新 ZIP**用于「齿轮 → 关于 → 检查更新」，只替换版本目录，保留本机 `.phase02`。GitHub Releases 继续提供签名清单和更新 ZIP。
- 从 0.22 beta 升到 0.3 时，请手动使用完整 ZIP。旧更新器按数字段比较版本，将 0.3 排在 0.22 之前。
- 公开发布时，清单签名内的 HTTPS 地址必须与发行标签和附件名称一致。客户端验签后才比较版本，下载后还会校验 ZIP 字节数与 SHA-256。

