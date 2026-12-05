# Freeman Mark Cleaner 0.22 beta

Codex开发的 Windows 桌面程序。使用项目内的 Big LaMa 和 FFmpeg，对指定时间段的矩形遮罩分别做局部修复。测试显卡：Intel 集显及 RTX5080。

![Freeman Mark Cleaner 0.2 主界面，展示视频预览、遮罩设置和时间轴](assets/main-window-0.2.png)

## 版本记录

- **待发布的 EXE 更新** — 新增随包提供的 `ui-runtime/`。缺少视频处理依赖时仍可进入主界面和「关于」，使用需要依赖的视频功能时会显示居中提示。
- **0.22 beta** — 放大实心设置齿轮并移至导出按钮右侧，改用深色圆角下拉菜单。视频处理窗口相对主窗口居中。
- **0.21** — 新增无黑窗的轻量 EXE、齿轮菜单和签名更新。导出完成弹窗以主窗口为基准居中，3D 礼花缩至 64 × 64 基准像素。新增 `AGENTS.md` 交接说明。
- **0.2** — 统一深色标题栏，更新软件图标与播放、暂停图形，并在 README 加入主界面截图。
- **0.1** — 首个 Windows 桌面版本，支持多段遮罩、Big LaMa 修复和保留音轨导出。便携版包含 NVIDIA CUDA 与 Intel XPU。

## 启动

**Windows x64 便携版**请完整解压 ZIP，再双击 [Start-Freeman.cmd](Start-Freeman.cmd)。同一套软件包含 NVIDIA CUDA 和 Intel XPU 运行环境，会优先选择可用的 NVIDIA CUDA。没有可用 CUDA 时，启动 Intel XPU 运行环境，由它选择兼容的 Intel 显卡或 CPU。使用显卡加速需要电脑上已有兼容的显卡驱动。包内提供 Python、模型和 FFmpeg，软件可离线运行。 [PyTorch 显卡支持说明](https://docs.pytorch.org/get-started/additional-platforms/)

**开发目录**使用 `Start-MVP.cmd` 启动已有项目虚拟环境。通过「齿轮 → 视频处理」可选择 CPU 或当前运行环境识别到的显卡。设备选择保存在对应的运行环境目录。

**轻量 EXE**请完整解压 Windows x64 ZIP，再运行 `Freeman Mark Cleaner.exe`。右上角齿轮可打开「视频处理」或「关于」，在「关于」可手动检查、下载和安装应用更新。

支持缺依赖启动的 EXE 使用两个与 EXE 同级的目录。

- `.phase02/` 存放本机的 XPU 或 CUDA Python 环境、FFmpeg 和 Big LaMa。启动器优先使用其中可用的 Python 环境。准备好视频处理依赖后，重新启动软件。
- `ui-runtime/` 随完整 ZIP 提供，包含用于界面的 Python、Tk 和 Pillow。缺少 `.phase02` 或其中的虚拟环境找不到基础 Python 时，EXE 可用它直接打开主界面和「关于」。使用缺少依赖的视频功能时才会显示「尚未安装运行依赖包，无法修复视频。」即使本机已配置好 `.phase02`，也建议保留 `ui-runtime/`，迁移时随 EXE 一起复制。

FFmpeg 位于 .phase02/ffmpeg，Big LaMa 权重位于 .phase02/lama-probe/assets。模型在首次修复导出时加载。启动和导出无需联网。

## 操作

1. 打开视频。在主窗口按空格可播放或暂停，播放预览从 Windows 音频设备播放第一条音轨。拖动时间轴、输入跳转时间或使用前后帧按钮都可定位。时间轴有焦点时，左右方向键移动一帧，按住 Shift 移动十帧。
2. 时间轴缩略图随视野刷新。滚轮以鼠标位置为中心缩放，Shift 加滚轮或拖动底部滚动条可平移。点「全片」回到完整视野。短遮罩在全片视图也有可点的胶囊。双击遮罩条或列表项，或选中后点「聚焦遮罩」，可以放大该区间。
3. 在画面上拖框新建遮罩。选中遮罩后，胶片带以黄色标出它的生效区间，左右拖柄在当前缩放比例下修改起点和终点。需要放大时，点「聚焦遮罩」或使用滚轮。选过手柄后，可按 Alt 加左右方向键逐帧微调该端点。右侧的时、分、秒、毫秒可用 Tab 切换。「设为起点」「设为终点」分别把当前帧设为第一帧或最后一帧；手动输入的结束时间从该帧起停止生效。导出保留完整视频。
4. 点「导出视频」保存 MP4 或 MKV。底部显示处理进度、修复帧数和当前阶段，也可以取消。成片保存后会弹出 3D 礼花窗口，显示「视频处理完成」和总用时（时:分:秒）。

导出保持原分辨率，默认以源视频平均码率为目标进行两遍 H.264 编码。NVIDIA 台式机通过编码检测后，可在「齿轮 → 视频处理」的导出编码区选择「快速导出 · NVIDIA NVENC」。快速模式在修复时直接交给显卡编码，省去无损临时视频和两遍软件编码。它仍以源平均码率为目标，实际码率和画面细节会因素材而异。视频处理器单独控制 Big LaMa 推理。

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

## 构建和发布轻量 EXE

用已安装 Pillow、带 Tk 的 Windows x64 Python 3.14 环境运行构建脚本。Cython 和 LLVM-MinGW 只用于构建。将 `llvm-mingw-20261202-ucrt-x86_64.zip` 解压到 `.phase02/release-build-tools/`，保留其中的工具链目录。启动器和签名工具使用 Windows 自带 .NET Framework 的 C# 编译器。 [LLVM-MinGW 发布页](https://github.com/mstorsjo/llvm-mingw/releases/tag/20261202)

```powershell
$python = '.phase02/venv/Scripts/python.exe'
& $python -m pip install --target .phase02/release-build-tools 'Cython==3.3.2'
$keys = Join-Path $env:LOCALAPPDATA 'FreemanMarkCleaner/Signing'
New-Item -ItemType Directory -Path $keys -Force | Out-Null
$privateKey = Join-Path $keys 'freeman-update-signing.dpapi'
$publicKey = Join-Path $keys 'freeman-update-public.xml'
# 首次发行时生成一次。续发版本使用相同的签名密钥。
& $python -B build_release.py create-key --key $privateKey --public-key $publicKey
$feedUrl = 'https://github.com/tho4000/freeman-mark-cleaner/releases/latest/download/update.json'
& $python -B build_release.py build --public-key $publicKey --feed $feedUrl
```

`$feedUrl` 是公开 HTTPS 更新清单的地址。构建脚本在 `dist/exe/` 输出可首次安装的轻量 ZIP，以及只包含程序和界面资源的 `*-update.zip`。后端依赖和个人设置继续保存在 `.phase02`。程序版本目录可独立切换，更新后等待新版主窗口确认启动，启动失败时切回上个版本。

首次切换到支持缺依赖启动的版本时，请使用完整的 Windows x64 ZIP。完整包提供新版 EXE 和 `ui-runtime/`，应用内更新 ZIP 只替换版本目录。完整包、更新 ZIP 和签名清单已在本地生成于 `dist/exe/0.22-dependency-startup/`，软件仍显示 0.22 beta。GitHub 上已发布的 0.22 beta 使用此前的启动器。检查更新只识别版本号更高的包，因此已安装 0.22 的用户需要手动切换。

### 签名更新清单

`update.json` 是客户端检查更新时读取的文件，文件名保持固定。清单记录供客户端比较的版本号、更新 ZIP 的 HTTPS 下载地址、字节数、SHA-256 和更新说明。客户端先验证清单签名，再比较版本。下载后还会核对 ZIP 的大小和 SHA-256，通过后才安装。

同一次发布可以重复使用同一份清单。只要版本、下载地址、ZIP 内容或更新说明有变动，就重新生成并签名。用 `build_release.py sign --version <数字版本> --package <更新ZIP> --output <update.json> --key <私钥文件> --url <更新ZIP的HTTPS地址> --notes <更新说明>` 生成清单。已有同名文件时，先在另一个目录生成新的 `update.json`，校验后再替换。签名在持有 DPAPI 私钥的电脑完成，客户端内置验证公钥，检查更新无需 GitHub 令牌。

### GitHub Releases 发布检查

1. 确认 GitHub 发行版的实际标签，并复制更新 ZIP 对应的下载地址。发行标题和标签可以不同，清单里的 URL 必须与实际标签和附件名逐字一致。
2. 把更新 ZIP 和同一份签名 `update.json` 上传到发行附件。首次使用的轻量 EXE ZIP 可放在同一发布页，它是独立的下载项。
3. 发布后验证 `releases/latest/download/update.json` 可以下载，再检查清单里的 URL 是否能下载 ZIP，并核对下载文件的 SHA-256。在旧版客户端重新打开「关于」，点击「检查更新」验证。

0.22 beta 的实际标签是 `0.22`，更新附件名是 `Freeman-Mark-Cleaner-0.22-beta-update.zip`。因此下载路径用 `/releases/download/0.22/`。如果软件能发现新版，但下载返回 404，先核对清单里的标签和附件名。只改下载地址时，替换重新签名的 `update.json` 即可，已有 ZIP 可以保留。
