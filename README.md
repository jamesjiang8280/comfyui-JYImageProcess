# JYImageProcess — ComfyUI 自定义节点集合

本仓库包含以下 ComfyUI 节点（分类：`JYImageProcess/图像` 与 `image`）：

| 节点 | 注册 ID | 分类 |
|---|---|---|
| JY 文件夹图片加载器 | `JYLoadImagesFromFolder` | `JYImageProcess/图像` |
| JY 图片加载器（文件夹） | `JYLoadImageFromFolder` | `JYImageProcess/图像` |
| JY 视频取帧参考 | `JYVideoFrames` | `JYImageProcess/图像` |
| JY 扩图板 | `JYOutpaintPad` | `JYImageProcess/图像` |
| 图像保存 JPG | `ImageSaveJPG` | `image` |

---

## 1. JY 文件夹图片加载器（JYLoadImagesFromFolder）

鼠标选择文件夹（或手动输入绝对路径），循环加载文件夹内所有图片，以 **IMAGE batch** 方式一次性输出。

### 输入

| 参数 | 类型 | 说明 |
|---|---|---|
| `folder_path` | STRING | 图片文件夹绝对路径。支持手动输入，或点击「📁 选择文件夹」调用系统原生文件夹选择框（macOS Finder / Windows 资源管理器） |
| `include_subfolders` | BOOLEAN | 是否包含所选文件夹下所有子文件夹中的图片 |

### 输出

| 输出 | 类型 | 说明 |
|---|---|---|
| `images` | IMAGE | 图片 batch，形状 `(B, H, W, C)`，值域 0~1 |

### 说明

- 节点内提供「📁 选择文件夹」按钮（调用系统原生文件夹对话框），也可手动输入路径；选择后节点内显示该文件夹及子文件夹的**结构树**（每层图片数量，不显示图片）
- 支持扩展名：`.png / .jpg / .jpeg / .webp / .bmp / .gif / .tiff / .tif`
- 图片尺寸不一致时，以文件夹内最大 `H×W` 为画布，小图**居中黑边填充**（原图内容不缩放、不变形），再安全 `np.stack` 成 batch，避免 `all input arrays must have the same shape` 报错
- 文件夹内容变化时自动重新执行（`IS_CHANGED`），路径无效时给出明确提示（`VALIDATE_INPUTS`）

---

## 2. JY 图片加载器（文件夹）（JYLoadImageFromFolder）

不依赖 ComfyUI 的 `input` 目录：点击节点内「📁 选择文件夹」打开系统原生文件夹选择框（macOS Finder / Windows 资源管理器；不可用时回退到内置目录浏览），选定后自动扫描该目录中的图片，显示缩略图与文件名，点选即可直接加载原文件（**不会复制到 `input` 目录**）。`folder_path` 也支持手动输入。

### 输入

| 参数 | 类型 | 说明 |
|---|---|---|
| `folder_path` | STRING | 图片所在文件夹绝对路径（由节点内目录浏览弹窗写入） |
| `image` | COMBO | 所选文件夹中的图片文件名（点击缩略图或下拉框选择） |

### 输出

| 输出 | 类型 | 说明 |
|---|---|---|
| `IMAGE` | IMAGE | 图片张量 `(1, H, W, 3)`，值域 0~1 |
| `MASK` | MASK | 透明通道 mask（`1 - alpha`，不透明为 0）；无 Alpha 时为全 0 |
| `filename` | STRING | 图片文件名 |

### 说明

- **只扫描图片文件**（`.png / .jpg / .jpeg / .webp / .bmp / .gif / .tiff / .tif`），其他格式文件与子文件夹均被忽略
- 文件路径在加载边界做校验：仅允许所选文件夹的直接子文件，拒绝子目录与路径穿越
- 缩略图通过 `GET /jy/image_thumb` 生成并缓存（EXIF 方向已校正）；目录浏览使用 `GET /jy/browse`，图片列表使用 `GET /jy/list_images`
- 图片修改时间变化时自动重新执行（`IS_CHANGED`）

---

## 3. JY 视频取帧参考（JYVideoFrames）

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

## 4. JY 扩图板（JYOutpaintPad）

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

## 5. 图像保存 JPG（ImageSaveJPG）

保存为 JPG，可按日期自动建立子文件夹，输出目录跟随 ComfyUI 配置。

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

## 安装

1. 将整个 `JYImageProcess` 文件夹放入 ComfyUI 的 `custom_nodes` 目录：

```
ComfyUI/custom_nodes/JYImageProcess/
├── __init__.py
├── web/
│   ├── jy_folder_picker.js
│   └── js/
│       ├── jy_video_frames.js
│       └── jy_image_loader.js
└── README.md
```

2. 重启 ComfyUI。

## 依赖

- ComfyUI（Python 3.10+）
- `numpy`、`Pillow`、`torch`（ComfyUI 环境自带）
- `PyAV`（`av`，视频取帧使用；ComfyUI 通常已自带）
- `ffmpeg`（可选，仅用于 HEVC/H.265 等不兼容编码的视频预览转码）
