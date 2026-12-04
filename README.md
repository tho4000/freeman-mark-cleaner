# Freeman Mark Cleaner 0.21

Windows 桌面 MVP。使用项目内的 Big LaMa 和 FFmpeg，对指定时间段的矩形遮罩分别做局部修复。

![Freeman Mark Cleaner 0.2 主界面，展示视频预览、遮罩设置和时间轴](assets/main-window-0.2.png)

## 版本记录

- **0.21** — 导出完成弹窗以主窗口为基准水平、垂直居中，3D 礼花缩至 64 × 64 基准像素。新增 `AGENTS.md`，记录跨电脑协作和交接流程。
- **0.2** — 统一深色标题栏，更新软件图标与播放、暂停图形，并在 README 加入主界面截图。
- **0.1** — 首个 Windows 桌面版本，支持多段遮罩、Big LaMa 修复和保留音轨导出。便携版包含 NVIDIA CUDA 与 Intel XPU。

## 启动

**Windows x64 便携版**请完整解压 ZIP，再双击 [Start-Freeman.cmd](Start-Freeman.cmd)。同一套软件包含 NVIDIA CUDA 和 Intel XPU 运行环境，会优先选择可用的 NVIDIA CUDA。没有可用 CUDA 时，启动 Intel XPU 运行环境，由它选择兼容的 Intel 显卡或 CPU。使用显卡加速需要电脑上已有兼容的显卡驱动。包内提供 Python、模型和 FFmpeg，软件可离线运行。 [PyTorch 显卡支持说明](https://docs.pytorch.org/get-started/additional-platforms/)

**开发目录**使用 `Start-MVP.cmd` 启动已有项目虚拟环境。两种启动方式都可以在「设置」中选择 CPU 或当前运行环境识别到的显卡。设备选择保存在对应的运行环境目录。

FFmpeg 位于 .phase02/ffmpeg，Big LaMa 权重位于 .phase02/lama-probe/assets。模型在首次修复导出时加载。启动和导出无需联网。

## 操作

1. 打开视频。在主窗口按空格可播放或暂停，播放预览从 Windows 音频设备播放第一条音轨。拖动时间轴、输入跳转时间或使用前后帧按钮都可定位。时间轴有焦点时，左右方向键移动一帧，按住 Shift 移动十帧。
2. 时间轴缩略图随视野刷新。滚轮以鼠标位置为中心缩放，Shift 加滚轮或拖动底部滚动条可平移。点「全片」回到完整视野。短遮罩在全片视图也有可点的胶囊。双击遮罩条或列表项，或选中后点「聚焦遮罩」，可以放大该区间。
3. 在画面上拖框新建遮罩。选中遮罩后，胶片带以黄色标出它的生效区间，左右拖柄在当前缩放比例下修改起点和终点。需要放大时，点「聚焦遮罩」或使用滚轮。选过手柄后，可按 Alt 加左右方向键逐帧微调该端点。右侧的时、分、秒、毫秒可用 Tab 切换。「设为起点」「设为终点」分别把当前帧设为第一帧或最后一帧；手动输入的结束时间从该帧起停止生效。导出保留完整视频。
4. 点「导出视频」保存 MP4 或 MKV。底部显示处理进度、修复帧数和当前阶段，也可以取消。成片保存后会弹出 3D 礼花窗口，显示「视频处理完成」和总用时（时:分:秒）。

导出保持原分辨率，默认以源视频平均码率为目标进行两遍 H.264 编码。NVIDIA 台式机通过编码检测后，可在「设置 → 导出编码」选择「快速导出 · NVIDIA NVENC」。快速模式在修复时直接交给显卡编码，省去无损临时视频和两遍软件编码。它仍以源平均码率为目标，实际码率和画面细节会因素材而异。视频处理器单独控制 Big LaMa 推理。

恒定帧率素材沿用原帧率。发现不等间隔的帧时间戳时，按源时间轴和标称帧率对齐画面。这可能重复邻近画面或合并同一输出时刻的画面。音轨直接复制并保留相对起点，MP4 不兼容的音轨使用 MKV 保留。两遍编码使用无损临时文件，长片需要更多临时磁盘空间。输入支持偶数宽高、逐行扫描的 SDR 视频。遮罩保存在当前会话内。

## 模型接口

video.py 中的 InpaintBackend 定义帧序列、逐帧遮罩和邻帧数量的契约。导出器只缓存所需的邻域帧，并把模型输出合成到当前生效区域。Big LaMa 支持 CUDA、XPU 和 CPU；SVOR 可通过实现同一契约并注册为另一后端接入。

## 从源码运行

使用带 Tk 的 Windows x64 Python 3.14.3。在项目根目录按硬件选择一个命令组。两套环境也可以同时创建。

```powershell
# NVIDIA CUDA
py -3.14 -m venv .phase02/venv-cuda
& .phase02/venv-cuda/Scripts/python.exe -m pip install 'torch==2.15.0+cu132' --index-url https://download.pytorch.org/whl/cu132
& .phase02/venv-cuda/Scripts/python.exe -m pip install -r requirements.txt

# Intel XPU，也可用于 CPU 回退
py -3.14 -m venv .phase02/venv
& .phase02/venv/Scripts/python.exe -m pip install 'torch==2.15.0+xpu' --index-url https://download.pytorch.org/whl/xpu
& .phase02/venv/Scripts/python.exe -m pip install -r requirements.txt
```

获取 [Windows FFmpeg](https://ffmpeg.org/download.html#build-windows)，将包含 `bin/ffmpeg.exe` 和 `bin/ffprobe.exe` 的目录解压到 `.phase02/ffmpeg/` 下。双遍编码需要包含 `libx264` 的构建。

```powershell
git clone https://github.com/advimman/lama.git .phase02/lama-probe/assets/upstream
git -C .phase02/lama-probe/assets/upstream checkout 786f5936b27fb3dacd2b1ad799e4de968ea697e7
$patch = (Resolve-Path .phase02/lama-probe/upstream-inference.patch).Path
git -C .phase02/lama-probe/assets/upstream apply $patch
```

按 [LaMa 上游说明](https://github.com/advimman/lama) 下载 Big LaMa 模型，将 `best.ckpt` 放在 `.phase02/lama-probe/assets/big-lama/models/`。完成后运行 `Start-MVP.cmd`。

源码仓库存放应用、构建脚本和运行说明。视频、模型权重、Python 环境及便携构建产物由本地单独管理。便携构建需要两套运行环境，先运行 `.phase02/venv-cuda/Scripts/python.exe -B pack_portable.py` 组装目录，在该目录启动验收后用 `--archive-only` 生成 ZIP 和 SHA-256 文件。
