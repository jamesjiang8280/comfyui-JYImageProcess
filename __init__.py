# -*- coding: utf-8 -*-
"""
JYMediaProcess
==============

ComfyUI 自定义节点集合（版本 0.1.2），包含：

1. JY 文件夹图片加载器（JYLoadImageFromFolder）
   - 选择文件夹后可多选图片，每选中一张输出一个 IMAGE
   - 直接读取原文件，不复制到 input 目录

2. JY 视频取帧参考（JYVideoFrames）
   - 载入视频、预览并截取任意长度窗口内最多 10 帧，输出 frame_1~frame_10
   - 迁移自「Qwen-Image-2.1 MLX 视频取帧参考」

3. JY 扩图板（JYOutpaintPad）
   - 为扩图（outpainting）准备画布，支持 smear / grey / mirror 三种填充
   - 可按目标尺寸或四边 margin 扩图，输出 IMAGE 与 MASK
   - 迁移自「Z-Image-Turbo MLX 扩图板」

4. Image Save JPG (with date folder)（ImageSaveJPG）
   - 始终使用 ComfyUI 服务器自身配置的输出目录
   - 默认保存为 JPG，可配置质量 / DPI / 优化
   - 支持按日期自动建立子文件夹

5. JY 图片按比例缩放（JYimageScaleByRatio）
   - 与 LayerUtility: ImageScaleByAspectRatio V2 功能一致
   - 支持按宽高比 / 自定义比例缩放、letterbox / crop / fill

6. JY 加载视频 / JY 加载视频 FFmpeg（JY_LoadVideo / JY_LoadVideoFFmpeg）
   - 从 ComfyUI-VideoHelperSuite 提取并本地化，上传与预览方式同「JY 视频取帧参考」
   - 前者 opencv 解码，后者 ffmpeg 解码并额外输出 alpha 蒙版
   - Video Info JY（Video_Info_JY）读取 video_info，输出源视频与实际载入参数

7. JY 音频区间裁剪（JYAudioCrop，见 jy_audio_nodes.py）
   - 接收 bass / drums / others / vocals 分轨，按统一时间区间裁剪
   - 分别输出四条裁剪后的分轨，以及去掉人声的伴奏（bass + drums + others）

作者：为本机 ComfyUI 工作流定制
"""

__version__ = "0.1.2"

import os
import re
import sys
import json
import math
import time
import ctypes
import asyncio
import hashlib
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlencode

import numpy as np
import torch
from PIL import Image, ImageFilter, ImageOps

import folder_paths


# ============================================================================
# 工具函数
# ============================================================================

_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".tif"}


def _load_image_rgb(file_path):
    """加载单张图片为 RGB 的 numpy 数组，值范围 0~1，shape (H, W, 3)。"""
    img = Image.open(file_path).convert("RGB")
    arr = np.array(img).astype(np.float32) / 255.0
    return arr


def _resolve_image_file(folder, name):
    """校验并返回 folder 目录下 name 对应的图片绝对路径。

    只允许所选文件夹的直接子文件，拒绝子目录与路径穿越。
    """
    folder = os.path.abspath(folder)
    if not name or os.path.basename(name) != name:
        raise RuntimeError("无效的图片文件名")
    path = os.path.abspath(os.path.join(folder, name))
    if os.path.dirname(path) != folder:
        raise RuntimeError("图片必须位于所选文件夹中")
    if os.path.splitext(name)[1].lower() not in _IMAGE_EXTENSIONS:
        raise RuntimeError("不是支持的图片格式")
    return path


def _make_thumb_bytes(path, size):
    """生成（并缓存）JPEG 缩略图字节。"""
    st = os.stat(path)
    key = hashlib.md5(
        f"{path}|{st.st_mtime_ns}|{st.st_size}|{size}".encode("utf-8")
    ).hexdigest()[:16]
    temp_dir = Path(folder_paths.get_temp_directory()) / "jy_image_thumbs"
    temp_dir.mkdir(parents=True, exist_ok=True)
    out = temp_dir / f"{key}.jpg"
    if out.is_file() and out.stat().st_size > 0:
        return out.read_bytes()
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGB")
        im.thumbnail((size, size), Image.LANCZOS)
        im.save(out, format="JPEG", quality=88)
    return out.read_bytes()


def _browse_roots():
    """本地文件浏览器的根入口：Windows 列出所有逻辑磁盘，其他系统为 /。"""
    if os.name == "nt":
        try:
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            drives = [f"{chr(65 + i)}:\\" for i in range(26) if mask & (1 << i)]
            if drives:
                return drives
        except Exception:
            pass
        return [
            f"{ch}:\\" for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            if os.path.isdir(f"{ch}:\\")
        ]
    return ["/"]


def _folder_tree(root, max_depth=4, max_dirs=500):
    """返回 root 及其子文件夹的树状结构（每层统计图片数量）。"""
    root = os.path.abspath(root)
    budget = [max_dirs]

    def walk(path, depth):
        node = {
            "name": os.path.basename(path.rstrip(os.sep)) or path,
            "path": path,
            "images": 0,
            "children": [],
        }
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError:
            return node

        for entry in entries:
            try:
                if entry.is_file() and os.path.splitext(entry.name)[1].lower() in _IMAGE_EXTENSIONS:
                    node["images"] += 1
            except OSError:
                continue

        if depth >= max_depth:
            return node

        for entry in sorted(entries, key=lambda e: e.name.lower()):
            try:
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
            except OSError:
                continue
            if budget[0] <= 0:
                break
            budget[0] -= 1
            node["children"].append(walk(entry.path, depth + 1))
        return node

    return walk(root, 0)


def _tensor_to_pil(image: torch.Tensor) -> Image.Image:
    """ComfyUI IMAGE tensor (B, H, W, C) -> PIL.Image（取第一张）。"""
    arr = image.detach().cpu().numpy()
    arr = np.clip(arr * 255.0, 0.0, 255.0).astype(np.uint8)
    if arr.ndim == 4:
        arr = arr[0]
    return Image.fromarray(arr, "RGBA" if arr.shape[-1] == 4 else "RGB")


def _pil_to_tensor(image: Image.Image) -> torch.Tensor:
    """PIL.Image -> ComfyUI IMAGE tensor (1, H, W, 3)，值范围 0~1。"""
    arr = np.asarray(image.convert("RGB")).astype(np.float32) / 255.0
    return torch.from_numpy(arr)[None, ...]


def _say(message: str) -> None:
    """统一日志输出。"""
    print("[JYImageProcess] " + message)


# ============================================================================
# 工具函数：视频取帧
# ============================================================================

VIDEO_MAX_FRAMES = 10
VIDEO_WINDOW_MAX = 36000.0
VIDEO_SINGLE_PASS_SPAN = 20.0


_VIDEO_EXTENSIONS = {
    ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".flv", ".ts", ".mts",
    ".m2ts", ".3gp", ".wmv", ".mpg", ".mpeg", ".ogv",
}

# 浏览器（Chromium）能直接播放的编码；其余需要转码成 H.264 预览
_BROWSER_SAFE_CODECS = {"h264", "vp8", "vp9", "av1"}


def _video_options():
    """ComfyUI input 目录中的视频文件（按扩展名识别，兼容 mkv/ts 等）。"""
    try:
        input_dir = folder_paths.get_input_directory()
        files = [
            f for f in os.listdir(input_dir)
            if os.path.isfile(os.path.join(input_dir, f))
            and os.path.splitext(f)[1].lower() in _VIDEO_EXTENSIONS
        ]
    except Exception:
        files = []
    return sorted(files) or [""]


def _video_codec(path):
    """返回 (codec_name, width, height)，失败返回 (None, 0, 0)。"""
    try:
        import av

        with av.open(str(path)) as container:
            if not container.streams.video:
                return None, 0, 0
            stream = container.streams.video[0]
            ctx = stream.codec_context
            return (ctx.name, ctx.width, ctx.height)
    except Exception:
        return None, 0, 0


def _find_ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for cand in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if os.path.isfile(cand):
            return cand
    return None


def _preview_proxy_path(src_path):
    """按源文件（路径+mtime+大小）生成稳定的预览缓存路径（放在 temp 根目录）。"""
    try:
        st = os.stat(src_path)
        key_src = f"{src_path}|{st.st_mtime_ns}|{st.st_size}"
    except OSError:
        key_src = str(src_path)
    key = hashlib.md5(key_src.encode("utf-8")).hexdigest()[:16]
    temp_dir = Path(folder_paths.get_temp_directory())
    temp_dir.mkdir(parents=True, exist_ok=True)
    return temp_dir / f"jy_preview_{key}.mp4"


def _ensure_preview_proxy(src_path, width, height):
    """把任意编码转成浏览器可播放的 H.264 MP4（带缓存）。"""
    out = _preview_proxy_path(src_path)
    try:
        if out.is_file() and out.stat().st_size > 0 and out.stat().st_mtime >= os.stat(src_path).st_mtime:
            return out
    except OSError:
        pass

    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg，无法为不兼容的视频生成预览（请安装 ffmpeg）")

    # 限制长边到 1280，宽高取偶数，避免 x264 报错
    if width and height:
        scale = min(1.0, 1280.0 / max(width, height))
        nw = max(2, int(round(width * scale)) // 2 * 2)
        nh = max(2, int(round(height * scale)) // 2 * 2)
    else:
        nw, nh = 1280, 720

    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        "-i", str(src_path),
        "-vf", f"scale={nw}:{nh}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=900)
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        msg = (proc.stderr or b"").decode("utf-8", "ignore")[-400:]
        raise RuntimeError(f"ffmpeg 转码预览失败：{msg or proc.returncode}")
    return out


def _view_url(filename, subfolder="", type_="input"):
    return "/view?" + urlencode({"filename": filename, "subfolder": subfolder, "type": type_})


def _as_str(value, default, name, allow_numbers=False):
    if isinstance(value, str):
        return value
    if value is None:
        return default
    if isinstance(value, bool):
        return default
    if allow_numbers and isinstance(value, (int, float)):
        return str(value)
    return default


def _as_int(value, default, lo, hi, name):
    try:
        iv = int(float(value))
    except (TypeError, ValueError):
        return default
    if iv < lo or iv > hi:
        iv = max(lo, min(hi, iv))
    return iv


def _parse_timestamps(raw, duration):
    out = []
    for token in str(raw or "").replace(";", ",").replace("\n", ",").split(","):
        token = token.strip()
        if not token:
            continue
        try:
            t = float(token)
        except ValueError:
            continue
        t = max(0.0, min(float(duration), t))
        # 与前端 parseTimestamps 一致：0.01s 内视为同一帧，保证输出数量与界面一致
        if not any(abs(t - x) < 0.01 for x in out):
            out.append(t)
    return out[:VIDEO_MAX_FRAMES]


def _auto_timestamps(duration):
    n = VIDEO_MAX_FRAMES
    step = float(duration) / n
    return [round(step * (i + 0.5), 3) for i in range(n)]


def _video_duration(path):
    """Best-effort container duration in seconds."""
    try:
        import av

        with av.open(str(path)) as container:
            stream = container.streams.video[0] if container.streams.video else None
            if stream is not None and stream.duration and stream.time_base:
                return float(stream.duration * stream.time_base)
            if container.duration:
                return float(container.duration) / 1_000_000.0
    except Exception:
        return None
    return None


def _nearest_frame(container, stream, target, time_base):
    try:
        container.seek(int(max(0.0, target - 1.0) * 1_000_000), backward=True)
    except Exception:
        pass
    best, best_delta = None, 1e9
    for frame in container.decode(stream):
        if frame.pts is None:
            continue
        t = float(frame.pts * time_base)
        delta = abs(t - target)
        if delta < best_delta:
            best, best_delta = frame, delta
        if t > target + 0.5:
            break
    return best


def _decode_frames(path, targets, max_size):
    """Nearest real frame per timestamp.

    短窗口一次解码；长窗口逐个 seek，避免解码整段。
    """
    try:
        import av
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("视频取帧需要 PyAV 依赖（pip install av）") from exc

    targets = sorted(set(targets))
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise RuntimeError(f"{path.name} 里没有视频流。")
        stream = container.streams.video[0]
        time_base = float(stream.time_base or 0.0) or 1.0 / 30.0
        best = {}

        if max(targets) - min(targets) <= VIDEO_SINGLE_PASS_SPAN:
            first = max(0.0, min(targets) - 0.75)
            try:
                container.seek(int(first * 1_000_000), backward=True)
            except Exception:
                pass
            deltas = {t: 1e9 for t in targets}
            last_target = max(targets)
            for frame in container.decode(stream):
                if frame.pts is None:
                    continue
                t = float(frame.pts * time_base)
                for target in targets:
                    delta = abs(t - target)
                    if delta < deltas[target]:
                        best[target], deltas[target] = frame, delta
                if t > last_target + 1.5:
                    break
        else:
            for target in targets:
                frame = _nearest_frame(container, stream, target, time_base)
                if frame is not None:
                    best[target] = frame

    images = {}
    for target, frame in best.items():
        if frame is None:
            continue
        image = frame.to_image().convert("RGB")
        if max_size and max(image.size) > max_size:
            scale = max_size / max(image.size)
            image = image.resize(
                (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                Image.Resampling.LANCZOS,
            )
        images[target] = image
    return images


# ============================================================================
# 节点：JYLoadImageFromFolder — 从任意文件夹多选图片
# ============================================================================

_MAX_SELECTED_IMAGES = 20


def _parse_selected_images(raw):
    """解析 images 控件：JSON 数组（前端写入）或逗号/换行分隔的文件名。"""
    raw = (raw or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip()]
    except Exception:
        pass
    return [t.strip() for t in re.split(r"[,\n]", raw) if t.strip()]


class JYLoadImageFromFolder:
    """从所选文件夹多选图片，每选中一张输出一个 IMAGE（不复制到 input 目录）。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "folder_path": ("STRING", {
                    "default": "",
                    "tooltip": "图片所在文件夹；点击节点内的「选择文件夹」按钮浏览选择",
                }),
                "images": ("STRING", {
                    "default": "[]",
                    "tooltip": "已选图片列表（JSON 数组，由节点缩略图多选写入）",
                }),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = tuple(["IMAGE"] * _MAX_SELECTED_IMAGES)
    RETURN_NAMES = tuple(f"image_{i}" for i in range(1, _MAX_SELECTED_IMAGES + 1))
    FUNCTION = "load"
    CATEGORY = "JYImageProcess/图像"
    DESCRIPTION = "从所选文件夹多选图片，每选中一张输出一个 IMAGE（最多 20）"

    def load(self, folder_path, images, prompt=None, extra_pnginfo=None):
        folder = (folder_path or "").strip()
        if not folder or not os.path.isdir(folder):
            raise RuntimeError("[JYLoadImageFromFolder] 请选择一个有效的图片文件夹。")
        names = _parse_selected_images(images)
        if not names:
            raise RuntimeError("[JYLoadImageFromFolder] 请先在节点缩略图中选择至少一张图片。")

        tensors = []
        for name in names[:_MAX_SELECTED_IMAGES]:
            path = _resolve_image_file(folder, name)
            if not os.path.isfile(path):
                raise RuntimeError(f"[JYLoadImageFromFolder] 图片不存在：{path}")
            img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
            tensors.append(_pil_to_tensor(img))
        return tuple(tensors)

    @classmethod
    def IS_CHANGED(cls, folder_path, images):
        folder = (folder_path or "").strip()
        names = _parse_selected_images(images)
        if not names:
            return float("NaN")
        stamp = 0
        try:
            for name in names:
                stamp = max(stamp, os.stat(_resolve_image_file(folder, name)).st_mtime_ns)
        except Exception:
            return float("NaN")
        return float(stamp)

    @classmethod
    def VALIDATE_INPUTS(cls, folder_path, images):
        folder = (folder_path or "").strip()
        if not folder or not os.path.isdir(folder):
            return "请选择一个有效的图片文件夹。"
        names = _parse_selected_images(images)
        if not names:
            return "请先在节点缩略图中选择图片。"
        for name in names[:_MAX_SELECTED_IMAGES]:
            if not os.path.isfile(_resolve_image_file(folder, name)):
                return f"图片不存在：{name}"
        return True


# ============================================================================
# 节点：JYVideoFrames — 视频取帧参考（迁移自 Qwen-Image-2.1 MLX 视频取帧参考）
# ============================================================================

class JYVideoFrames:
    """从可配置的视频窗口里取最多 10 帧，作为 IMAGE 参考输入。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "video": (_video_options(), {
                    "tooltip": "放在 ComfyUI input 目录的视频；节点内可直接预览、上传并抓帧",
                }),
                "start_time": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 36000.0, "step": 0.1,
                    "tooltip": "选取窗口的起点（秒）",
                }),
                "duration": ("FLOAT", {
                    "default": 10.0, "min": 1.0, "max": 36000.0, "step": 0.1,
                    "tooltip": "窗口长度（秒），上限由视频时长决定",
                }),
                "timestamps": ("STRING", {
                    "default": "", "multiline": False,
                    "tooltip": "窗口内的相对时间点（秒，逗号分隔，最多 10 个）；在节点预览里抓帧会自动写入",
                }),
            },
            "optional": {
                "max_size": ("INT", {
                    "default": 1280, "min": 0, "max": 4096, "step": 64,
                    "tooltip": "输出帧长边像素上限；0=保持原尺寸",
                }),
            },
        }

    RETURN_TYPES = tuple(["IMAGE"] * VIDEO_MAX_FRAMES)
    RETURN_NAMES = tuple(f"frame_{i}" for i in range(1, VIDEO_MAX_FRAMES + 1))
    FUNCTION = "extract"
    CATEGORY = "JYImageProcess/图像"

    def extract(self, video, start_time=0.0, duration=10.0, timestamps="", max_size=1280):
        name = _as_str(video, "", "video").strip()
        if not name:
            raise RuntimeError("没有选择视频：把视频放进 ComfyUI 的 input 目录，或点节点上的上传按钮。")
        path = Path(folder_paths.get_annotated_filepath(name))
        if not path.is_file():
            raise RuntimeError(f"视频不存在：{path}")

        start = max(0.0, float(start_time))
        window = max(1.0, min(VIDEO_WINDOW_MAX, float(duration)))
        video_length = _video_duration(path)
        if video_length and video_length > 0:
            start = min(start, max(0.0, video_length - 0.1))
            window = max(0.1, min(window, max(0.1, video_length - start)))
        max_size = _as_int(max_size, 1280, 0, 4096, "max_size")

        offsets = _parse_timestamps(timestamps, window)
        if not offsets:
            offsets = _auto_timestamps(window)
            _say(
                f"视频取帧：没有指定时间点，已在 {start:.1f}s~{start + window:.1f}s "
                f"内均匀取 {len(offsets)} 帧"
            )
        targets = [round(start + offset, 3) for offset in offsets]

        _say(
            f"视频取帧：{path.name} | 窗口 {start:.2f}s~{start + window:.2f}s | "
            f"{len(offsets)} 帧 ({', '.join(f'{t:.2f}s' for t in targets)})"
        )
        images = _decode_frames(path, targets, max_size)

        missing = [t for t in targets if t not in images]
        if missing:
            _say(f"警告：有 {len(missing)} 个时间点没有解出画面（超出视频时长或解码失败）")

        black = Image.new("RGB", (64, 64), (0, 0, 0))
        tensors = [_pil_to_tensor(images.get(target, black)) for target in targets]
        # 只返回实际抓取的帧数（≤10），前端据此只显示对应数量的 frame_N 输出
        return tuple(tensors)


# ============================================================================
# 节点：JYOutpaintPad — 扩图板（迁移自 Z-Image-Turbo MLX 扩图板）
# ============================================================================

class JYOutpaintPad:
    """Pad a canvas for outpainting with a *continuation* fill instead of flat grey.

    两种确定画布尺寸的方式：

    * ``target_width`` / ``target_height``（都 > 0）：源图按比例缩放到该框内并居中，
      剩余区域填充，输出固定为该尺寸。
    * 否则使用四边 margin，并把结果向上取整到 32 的倍数。

    纯灰底对模型来说是弱提示（Z-Image 会原样复制），因此默认填充会把
    边缘像素 smear 到新区域，携带原图的颜色与渐变，让扩图看起来更自然。
    """

    CATEGORY = "JYImageProcess/图像"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE",),
                "target_width": ("INT", {"default": 0, "min": 0, "max": 2048, "step": 32,
                                         "tooltip": ">0 且 target_height 也 >0 时，输出固定为该尺寸"}),
                "target_height": ("INT", {"default": 0, "min": 0, "max": 2048, "step": 32}),
                "left": ("INT", {"default": 0, "min": 0, "max": 2048, "step": 8}),
                "top": ("INT", {"default": 256, "min": 0, "max": 2048, "step": 8}),
                "right": ("INT", {"default": 0, "min": 0, "max": 2048, "step": 8}),
                "bottom": ("INT", {"default": 0, "min": 0, "max": 2048, "step": 8}),
                "mode": (["smear", "grey", "mirror"], {
                    "default": "smear",
                    "tooltip": "smear=拉伸边缘并模糊（推荐）；grey=ComfyUI 原版灰底；mirror=镜像",
                }),
                "blur": ("INT", {"default": 40, "min": 0, "max": 200, "step": 4}),
                "feathering": ("INT", {"default": 48, "min": 0, "max": 256, "step": 4}),
            },
        }

    RETURN_TYPES = ("IMAGE", "MASK")
    RETURN_NAMES = ("image", "mask")
    FUNCTION = "pad"

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _fill(canvas: Image.Image, box, mode: str, blur: int, pil: Image.Image,
              src_box) -> None:
        """Fill ``box`` (l, t, r, b in canvas space) from the source image."""
        l, t, r, b = box
        if r <= l or b <= t:
            return
        x0, y0, x1, y1 = src_box
        w, h = x1 - x0, y1 - y0

        if mode == "mirror":
            # reflect the source edge into the empty band
            if b <= y0 or t >= y1:            # horizontal band above/below
                band = pil.crop((x0, y0, x1, min(y0 + 4, y1)))
                tile = band.transpose(Image.FLIP_TOP_BOTTOM).resize((r - l, b - t))
            else:                              # vertical band left/right
                band = pil.crop((x0, y0, min(x0 + 4, x1), y1))
                tile = band.transpose(Image.FLIP_LEFT_RIGHT).resize((r - l, b - t))
            canvas.paste(tile, (l, t))
            return

        # smear: stretch the nearest 8px strip over the band
        if b <= y0:                            # above
            strip = pil.crop((x0, y0, x1, min(y0 + 8, y1)))
        elif t >= y1:                          # below
            strip = pil.crop((x0, max(y1 - 8, y0), x1, y1))
        elif r <= x0:                          # left
            strip = pil.crop((x0, y0, min(x0 + 8, x1), y1))
        else:                                  # right
            strip = pil.crop((max(x1 - 8, x0), y0, x1, y1))
        tile = strip.resize((r - l, b - t))
        if blur > 0:
            tile = tile.filter(ImageFilter.GaussianBlur(blur))
        canvas.paste(tile, (l, t))

    def pad(self, image, target_width=0, target_height=0, left=0, top=256, right=0,
            bottom=0, mode="smear", blur=40, feathering=48):
        pil = _tensor_to_pil(image)
        w, h = pil.size
        left, top, right, bottom = (max(0, int(v)) for v in (left, top, right, bottom))
        tw_th = (int(target_width), int(target_height))

        if tw_th[0] > 0 and tw_th[1] > 0:
            tw = max(32, (tw_th[0] // 32) * 32)
            th = max(32, (tw_th[1] // 32) * 32)
            # contain: scale the source so it fits, keep its aspect
            scale = min(tw / w, th / h, 1.0) if (w > tw or h > th) else min(tw / w, th / h)
            nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
            nw, nh = min(nw, tw), min(nh, th)
            placed = pil.resize((nw, nh), Image.LANCZOS)
            left, top = (tw - nw) // 2, (th - nh) // 2
            right, bottom = tw - nw - left, th - nh - top
        else:
            tw, th = w + left + right, h + top + bottom
            pad_w, pad_h = (-tw) % 32, (-th) % 32
            left += pad_w // 2
            right += pad_w - pad_w // 2
            top += pad_h // 2
            bottom += pad_h - pad_h // 2
            tw, th = w + left + right, h + top + bottom
            placed = pil

        canvas = Image.new("RGB", (tw, th), (128, 128, 128))
        canvas.paste(placed, (left, top))
        pw, ph = placed.size
        src_box = (0, 0, pw, ph)

        if mode != "grey":
            for box in ((0, 0, tw, top), (0, top + ph, tw, th),
                        (0, top, left, top + ph), (left + pw, top, tw, top + ph)):
                self._fill(canvas, box, mode, blur, placed, src_box)

        m = torch.ones((th, tw), dtype=torch.float32)
        m[top:top + ph, left:left + pw] = 0.0
        if feathering > 0:
            k = feathering * 2 + 1
            m = torch.nn.functional.avg_pool2d(
                torch.nn.functional.pad(m[None, None], (feathering,) * 4, mode="replicate"),
                kernel_size=k, stride=1,
            )[0, 0]
        _say(f"扩图板：{w}x{h} -> {tw}x{th}"
             f"（内容 {pw}x{ph} @ {left},{top}，{mode}，blur={blur}，feather={feathering}）")
        return (_pil_to_tensor(canvas), m)


# ============================================================================
# 节点：Image Save JPG (with date folder)
# ============================================================================

def _next_counter(directory, prefix, delimiter, ext):
    """扫描目录，返回下一个可用序号。"""
    pattern = re.compile(
        r"^" + re.escape(prefix) + re.escape(delimiter) + r"(\d+)\." + re.escape(ext) + r"$"
    )
    numbers = []
    try:
        for name in os.listdir(directory):
            m = pattern.match(name)
            if m:
                numbers.append(int(m.group(1)))
    except FileNotFoundError:
        return 1
    return (max(numbers) + 1) if numbers else 1


def _build_exif(prompt, extra_pnginfo):
    """把工作流 / 提示词写进 JPEG 的 EXIF ImageDescription（不依赖额外库）。"""
    exif = Image.Exif()
    meta = {}
    if prompt is not None:
        meta["prompt"] = prompt
    if extra_pnginfo is not None:
        meta["workflow"] = {
            k: (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
            for k, v in extra_pnginfo.items()
        }
    exif[0x010E] = json.dumps(meta, ensure_ascii=False)
    return exif


class ImageSaveJPG:
    def __init__(self):
        self.output_dir = folder_paths.get_output_directory()
        self.type = "output"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE", {"tooltip": "需要保存的图像（可一个批次多张）。"}),
                "filename_prefix": ("STRING", {
                    "default": "qwen21",
                    "tooltip": "文件名前缀，最终文件名为 前缀_序号.jpg。",
                }),
                "date_folder": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "开启时保存在日期子文件夹中；关闭时直接保存在输出目录根目录。",
                }),
                "date_format": ("STRING", {
                    "default": "%Y-%m-%d",
                    "tooltip": "日期子文件夹格式（strftime），例如 %Y-%m-%d。",
                }),
                "quality": ("INT", {
                    "default": 95, "min": 1, "max": 100, "step": 1,
                    "tooltip": "JPEG 质量，1-100，越大越好。",
                }),
                "dpi": ("INT", {
                    "default": 300, "min": 1, "max": 2400, "step": 1,
                    "tooltip": "写入的 DPI 信息。",
                }),
                "optimize": (["true", "false"], {
                    "default": "true",
                    "tooltip": "是否让 PIL 优化 JPEG（文件更小，保存略慢）。",
                }),
                "number_padding": ("INT", {
                    "default": 4, "min": 1, "max": 9, "step": 1,
                    "tooltip": "序号位数，例如 4 -> qwen21_0001.jpg。",
                }),
                "overwrite": (["false", "true"], {
                    "default": "false",
                    "tooltip": "false=自动递增序号；true=固定使用 前缀.jpg，重复运行会覆盖。",
                }),
                "embed_workflow": (["true", "false"], {
                    "default": "true",
                    "tooltip": "是否把工作流 / 提示词写入 JPEG 的 EXIF 信息。",
                }),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("images",)
    FUNCTION = "save_jpg"
    OUTPUT_NODE = True
    CATEGORY = "image"
    DESCRIPTION = "保存为 JPG，可按日期自动建立子文件夹，输出目录跟随 ComfyUI 配置。"

    def save_jpg(self, images, filename_prefix="qwen21", date_folder=True,
                 date_format="%Y-%m-%d", quality=95, dpi=300, optimize="true",
                 number_padding=4, overwrite="false", embed_workflow="true",
                 prompt=None, extra_pnginfo=None):

        if images is None or len(images) == 0:
            raise RuntimeError("[Image Save JPG] 输入图像为空，没有可保存的内容。")

        output_dir = folder_paths.get_output_directory()

        if date_folder:
            try:
                sub = time.strftime(date_format)
            except Exception:
                raise RuntimeError("[Image Save JPG] 日期格式无效: %r" % date_format)
            save_dir = os.path.join(output_dir, sub)
        else:
            sub = ""
            save_dir = output_dir

        try:
            os.makedirs(save_dir, exist_ok=True)
        except Exception as e:
            raise RuntimeError("[Image Save JPG] 无法创建输出目录 %s: %s" % (save_dir, e))

        delimiter = "_"
        ext = "jpg"
        do_optimize = (optimize == "true")
        counter = _next_counter(save_dir, filename_prefix, delimiter, ext)
        saved_texts = []
        for batch_number, image in enumerate(images):
            arr = 255.0 * image.cpu().numpy()
            img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
            if img.mode != "RGB":
                img = img.convert("RGB")

            if overwrite == "true":
                file_name = "%s.%s" % (filename_prefix, ext)
            else:
                file_name = "%s%s%0*d.%s" % (
                    filename_prefix, delimiter, int(number_padding), counter, ext
                )

            full_path = os.path.join(save_dir, file_name)
            kwargs = dict(
                format="JPEG",
                quality=int(quality),
                optimize=do_optimize,
                dpi=(int(dpi), int(dpi)),
            )
            if embed_workflow == "true":
                try:
                    kwargs["exif"] = _build_exif(prompt, extra_pnginfo)
                except Exception:
                    pass

            try:
                img.save(full_path, **kwargs)
            except Exception as e:
                raise RuntimeError(
                    "[Image Save JPG] 保存失败: %s，原因: %s" % (full_path, e)
                )

            saved_texts.append("%s保存成功\n保存位置：%s" % (file_name, full_path))

            if overwrite != "true":
                counter += 1

        return {"ui": {"text": saved_texts}, "result": (images,)}


# ============================================================================
# 节点：ImageScaleByRatio（与 LayerUtility: ImageScaleByAspectRatio V2 功能一致）
# ============================================================================

def _scale_tensor_to_pil(t_image: torch.Tensor) -> Image.Image:
    if t_image.dtype != torch.float32:
        t_image = t_image.float()
    return Image.fromarray(
        np.clip(255.0 * t_image.cpu().numpy().squeeze(), 0, 255).astype(np.uint8)
    )


def _scale_pil_to_tensor(image: Image.Image) -> torch.Tensor:
    return torch.from_numpy(np.array(image).astype(np.float32) / 255.0).unsqueeze(0)


def _scale_image_to_mask(image: Image.Image) -> torch.Tensor:
    if image.mode != "L":
        image = image.convert("RGB").split()[0]
    return torch.from_numpy(np.array(image).astype(np.float32) / 255.0).unsqueeze(0)


def _scale_valid_mask(tensor: torch.Tensor) -> bool:
    return not bool(torch.all(tensor == 0).item())


def _scale_round_up(number: int, multiple: int) -> int:
    remainder = number % multiple
    if remainder == 0:
        return number
    return ((number + multiple - 1) // multiple) * multiple


def _scale_fit_resize(image, target_width, target_height, fit, sampler, background_color="#000000"):
    image = image.convert("RGB")
    orig_width, orig_height = image.size
    if fit == "letterbox":
        if orig_width / orig_height > target_width / target_height:
            fit_width = target_width
            fit_height = int(target_width / orig_width * orig_height)
        else:
            fit_height = target_height
            fit_width = int(target_height / orig_height * orig_width)
        fit_image = image.resize((fit_width, fit_height), sampler)
        ret_image = Image.new("RGB", (target_width, target_height), color=background_color)
        ret_image.paste(
            fit_image,
            ((target_width - fit_width) // 2, (target_height - fit_height) // 2),
        )
    elif fit == "crop":
        if orig_width / orig_height > target_width / target_height:
            fit_width = int(orig_height * target_width / target_height)
            fit_image = image.crop((
                (orig_width - fit_width) // 2, 0,
                (orig_width - fit_width) // 2 + fit_width, orig_height,
            ))
        else:
            fit_height = int(orig_width * target_height / target_width)
            fit_image = image.crop((
                0, (orig_height - fit_height) // 2,
                orig_width, (orig_height - fit_height) // 2 + fit_height,
            ))
        ret_image = fit_image.resize((target_width, target_height), sampler)
    else:
        ret_image = image.resize((target_width, target_height), sampler)
    return ret_image


class JYImageScaleByRatio:
    """按指定宽高比缩放图像，支持 letterbox / crop / fill 与按边/总像素定尺寸。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "aspect_ratio": (
                    ["original", "custom", "1:1", "3:2", "4:3", "16:9", "2:3", "3:4", "9:16"],),
                "proportional_width": ("INT", {"default": 1, "min": 1, "max": 1e8, "step": 1}),
                "proportional_height": ("INT", {"default": 1, "min": 1, "max": 1e8, "step": 1}),
                "fit": (["letterbox", "crop", "fill"],),
                "method": (
                    ["lanczos", "bicubic", "hamming", "bilinear", "box", "nearest"],),
                "round_to_multiple": (
                    ["8", "16", "32", "64", "128", "256", "512", "None"],),
                "scale_to_side": (
                    ["None", "longest", "shortest", "width", "height",
                     "total_pixel(kilo pixel)"],),
                "scale_to_length": ("INT", {"default": 1024, "min": 4, "max": 1e8, "step": 1}),
                "background_color": ("STRING", {"default": "#000000"}),
            },
            "optional": {
                "image": ("IMAGE",),
                "mask": ("MASK",),
            },
        }

    RETURN_TYPES = ("IMAGE", "MASK", "BOX", "INT", "INT")
    RETURN_NAMES = ("image", "mask", "original_size", "width", "height")
    FUNCTION = "image_scale_by_aspect_ratio"
    CATEGORY = "JYImageProcess/图像"

    def image_scale_by_aspect_ratio(self, aspect_ratio, proportional_width, proportional_height,
                                    fit, method, round_to_multiple, scale_to_side,
                                    scale_to_length, background_color, image=None, mask=None):
        orig_images = []
        orig_masks = []
        orig_width = 0
        orig_height = 0
        if image is not None:
            for i in image:
                orig_images.append(torch.unsqueeze(i, 0))
            orig_width, orig_height = _scale_tensor_to_pil(orig_images[0]).size
        if mask is not None:
            if mask.dim() == 2:
                mask = torch.unsqueeze(mask, 0)
            for m in mask:
                m = torch.unsqueeze(m, 0)
                if not _scale_valid_mask(m) and m.shape == torch.Size([1, 64, 64]):
                    continue
                orig_masks.append(m)
            if orig_masks:
                _width, _height = _scale_tensor_to_pil(orig_masks[0]).size
                if (orig_width > 0 and orig_width != _width) or (orig_height > 0 and orig_height != _height):
                    return (None, None, None, 0, 0)
                if orig_width + orig_height == 0:
                    orig_width, orig_height = _width, _height
        if orig_width + orig_height == 0:
            return (None, None, None, 0, 0)

        if aspect_ratio == "original":
            ratio = orig_width / orig_height
        elif aspect_ratio == "custom":
            ratio = proportional_width / proportional_height
        else:
            s = aspect_ratio.split(":")
            ratio = int(s[0]) / int(s[1])

        if ratio > 1:
            if scale_to_side == "longest":
                target_width = scale_to_length
                target_height = int(target_width / ratio)
            elif scale_to_side == "shortest":
                target_height = scale_to_length
                target_width = int(target_height * ratio)
            elif scale_to_side == "width":
                target_width = scale_to_length
                target_height = int(target_width / ratio)
            elif scale_to_side == "height":
                target_height = scale_to_length
                target_width = int(target_height * ratio)
            elif scale_to_side == "total_pixel(kilo pixel)":
                target_width = math.sqrt(ratio * scale_to_length * 1000)
                target_height = target_width / ratio
                target_width = int(target_width)
                target_height = int(target_height)
            else:
                target_width = orig_width
                target_height = int(target_width / ratio)
        else:
            if scale_to_side == "longest":
                target_height = scale_to_length
                target_width = int(target_height * ratio)
            elif scale_to_side == "shortest":
                target_width = scale_to_length
                target_height = int(target_width / ratio)
            elif scale_to_side == "width":
                target_width = scale_to_length
                target_height = int(target_width / ratio)
            elif scale_to_side == "height":
                target_height = scale_to_length
                target_width = int(target_height * ratio)
            elif scale_to_side == "total_pixel(kilo pixel)":
                target_width = math.sqrt(ratio * scale_to_length * 1000)
                target_height = target_width / ratio
                target_width = int(target_width)
                target_height = int(target_height)
            else:
                target_height = orig_height
                target_width = int(target_height * ratio)

        if round_to_multiple != "None":
            multiple = int(round_to_multiple)
            target_width = _scale_round_up(target_width, multiple)
            target_height = _scale_round_up(target_height, multiple)

        resize_sampler = Image.LANCZOS
        if method == "bicubic":
            resize_sampler = Image.BICUBIC
        elif method == "hamming":
            resize_sampler = Image.HAMMING
        elif method == "bilinear":
            resize_sampler = Image.BILINEAR
        elif method == "box":
            resize_sampler = Image.BOX
        elif method == "nearest":
            resize_sampler = Image.NEAREST

        ret_images = []
        ret_masks = []
        if orig_images:
            for i in orig_images:
                _image = _scale_tensor_to_pil(i).convert("RGB")
                _image = _scale_fit_resize(
                    _image, target_width, target_height, fit, resize_sampler, background_color
                )
                ret_images.append(_scale_pil_to_tensor(_image))
        if orig_masks:
            for m in orig_masks:
                _mask = _scale_tensor_to_pil(m).convert("L")
                _mask = _scale_fit_resize(
                    _mask, target_width, target_height, fit, resize_sampler
                ).convert("L")
                ret_masks.append(_scale_image_to_mask(_mask))

        if ret_images and ret_masks:
            return (torch.cat(ret_images, dim=0), torch.cat(ret_masks, dim=0),
                    [orig_width, orig_height], target_width, target_height)
        if ret_images:
            return (torch.cat(ret_images, dim=0), None,
                    [orig_width, orig_height], target_width, target_height)
        if ret_masks:
            return (None, torch.cat(ret_masks, dim=0),
                    [orig_width, orig_height], target_width, target_height)
        return (None, None, None, 0, 0)


# ============================================================================
# HTTP 接口：视频预览代理
# ============================================================================

try:
    from server import PromptServer as _PromptServer
    _PROMPT_SERVER = getattr(_PromptServer, "instance", None)
except Exception:  # 非 ComfyUI 环境（例如单独测试）时不注册路由
    _PROMPT_SERVER = None


if _PROMPT_SERVER is not None:

    @_PROMPT_SERVER.routes.get("/jy/video_proxy")
    async def _jy_video_proxy(request):
        """返回浏览器可播放的视频 URL；HEVC 等不兼容编码会自动转码成 H.264 预览。"""
        from aiohttp import web

        name = (request.query.get("filename") or "").strip()
        if not name:
            return web.json_response({"error": "缺少 filename 参数"}, status=400)

        try:
            src = Path(folder_paths.get_annotated_filepath(name))
        except Exception as exc:
            return web.json_response({"error": f"无法解析视频路径：{exc}"}, status=400)

        if not src.is_file():
            return web.json_response({"error": f"视频不存在：{src}"}, status=404)

        subfolder, filename = "", name
        if "/" in name:
            subfolder, filename = name.rsplit("/", 1)

        codec, width, height = await asyncio.to_thread(_video_codec, src)
        if codec is None:
            return web.json_response(
                {"error": "无法解析视频（不是有效的视频文件或编码不受支持）", "codec": None},
                status=415,
            )

        ext = src.suffix.lower()
        safe = (
            (codec == "h264" and ext in (".mp4", ".m4v", ".mov"))
            or (codec in ("vp8", "vp9") and ext in (".webm", ".mp4"))
            or (codec == "av1" and ext in (".mp4", ".webm"))
        )
        if safe:
            return web.json_response({
                "url": _view_url(filename, subfolder, "input"),
                "codec": codec,
                "transcoded": False,
            })

        try:
            proxy = await asyncio.to_thread(_ensure_preview_proxy, src, width, height)
        except Exception as exc:
            return web.json_response(
                {"error": f"预览转码失败：{exc}", "codec": codec}, status=500
            )

        return web.json_response({
            "url": _view_url(proxy.name, "", "temp"),
            "codec": codec,
            "transcoded": True,
        })

    @_PROMPT_SERVER.routes.get("/jy/video_list")
    async def _jy_video_list(request):
        """返回 input 目录中的视频列表，供前端「刷新」按钮更新下拉框。"""
        from aiohttp import web

        return web.json_response({"videos": [v for v in _video_options() if v]})


    @_PROMPT_SERVER.routes.get("/jy/browse")
    async def _jy_browse(request):
        """浏览服务器本地目录（含磁盘/根目录入口），供前端内置文件浏览器使用。"""
        from aiohttp import web

        home = os.path.expanduser("~")
        path = (request.query.get("path") or "").strip() or home
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            path = home
        dirs = []
        try:
            for name in sorted(os.listdir(path), key=str.lower):
                full = os.path.join(path, name)
                if os.path.isdir(full) and not name.startswith("."):
                    dirs.append(name)
        except OSError:
            pass
        if os.name == "nt":
            roots = _browse_roots()
        else:
            roots = ["/"]
        parent = os.path.dirname(path)
        return web.json_response({
            "path": path,
            "parent": parent if parent != path else None,
            "dirs": dirs,
            "roots": roots,
            "home": home,
        })

    @_PROMPT_SERVER.routes.get("/jy/folder_tree")
    async def _jy_folder_tree(request):
        """返回所选文件夹及其子文件夹结构（含每层图片数量）。"""
        from aiohttp import web

        folder = (request.query.get("folder") or "").strip()
        if not folder or not os.path.isdir(folder):
            return web.json_response({"error": "文件夹不存在"}, status=400)
        tree = await asyncio.to_thread(_folder_tree, folder)
        return web.json_response({"root": tree})

    @_PROMPT_SERVER.routes.get("/jy/list_images")
    async def _jy_list_images(request):
        """列出所选文件夹中的图片（仅图片文件，不含子目录）。"""
        from aiohttp import web

        folder = (request.query.get("folder") or "").strip()
        if not folder or not os.path.isdir(folder):
            return web.json_response({"error": "文件夹不存在", "images": []}, status=400)

        images = []
        try:
            for name in sorted(os.listdir(folder), key=str.lower):
                full = os.path.join(folder, name)
                if not os.path.isfile(full):
                    continue
                if os.path.splitext(name)[1].lower() not in _IMAGE_EXTENSIONS:
                    continue
                try:
                    with Image.open(full) as im:
                        width, height = im.size
                except Exception:
                    continue
                images.append({
                    "name": name,
                    "width": width,
                    "height": height,
                    "thumb": "/jy/image_thumb?" + urlencode({
                        "folder": folder, "name": name, "size": 256,
                    }),
                })
        except OSError as exc:
            return web.json_response({"error": str(exc), "images": []}, status=500)

        return web.json_response({"folder": folder, "images": images})

    @_PROMPT_SERVER.routes.get("/jy/image_thumb")
    async def _jy_image_thumb(request):
        """返回指定图片的 JPEG 缩略图（用于节点内预览）。"""
        from aiohttp import web

        folder = (request.query.get("folder") or "").strip()
        name = (request.query.get("name") or "").strip()
        try:
            size = int(request.query.get("size") or 256)
        except ValueError:
            size = 256
        size = max(64, min(size, 1024))

        try:
            path = _resolve_image_file(folder, name)
            if not os.path.isfile(path):
                raise RuntimeError("图片不存在")
            data = await asyncio.to_thread(_make_thumb_bytes, path, size)
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=404)

        return web.Response(
            body=data,
            content_type="image/jpeg",
            headers={"Cache-Control": "max-age=3600"},
        )


# ============================================================================
# 节点注册
# ============================================================================

NODE_CLASS_MAPPINGS = {
    "JYLoadImageFromFolder": JYLoadImageFromFolder,
    "JYVideoFrames": JYVideoFrames,
    "JYOutpaintPad": JYOutpaintPad,
    "ImageSaveJPG": ImageSaveJPG,
    "JYimageScaleByRatio": JYImageScaleByRatio,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "JYLoadImageFromFolder": "JY 文件夹图片加载器",
    "JYVideoFrames": "JY 视频取帧参考",
    "JYOutpaintPad": "JY 扩图板",
    "ImageSaveJPG": "图像保存 JPG",
    "JYimageScaleByRatio": "JY 图片按比例缩放",
}

# ----------------------------------------------------------------------------
# 视频加载节点放在独立模块里，用显式加载而不是相对导入：
# 不同 ComfyUI 版本给自定义节点包的 __package__ 不一致，相对导入可能失效。
# ----------------------------------------------------------------------------

def _register_video_nodes():
    import importlib.util as _ilu

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jy_video_nodes.py")
    if not os.path.isfile(path):
        _say("未找到 jy_video_nodes.py，跳过视频加载节点注册")
        return
    spec = _ilu.spec_from_file_location("jyimageprocess_video_nodes", path)
    module = _ilu.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    NODE_CLASS_MAPPINGS.update(module.JY_VIDEO_NODE_CLASSES)
    NODE_DISPLAY_NAME_MAPPINGS.update(module.JY_VIDEO_NODE_DISPLAY_NAMES)


try:
    _register_video_nodes()
except Exception as exc:  # 视频节点失败不影响其余节点
    _say(f"视频加载节点注册失败：{exc}")


def _register_audio_nodes():
    """音频节点同样放在独立模块里，理由同上。"""
    import importlib.util as _ilu

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jy_audio_nodes.py")
    if not os.path.isfile(path):
        _say("未找到 jy_audio_nodes.py，跳过音频节点注册")
        return
    spec = _ilu.spec_from_file_location("jyimageprocess_audio_nodes", path)
    module = _ilu.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    NODE_CLASS_MAPPINGS.update(module.JY_AUDIO_NODE_CLASSES)
    NODE_DISPLAY_NAME_MAPPINGS.update(module.JY_AUDIO_NODE_DISPLAY_NAMES)


try:
    _register_audio_nodes()
except Exception as exc:  # 音频节点失败不影响其余节点
    _say(f"音频节点注册失败：{exc}")


__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]

# 前端目录，用于加载目录选择器 JavaScript
WEB_DIRECTORY = os.path.join(os.path.dirname(__file__), "web")
