# JYMediaProcess — ComfyUI 自定义节点集合

版本：**0.1.4** · 仓库：https://github.com/jamesjiang8280/comfyui-JYMediaProcess

本仓库包含以下 ComfyUI 节点（分类：`JYImageProcess/图像`、`JYImageProcess/视频`、`JYImageProcess/音频` 与 `image`）。节点分类前缀沿用 `JYImageProcess`，与本地代码注册一致，便于已有工作流与节点收藏继续使用：

| 节点 | 注册 ID | 分类 |
|---|---|---|
| JY 文件夹图片加载器 | `JYLoadImageFromFolder` | `JYImageProcess/图像` |
| JY 视频取帧参考 | `JYVideoFrames` | `JYImageProcess/图像` |
| JY 扩图板 | `JYOutpaintPad` | `JYImageProcess/图像` |
| 图像保存 JPG | `ImageSaveJPG` | `image` |
| JY 图片按比例缩放 | `JYimageScaleByRatio` | `JYImageProcess/图像` |
| JY 加载视频 | `JY_LoadVideo` | `JYImageProcess/视频` |
| JY 加载视频 FFmpeg | `JY_LoadVideoFFmpeg` | `JYImageProcess/视频` |
| Video Info JY | `Video_Info_JY` | `JYImageProcess/视频` |
| JY 音频分离裁剪 | `JYAudioCrop` | `JYImageProcess/音频` |

---

## 1. JY 文件夹图片加载器（JYLoadImageFromFolder）

不依赖 ComfyUI 的 `input` 目录：点击节点内「📁 选择文件夹」在 **ComfyUI 内置的资源管理器式文件浏览器**中选择目录（左侧文件夹、右侧图片缩略图与大图预览；支持直接输入绝对路径、「转到」、主目录与磁盘/根目录入口（Windows 自动枚举所有盘符，含映射的网络盘）），不再调用 Finder / 资源管理器。扫描目录中的图片并显示缩略图，**缩略图支持多选**，每选中一张图片就增加一个 `image_N` 输出。

### 输入

| 参数 | 类型 | 说明 |
|---|---|---|
| `folder_path` | STRING | 图片所在文件夹绝对路径（也支持手动输入） |
| `images` | STRING | 已选图片列表（JSON 数组，由节点缩略图多选自动写入，界面隐藏） |

### 输出

| 输出 | 类型 | 说明 |
|---|---|---|
| `image_1` … `image_N` | IMAGE | 每张选中的图片对应一个输出，`(1, H, W, 3)`，值域 0~1；最多 20 个 |

### 说明

- **只扫描图片文件**（`.png / .jpg / .jpeg / .webp / .bmp / .gif / .tiff / .tif`），其他格式文件与子文件夹均被忽略
- 多选：点击缩略图切换选中，选中项带序号角标；支持「全选」「清空」；选中数量变化时自动增减 `image_N` 输出
- 刷新：点击「🔄 刷新」重新扫描当前文件夹，更新缩略图列表（已选图片若仍存在会保留）
- 分辨率：选中的缩略图左上角显示 `宽×高`，大图预览标签同时显示分辨率
- 常用地址：选择框内置「⭐ 常用地址」，可用「⭐ 收藏当前」保存最多 3 个常用目录（存于浏览器 localStorage）；点击快速跳转，点 × 移除
- 预览：选中图片后在缩略图下方显示大图；多选时可用左右箭头切换当前预览的图片
- 直接读取所选目录中的原文件，**不会复制到 `input` 目录**
- 文件路径在加载边界做校验：仅允许所选文件夹的直接子文件，拒绝子目录与路径穿越
- 缩略图通过 `GET /jy/image_thumb` 生成并缓存（EXIF 方向已校正）；目录浏览使用 `GET /jy/browse`，图片列表使用 `GET /jy/list_images`
- 图片修改时间变化时自动重新执行（`IS_CHANGED`）

---

## 2. JY 视频取帧参考（JYVideoFrames）

载入视频、在节点内预览并截取任意长度窗口内最多 10 帧，输出 `frame_1` ~ `frame_10` 作为图像编辑节点的参考图。

### 输入

| 参数 | 类型 | 说明 |
|---|---|---|
| `video` | COMBO | ComfyUI `input` 目录中的视频；节点内可直接预览、上传 |
| `start_time` | FLOAT | 选取窗口起点（秒） |
| `duration` | FLOAT | 窗口长度（秒），上限由视频时长决定 |
| `timestamps` | STRING | 窗口内的相对时间点（秒，逗号分隔，最多 10 个）；抓帧后自动写入 |
| `max_size` | INT（可选） | 输出帧长边像素上限；`0` = 保持原尺寸 |

### 输出

输出数量**随已抓取帧数动态变化**（最多 10 个）：抓取 3 帧就只有 `frame_1` ~ `frame_3`。
未抓取任何帧（`timestamps` 为空）时按自动模式显示 10 个输出，在窗口内均匀取 10 帧；解不出的位置补 64×64 黑图。

### 节点内 UI

- 视频预览 + 时间轴（高亮选取窗口）
- 按钮：`上传视频` / `刷新列表` / `▶ 播放片段` / `＋ 抓取当前帧` / `清空`
- 点击时间轴定位；**右键点击带数字的黄色圆点取消该帧**（自动按时间重新排序并重编号）
- 也可 Shift+点击圆点删除；最多 10 帧

### 视频兼容性

- 取帧解码使用 **PyAV**（ComfyUI 自带 `av`），支持 H.264 / HEVC / VP9 等常见编码
- 预览使用 `GET /jy/video_proxy`：H.264 等浏览器兼容格式直接播放；**HEVC/H.265 等不兼容编码会自动用 ffmpeg 转码为 H.264 预览**（长边 ≤1280，缓存于 temp 目录）
- 视频列表接口 `GET /jy/video_list`，配合「刷新列表」按钮可刷新新拷入 input 目录的视频
- `ffmpeg` 仅用于不兼容编码的预览转码；未安装时取帧仍可用，但 HEVC 视频无节点内预览

---

## 3. JY 扩图板（JYOutpaintPad）

为扩图（outpainting）准备画布，支持三种填充方式，输出图像与 mask。迁移自「Z-Image-Turbo MLX 扩图板」。

### 输入

| 参数 | 类型 | 说明 |
|---|---|---|
| `image` | IMAGE | 源图 |
| `target_width` | INT | >0 且 `target_height` 也 >0 时，输出固定为该尺寸（源图等比缩放居中） |
| `target_height` | INT | 同上 |
| `left` / `top` / `right` / `bottom` | INT | 四边扩展 margin（未指定固定尺寸时使用，结果向上取整到 32 的倍数） |
| `mode` | COMBO | `smear`（拉伸边缘并模糊，推荐）/ `grey`（灰底）/ `mirror`（镜像） |
| `blur` | INT | smear 模式的模糊半径 |
| `feathering` | INT | mask 羽化半径 |

### 输出

| 输出 | 类型 | 说明 |
|---|---|---|
| `image` | IMAGE | 扩图后的画布 |
| `mask` | MASK | 扩图区域 mask（原内容为黑，扩展区域为白，带羽化） |

---

## 4. 图像保存 JPG（ImageSaveJPG）

保存为 JPG，可按日期自动建立子文件夹，输出目录跟随 ComfyUI 配置。保存后节点上显示保存结果文本（`xxxx.jpg保存成功`，换行 `保存位置：...`），不显示图片预览。

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `images` | IMAGE | — | 要保存的图像（可多张） |
| `filename_prefix` | STRING | `qwen21` | 文件名前缀，最终为 `前缀_序号.jpg` |
| `date_folder` | BOOLEAN | True | 保存在日期子文件夹中 |
| `date_format` | STRING | `%Y-%m-%d` | 日期文件夹格式（strftime） |
| `quality` | INT | 95 | JPEG 质量 1~100 |
| `dpi` | INT | 300 | 写入的 DPI |
| `optimize` | COMBO | `true` | 是否让 PIL 优化 JPEG |
| `number_padding` | INT | 4 | 序号位数，4 → `qwen21_0001.jpg` |
| `overwrite` | COMBO | `false` | `false` 自动递增序号；`true` 固定 `前缀.jpg` 覆盖 |
| `embed_workflow` | COMBO | `true` | 是否把 prompt / 工作流写入 JPEG EXIF |

输出 `images`（原样透传输入图像）。

---

## 5. JY 图片按比例缩放（JYimageScaleByRatio）

与 LayerStyle 的 `LayerUtility: ImageScaleByAspectRatio V2` 功能一致：按宽高比或自定义比例计算目标尺寸，并用 letterbox / crop / fill 适配图像与遮罩。

### 输入

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `aspect_ratio` | COMBO | `original` | `original` / `custom` / `1:1` / `3:2` / `4:3` / `16:9` / `2:3` / `3:4` / `9:16` |
| `proportional_width` | INT | 1 | `aspect_ratio=custom` 时的比例宽 |
| `proportional_height` | INT | 1 | `aspect_ratio=custom` 时的比例高 |
| `fit` | COMBO | `letterbox` | `letterbox` 留边 / `crop` 裁剪 / `fill` 拉伸 |
| `method` | COMBO | `lanczos` | 插值算法：lanczos / bicubic / hamming / bilinear / box / nearest |
| `round_to_multiple` | COMBO | `8` | 目标宽高向上取整到该倍数；`None` 不取整 |
| `scale_to_side` | COMBO | `None` | 按 `longest` / `shortest` / `width` / `height` / `total_pixel(kilo pixel)` 或 `None`（保持原始边长）确定尺寸 |
| `scale_to_length` | INT | 1024 | 上述基准长度（total_pixel 模式下为千像素） |
| `background_color` | STRING | `#000000` | letterbox 留边颜色 |
| `image`（可选） | IMAGE | — | 输入图像（可批量） |
| `mask`（可选） | MASK | — | 输入遮罩，随图像同尺寸缩放 |

### 输出

| 输出 | 类型 | 说明 |
|---|---|---|
| `image` | IMAGE | 缩放 / 适配后的图像（可批量） |
| `mask` | MASK | 缩放后的遮罩；未输入 mask 时为 None |
| `original_size` | BOX | 原始尺寸 `[宽, 高]` |
| `width` | INT | 目标宽度 |
| `height` | INT | 目标高度 |

---

## 6. JY 加载视频 / JY 加载视频 FFmpeg（JY_LoadVideo / JY_LoadVideoFFmpeg）

从 ComfyUI-VideoHelperSuite 提取并本地化，**视频来源与预览方式与「JY 视频取帧参考」完全一致**：`video` 是 ComfyUI `input` 目录的视频下拉框，节点内自带上传按钮、列表刷新与播放器预览。

| 节点 | 解码器 | 输出 |
|---|---|---|
| `JY_LoadVideo` | opencv | IMAGE / frame_count / audio / video_info |
| `JY_LoadVideoFFmpeg` | ffmpeg | IMAGE / mask / audio / video_info |

`JY_LoadVideo` 使用 `skip_first_frames` + `select_every_nth` 跳帧/抽帧；`JY_LoadVideoFFmpeg` 使用 `start_time` 按秒定位，能解 webm / HEVC 等非常规编码，并额外输出 alpha 蒙版（`mask = 1 - alpha`；无 alpha 的素材给 64×64 全 0 蒙版）。

公共参数：`force_rate`（0=保持源帧率）、`custom_width` / `custom_height`（0=按源尺寸，只填一边会等比推算）、`frame_load_cap`（0=全部）、`format`（None / AnimateDiff / Mochi / LTXV / Hunyuan / Cosmos / Wan / H3，决定宽高对齐粒度与帧数整除要求）。

节点内预览区与「JY 视频取帧参考」同款：播放器 + 时间轴（蓝条=本次会载入的片段、白线=播放头、两端标注 `0.00s` / 总时长）+ 按钮行 `上传视频` / `刷新列表` / `▶ 播放片段` / `＋ 设为起点` / `清空` + 状态行（时长·分辨率·帧率·总帧数）。

- `上传视频`：走 `/upload/image` 落在 input 目录并自动填入下拉框
- `刷新列表`：走 `/jy/video_list`
- `▶ 播放片段`：只播放蓝色区间（`start_time` + `duration`，或 `skip_first_frames` + `frame_load_cap`），再点一次暂停
- `＋ 设为起点`：把当前播放位置写进参数——FFmpeg 版写 `start_time`（秒），opencv 版写 `skip_first_frames`（帧）
- `清空`：起点归零

HEVC/H.265 等浏览器不支持的编码会经 `/jy/video_proxy` 自动转成 H.264 预览；时间轴区间由 `/jy/video_meta`（PyAV 读 fps / 帧数 / 时长）计算。

## 7. Video Info JY（Video_Info_JY）

功能与 VHS 的 `Video Info` 一致：接收加载节点的 `video_info`，输出 10 个数值——`source_fps🟨` / `source_frame_count🟨` / `source_duration🟨` / `source_width🟨` / `source_height🟨` 描述原片，`loaded_fps🟦` / `loaded_frame_count🟦` / `loaded_duration🟦` / `loaded_width🟦` / `loaded_height🟦` 描述实际载入（经过缩放、限帧、重采样）后的结果。

> 连线类型仍沿用 `VHS_VIDEOINFO`，方便与旧工作流衔接。

---

## 8. JY 音频分离裁剪（JYAudioCrop）

**一条音频进来，五条音频出去**：先把整首歌（或任意音轨）用 Demucs `htdemucs` 分离成 bass / drums / others / vocals 四路分轨，再按**统一时间区间**一起裁剪，一次拿到该段落的每条分轨，以及去掉人声的伴奏。用于「整首歌先分轨、再按镜头取某一段」的流程。

音频来源有**三种模式**（`source`），默认 `uploaded_file`：

| `source` | 来源 | 需要连线的输入 |
|---|---|---|
| `uploaded_file`（默认） | 直接在节点面板里上传/拖入音频或视频文件 | 不需要连线 |
| `audio` | 用 `audio` 输入端 | `audio`（AUDIO） |
| `video` | 用 `video` 输入端，节点自动提取音轨 | `video`（VIDEO） |

节点内置**音频预览面板**：执行一次后节点内直接画出波形，拖动琥珀色手柄即可设置起止点，无需手动输入秒数。

### 输入

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `source` | 枚举 | `uploaded_file` | 音频来源：`uploaded_file / audio / video` |
| `file` | STRING | 空 | 已上传的文件名（面板上的「⬆ 上传音频/视频」自动填写，文件存在 ComfyUI `input` 目录） |
| `start_time` | FLOAT | 0.0 | 区间起点（秒），拖动进度条左手柄自动写入 |
| `end_time` | FLOAT | 0.0 | 区间终点（秒）；`0` = 到音频结尾，超出时长自动截断到结尾 |
| `fade_ms` | FLOAT | 0.0 | 两端淡入淡出（毫秒）；`0` 为原样裁剪，`5~20` 可消除切点爆音 |
| `audio`（可选） | AUDIO | — | `source = audio` 时使用 |
| `video`（可选） | VIDEO | — | `source = video` 时使用，自动提取音轨（只解音频流，不逐帧解码视频） |
| `device`（可选） | 枚举 | `auto` | 分离设备：`auto / cuda / mps / cpu`。`auto` 依次尝试 CUDA → MPS → CPU |

### 输出

| 输出 | 类型 | 说明 |
|---|---|---|
| `bass` | AUDIO | 裁剪后的贝斯 |
| `drums` | AUDIO | 裁剪后的鼓 |
| `others` | AUDIO | 裁剪后的其他乐器 |
| `vocals` | AUDIO | 裁剪后的人声 |
| `instrumental` | AUDIO | `bass + drums + others` 直接相加，即去掉人声的伴奏 |

### 节点内预览面板

- 面板顶部是**来源行**：左侧标签显示当前模式（`文件` / `音频输入` / `视频输入`），文件模式下显示文件名和「⬆ 上传音频/视频」按钮
- **上传方式**：点按钮选文件，或直接把音频/视频拖到面板上；上传后文件名自动写入 `file`，波形区域清空等待重新运行。上传内容走 ComfyUI 自带的 `/upload/image` 接口，保存到 `input` 目录，多选同名文件会自动加序号
- 执行一次后回传整段音频的波形（22050 Hz、1200 个峰值桶）与采样率，面板上以镜像波形绘制；未选中的部分为灰色，选中的区间显示为青→蓝渐变并带顶部高亮条
- **拖拽交互**：拖左手柄 = 起点，拖右手柄 = 终点，拖选区中段 = 整体平移，点击波形 = 定位播放头，双击 = 选中整段；拖动时实时显示时间气泡，`start_time` / `end_time` 两个数值控件与面板双向同步
- 三个按钮：`▶ 试听选区`（播放当前区间）、`↻ 循环`（区间内循环）、`⤢ 全程`（重置为整段）
- 右上角显示输入采样率与本次分离耗时；每次执行会打印分离进度到 ComfyUI 进度条
- **旧工作流自动清理**：这个节点只有 `audio` / `video` 两个输入口。早期版本存下的工作流里可能残留 `bass / drums / others / vocals` 输入槽，加载时会自动移除

### 说明

- **视频只取音频流**：`video` 输入优先通过视频对象的源文件/流直接解音频（不把视频帧解出来），所以长视频也很快；只有拿不到源（例如内存里拼出来的视频）时才回退到 `get_components()`，并按视频的裁剪窗口对齐
- **模型走本地文件，不联网**：权重放在 `ComfyUI/models/demucs/`，第一次使用时自动准备——先尝试从 torch 缓存复制，没有再下载 `955717e8-8726e21a.th`（84 MB，`dl.fbaipublicfiles.com`）。不会访问 HuggingFace
- **分离结果按输入缓存**（LRU 保留 1 条）：只改 `start_time / end_time / fade_ms` 重跑时直接命中缓存，秒出结果，不重复推理
- 节点每次排队都会重新执行（方便面板刷新波形），命中分轨缓存时几乎不耗时
- 分离在 `44100 Hz` 下进行，输出与 ComfyUI 原生 AUDIO 格式一致（`{"waveform": (B, C, N), "sample_rate": int}`），`waveform` 为 `float32`
- 伴奏是三条分轨的**直接相加**，不做归一化与限幅——分轨本身相加即还原原始混音，音量关系不会被打乱
- 单声道输入会自动升混为双声道后分离，四路输出统一为双声道同长度
- 文件模式选了文件但文件被删、或模式对应输入没连线时，会给出明确中文报错（排队前就会提示）
- 区间无效（反相、整体超出时长）直接报错，并打印实际裁剪窗口
- 淡入淡出在拷贝出的新张量上处理，不会修改输入的音频数据
- 性能参考（macOS arm64，Apple M 系列）：30 秒音频分离 CPU 约 6.7 s、MPS 约 4.0 s；8 秒音频 CPU 端到端（含裁剪与预览回传）约 3.2 s。只改区间重跑命中缓存时约 0.01 s

---

## 安装

1. 将整个文件夹放入 ComfyUI 的 `custom_nodes` 目录：

```
ComfyUI/custom_nodes/comfyui-JYMediaProcess/
├── __init__.py
├── jy_video_nodes.py
├── jy_audio_nodes.py
├── web/
│   └── js/
│       ├── jy_video_frames.js
│       ├── jy_load_video.js
│       ├── jy_image_loader.js
│       ├── jy_audio_crop.js
│       └── jy_image_save.js
├── README.md
└── .gitignore
```

2. 重启 ComfyUI。

## 依赖

- ComfyUI（Python 3.10+）
- `numpy`、`Pillow`、`torch`（ComfyUI 环境自带）
- `PyAV`（`av`，视频取帧使用；ComfyUI 通常已自带）
- `opencv-python`（`JY_LoadVideo` 解码使用）
- `imageio-ffmpeg` 或系统 `ffmpeg`（`JY_LoadVideoFFmpeg` 解码、音轨抽取与预览转码使用；也可用 `JY_FORCE_FFMPEG_PATH` 指定路径）
- `psutil`（可选，`JY_LoadVideo` 读取可用内存做帧数保护；未安装时不做内存限制）
- `demucs==4.1.0`、`julius`、`lameenc`、`sphn`（`JYAudioCrop` 音频分离使用；建议 `pip install --no-deps demucs==4.1.0 julius lameenc sphn`，避免动到 ComfyUI 自带的 torch）
- 分离权重：首次运行 `JYAudioCrop` 会自动准备到 `ComfyUI/models/demucs/`（`htdemucs.yaml` + `955717e8-8726e21a.th`），无需手动下载

## 版本记录

- **0.1.4**：`JYAudioCrop` 支持三种音频来源（节点内上传文件 / `audio` 输入 / `video` 输入），面板新增来源行与「⬆ 上传音频/视频」按钮（支持拖拽上传，视频自动提取音轨），节点过矮时自动撑高以便完整显示面板
- **0.1.3**：`JYAudioCrop` 改为单路音频输入 + 内置 Demucs `htdemucs` 分离（本地权重、不联网、带进度与结果缓存），新增节点内音频波形预览面板（可拖拽设置起止点、试听选区），显示名改为「JY 音频分离裁剪」
- **0.1.2**：仓库更名为 `comfyui-JYMediaProcess`；README 按本地节点代码重新整理，补齐视频加载 / 视频信息 / 音频裁剪节点说明
- **0.1.1**：新增视频加载节点与音频区间裁剪节点
