# JYImageProcess — ComfyUI 自定义节点集合

本仓库包含以下 ComfyUI 节点（分类：`JYImageProcess/图像` 与 `image`）：

| 节点 | 注册 ID | 分类 |
|---|---|---|
| JY 文件夹图片加载器 | `JYLoadImageFromFolder` | `JYImageProcess/图像` |
| JY 视频取帧参考 | `JYVideoFrames` | `JYImageProcess/图像` |
| JY 扩图板 | `JYOutpaintPad` | `JYImageProcess/图像` |
| 图像保存 JPG | `ImageSaveJPG` | `image` |
| JY 图片按比例缩放 | `JYimageScaleByRatio` | `JYImageProcess/图像` |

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

## 安装

1. 将整个文件夹放入 ComfyUI 的 `custom_nodes` 目录：

```
ComfyUI/custom_nodes/comfyui-JYImageProcess/
├── __init__.py
├── web/
│   └── js/
│       ├── jy_video_frames.js
│       ├── jy_image_loader.js
│       └── jy_image_save.js
└── README.md
```

2. 重启 ComfyUI。

## 依赖

- ComfyUI（Python 3.10+）
- `numpy`、`Pillow`、`torch`（ComfyUI 环境自带）
- `PyAV`（`av`，视频取帧使用；ComfyUI 通常已自带）
- `ffmpeg`（可选，仅用于 HEVC/H.265 等不兼容编码的视频预览转码）
