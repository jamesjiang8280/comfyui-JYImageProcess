# -*- coding: utf-8 -*-
"""
JY 视频加载节点（从 ComfyUI-VideoHelperSuite 提取并本地化）
==========================================================

包含三个节点：

1. JY_LoadVideo           —— 对应 VHS_LoadVideo，opencv 解码任意视频为 IMAGE 帧序列
2. JY_LoadVideoFFmpeg     —— 对应 VHS_LoadVideoFFmpeg，ffmpeg 解码，额外输出 MASK（alpha）
3. Video_Info_JY          —— 对应 VHS_VideoInfo，把 VHS_VIDEOINFO 拆成 10 个数值输出

与 VHS 版本的差异仅在「视频来源」这一层：
  - video 控件改为「ComfyUI input 目录中的视频列表」，与「JY 视频取帧参考」一致
  - 上传按钮、列表刷新、内嵌播放器由 web/js/jy_load_video.js 提供
    （走 /upload/image + /jy/video_list + /jy/video_proxy，支持 HEVC 等自动转码预览）
  - 去掉 meta_batch（依赖 VHS 的批次管理器）与 vae 参数（LATENT 输出），
    其余解码 / 缩放 / 抽帧 / 音频逻辑与原实现保持一致

解码与元信息代码移植自 ComfyUI-VideoHelperSuite（作者 Kosinkadink 等，GPL-3.0），
仅在本机个人使用。
"""

import os
import re
import time
import math
import shutil
import asyncio
import subprocess
import itertools
from pathlib import Path
from collections.abc import Mapping

import numpy as np
import torch
import cv2
from PIL import Image

import folder_paths
from comfy.utils import common_upscale, ProgressBar

try:
    import psutil
except ImportError:  # 没有 psutil 时关闭内存限制
    psutil = None


# ============================================================================
# 常量与基础工具
# ============================================================================

BIGMAX = (2 ** 53 - 1)
DIMMAX = 8192
ENCODE_ARGS = ("utf-8", "backslashreplace")

# 与加载节点之间传递的元信息类型名，保持 VHS_VIDEOINFO 以兼容旧工作流连线
VIDEO_INFO_TYPE = "VHS_VIDEOINFO"

# 与「JY 视频取帧参考」保持一致的视频扩展名集合
VIDEO_EXTENSIONS = {
    ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".flv", ".ts", ".mts",
    ".m2ts", ".3gp", ".wmv", ".mpg", ".mpeg", ".ogv", ".gif",
}


def _say(message):
    print("[JYImageProcess] " + message)


def _video_options():
    """ComfyUI input 目录中的视频文件（与 JY 视频取帧参考同款下拉列表）。"""
    try:
        input_dir = folder_paths.get_input_directory()
        files = [
            f for f in os.listdir(input_dir)
            if os.path.isfile(os.path.join(input_dir, f))
            and os.path.splitext(f)[1].lower() in VIDEO_EXTENSIONS
        ]
    except Exception:
        files = []
    return sorted(files) or [""]


def _ffmpeg_path():
    """ffmpeg 可执行文件：优先环境变量，其次 imageio-ffmpeg，最后系统安装。"""
    forced = os.environ.get("JY_FORCE_FFMPEG_PATH") or os.environ.get("VHS_FORCE_FFMPEG_PATH")
    if forced and os.path.isfile(forced):
        return forced
    try:
        from imageio_ffmpeg import get_ffmpeg_exe

        exe = get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for cand in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if os.path.isfile(cand):
            return cand
    return "ffmpeg"


FFMPEG = _ffmpeg_path()


def _strip_path(path):
    path = (path or "").strip()
    if path.startswith('"'):
        path = path[1:]
    if path.endswith('"'):
        path = path[:-1]
    return path


def _calculate_file_hash(filename, hash_every_n=1):
    """按文件内容做缓存键（VHS 用 IS_CHANGED 判断视频是否变化）。"""
    if not os.path.isfile(filename):
        return ""
    import hashlib

    h = hashlib.sha256()
    size = os.path.getsize(filename)
    if size < 8 * 1024 * 1024:
        with open(filename, "rb") as f:
            h.update(f.read())
    else:
        # 大文件只取样首尾与中段，避免每次执行都全量读盘
        with open(filename, "rb") as f:
            for offset in (0, size // 2, max(0, size - 4 * 1024 * 1024)):
                f.seek(offset)
                h.update(f.read(4 * 1024 * 1024))
        h.update(str(size).encode())
    return h.hexdigest()


def target_size(width, height, custom_width, custom_height, downscale_ratio=8):
    """按自定义宽高换算目标尺寸，并对齐到 downscale_ratio 的倍数。"""
    if downscale_ratio is None:
        downscale_ratio = 8
    if custom_width == 0 and custom_height == 0:
        pass
    elif custom_height == 0:
        height *= custom_width / width
        width = custom_width
    elif custom_width == 0:
        width *= custom_height / height
        height = custom_height
    else:
        width = custom_width
        height = custom_height
    width = int(width / downscale_ratio + 0.5) * downscale_ratio
    height = int(height / downscale_ratio + 0.5) * downscale_ratio
    return (width, height)


def _load_formats():
    """加载格式预设：控制缩放对齐粒度与帧数整除要求。"""
    return {
        "None": {},
        "AnimateDiff": {"target_rate": 8, "dim": (8, 0, 512, 512)},
        "Mochi": {"target_rate": 24, "dim": (16, 0, 848, 480), "frames": (6, 1)},
        "LTXV": {"target_rate": 24, "dim": (32, 0, 768, 512), "frames": (8, 1)},
        "Hunyuan": {"target_rate": 24, "dim": (16, 0, 848, 480), "frames": (4, 1)},
        "Cosmos": {"target_rate": 24, "dim": (16, 0, 1280, 704), "frames": (8, 1)},
        "Wan": {"target_rate": 16, "dim": (8, 0, 832, 480), "frames": (4, 1)},
        "H3": {"target_rate": 24, "dim": (32, 0, 1344, 768), "frames": (17, 5)},
    }


LOAD_FORMATS = _load_formats()


# ============================================================================
# 音频：按需从视频里抽取（与 VHS 的 LazyAudioMap 等价）
# ============================================================================

def get_audio(file, start_time=0, duration=0):
    args = [FFMPEG, "-i", file]
    if start_time > 0:
        args += ["-ss", str(start_time)]
    if duration > 0:
        args += ["-t", str(duration)]
    try:
        res = subprocess.run(args + ["-f", "f32le", "-"], capture_output=True, check=True)
        audio = torch.frombuffer(bytearray(res.stdout), dtype=torch.float32)
        match = re.search(r", (\d+) Hz, (\w+), ", res.stderr.decode(*ENCODE_ARGS))
    except subprocess.CalledProcessError as e:
        raise RuntimeError(
            f"提取音频失败（{file}）：\n" + e.stderr.decode(*ENCODE_ARGS)
        ) from e
    if match:
        ar = int(match.group(1))
        # 目前只处理单声道 / 立体声，其余按立体声兜底
        ac = {"mono": 1, "stereo": 2}.get(match.group(2), 2)
    else:
        ar, ac = 44100, 2
    audio = audio.reshape((-1, ac)).transpose(0, 1).unsqueeze(0)
    return {"waveform": audio, "sample_rate": ar}


class _LazyAudioMap(Mapping):
    """只有下游真的读取 audio 时才调用 ffmpeg 抽音轨。"""

    def __init__(self, file, start_time, duration):
        self.file = file
        self.start_time = start_time
        self.duration = duration
        self._dict = None

    def _ensure(self):
        if self._dict is None:
            self._dict = get_audio(self.file, self.start_time, self.duration)
        return self._dict

    def __getitem__(self, key):
        return self._ensure()[key]

    def __iter__(self):
        return iter(self._ensure())

    def __len__(self):
        return len(self._ensure())


# ============================================================================
# 解码器：opencv
# ============================================================================

def cv_frame_generator(video, force_rate, frame_load_cap, skip_first_frames, select_every_nth):
    video_cap = cv2.VideoCapture(video)
    if not video_cap.isOpened() or not video_cap.grab():
        raise ValueError(f"{video} could not be loaded with cv.")

    fps = video_cap.get(cv2.CAP_PROP_FPS)
    if not fps or fps <= 0 or math.isnan(fps):
        fps = 30.0
    width = int(video_cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(video_cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(video_cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = total_frames / fps

    # 部分容器读不到宽高，退回真实解一帧来取尺寸
    width = 0
    if width <= 0 or height <= 0:
        _, frame = video_cap.retrieve()
        height, width, _ = frame.shape

    total_frame_count = 0
    total_frames_evaluated = -1
    frames_added = 0
    base_frame_time = 1 / fps
    prev_frame = None

    target_frame_time = base_frame_time if force_rate == 0 else 1 / force_rate

    if total_frames > 0:
        if force_rate != 0:
            yieldable_frames = int(total_frames / fps * force_rate)
        else:
            yieldable_frames = total_frames
        if select_every_nth:
            yieldable_frames //= select_every_nth
        if frame_load_cap != 0:
            yieldable_frames = min(frame_load_cap, yieldable_frames)
    else:
        yieldable_frames = 0

    # 前 7 项元信息由 resized_cv_frame_gen 补齐缩放后的宽高与 alpha 标记
    yield (width, height, fps, duration, total_frames, target_frame_time,
           yieldable_frames)

    pbar = ProgressBar(yieldable_frames)
    time_offset = target_frame_time
    while video_cap.isOpened():
        if time_offset < target_frame_time:
            is_returned = video_cap.grab()
            if not is_returned:
                break
            time_offset += base_frame_time
        if time_offset < target_frame_time:
            continue
        time_offset -= target_frame_time
        total_frame_count += 1
        if total_frame_count <= skip_first_frames:
            continue
        else:
            total_frames_evaluated += 1

        if total_frames_evaluated % select_every_nth != 0:
            continue

        # opencv 是 BGR，转成 ComfyUI 要的 RGB float
        unused, frame = video_cap.retrieve()
        if frame is None:
            continue
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        frame = np.array(frame, dtype=np.float32)
        frame /= 255.0
        if prev_frame is not None:
            inp = yield prev_frame
            if inp is not None:
                return
        prev_frame = frame
        frames_added += 1
        if pbar is not None:
            pbar.update_absolute(frames_added, yieldable_frames)
        if frame_load_cap > 0 and frames_added >= frame_load_cap:
            break

    if prev_frame is not None:
        yield prev_frame


# ============================================================================
# 解码器：ffmpeg（额外支持 alpha 通道）
# ============================================================================

def ffmpeg_frame_generator(video, force_rate, frame_load_cap, start_time,
                           custom_width, custom_height, downscale_ratio=8):
    args_input = ["-i", video]
    args_dummy = [FFMPEG] + args_input + ["-c", "copy", "-frames:v", "1", "-f", "null", "-"]
    size_base = None
    fps_base = None
    try:
        dummy_res = subprocess.run(args_dummy, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE, check=True)
    except FileNotFoundError as e:
        raise RuntimeError(f"找不到 ffmpeg（{FFMPEG}），无法解码视频") from e
    except subprocess.CalledProcessError as e:
        raise RuntimeError("ffmpeg 解码失败：\n" + e.stderr.decode(*ENCODE_ARGS)) from e

    lines = dummy_res.stderr.decode(*ENCODE_ARGS)
    if "Video: vp9 " in lines:
        args_input = ["-c:v", "libvpx-vp9"] + args_input
        args_dummy = [FFMPEG] + args_input + ["-c", "copy", "-frames:v", "1", "-f", "null", "-"]
        try:
            dummy_res = subprocess.run(args_dummy, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE, check=True)
        except subprocess.CalledProcessError as e:
            raise RuntimeError("ffmpeg 解码失败：\n" + e.stderr.decode(*ENCODE_ARGS)) from e
        lines = dummy_res.stderr.decode(*ENCODE_ARGS)

    for line in lines.split("\n"):
        match = re.search(r"^ *Stream .* Video.*, ([1-9]|\d{2,})x(\d+)", line)
        if match is not None:
            size_base = [int(match.group(1)), int(match.group(2))]
            fps_match = re.search(r", ([\d\.]+) fps", line)
            fps_base = float(fps_match.group(1)) if fps_match else 1
            alpha = re.search(r"(yuva|rgba|bgra|gbra)", line) is not None
            break
    else:
        raise RuntimeError("无法解析视频信息，ffmpeg 输出：\n" + lines)

    durs_match = re.search(r"Duration: (\d+:\d+:\d+\.\d+),", lines)
    if durs_match:
        durs = durs_match.group(1).split(":")
        duration = int(durs[0]) * 3600 + int(durs[1]) * 60 + float(durs[2])
    else:
        duration = 0

    if start_time > 0:
        if start_time > 4:
            post_seek = ["-ss", "4"]
            args_input = ["-ss", str(start_time - 4)] + args_input
        else:
            post_seek = ["-ss", str(start_time)]
    else:
        post_seek = []

    args_all_frames = [FFMPEG, "-v", "error", "-an"] + args_input + ["-pix_fmt", "rgba64le"] + post_seek

    vfilters = []
    if force_rate != 0:
        vfilters.append("fps=fps=" + str(force_rate))
    if custom_width != 0 or custom_height != 0:
        size = target_size(size_base[0], size_base[1], custom_width, custom_height,
                           downscale_ratio=downscale_ratio)
        ar = float(size[0]) / float(size[1])
        if abs(size_base[0] * ar - size_base[1]) >= 1:
            # 长宽比变化时先按目标比例裁切，再缩放
            vfilters.append(
                f"crop=if(gt({ar}\\,a)\\,iw\\,ih*{ar}):if(gt({ar}\\,a)\\,iw/{ar}\\,ih)"
            )
        size_arg = ":".join(map(str, size))
        vfilters.append(f"scale={size_arg}")
    else:
        size = size_base
    if len(vfilters) > 0:
        args_all_frames += ["-vf", ",".join(vfilters)]

    yieldable_frames = (force_rate or fps_base) * duration
    if frame_load_cap > 0:
        args_all_frames += ["-frames:v", str(frame_load_cap)]
        yieldable_frames = min(yieldable_frames, frame_load_cap)

    yield (size_base[0], size_base[1], fps_base, duration, fps_base * duration,
           1 / (force_rate or fps_base), yieldable_frames, size[0], size[1], alpha)

    args_all_frames += ["-f", "rawvideo", "-"]
    pbar = ProgressBar(yieldable_frames)
    try:
        with subprocess.Popen(args_all_frames, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            bpi = size[0] * size[1] * 8
            current_bytes = bytearray(bpi)
            current_offset = 0
            prev_frame = None
            while True:
                bytes_read = proc.stdout.read(bpi - current_offset)
                if bytes_read is None:
                    time.sleep(0.1)
                    continue
                if len(bytes_read) == 0:
                    break
                current_bytes[current_offset:len(bytes_read)] = bytes_read
                current_offset += len(bytes_read)
                if current_offset == bpi:
                    if prev_frame is not None:
                        yield prev_frame
                        pbar.update(1)
                    prev_frame = np.frombuffer(
                        current_bytes, dtype=np.dtype(np.uint16).newbyteorder("<")
                    ).reshape(size[1], size[0], 4) / (2 ** 16 - 1)
                    if not alpha:
                        prev_frame = prev_frame[:, :, :-1]
                    current_offset = 0
    except BrokenPipeError as e:
        raise RuntimeError("ffmpeg 子进程中断：\n"
                           + (proc.stderr.read().decode(*ENCODE_ARGS))) from e

    if prev_frame is not None:
        yield prev_frame


# ------------------------------------------------------------------ 缩放包装

def _batched(it, n):
    while batch := tuple(itertools.islice(it, n)):
        yield batch


def resized_cv_frame_gen(custom_width, custom_height, downscale_ratio, **kwargs):
    """opencv 路径的缩放：按 1920x1080x16 的显存预算分块做 lanczos 缩放。"""
    gen = cv_frame_generator(**kwargs)
    info = next(gen)
    width, height = info[0], info[1]
    frames_per_batch = (1920 * 1080 * 16) // (width * height) or 1
    if custom_width != 0 or custom_height != 0 or downscale_ratio is not None:
        new_size = target_size(width, height, custom_width, custom_height, downscale_ratio)
        yield (*info, new_size[0], new_size[1], False)
        if new_size[0] != width or new_size[1] != height:
            def rescale(frame):
                s = torch.from_numpy(
                    np.fromiter(frame, np.dtype((np.float32, (height, width, 3))))
                )
                s = s.movedim(-1, 1)
                s = common_upscale(s, new_size[0], new_size[1], "lanczos", "center")
                return s.movedim(1, -1).numpy()

            yield from itertools.chain.from_iterable(map(rescale, _batched(gen, frames_per_batch)))
            return
    else:
        yield (*info, info[0], info[1], False)
    yield from gen


# ============================================================================
# 统一的视频加载流程
# ============================================================================

def _memory_limit():
    if psutil is None:
        return BIGMAX
    try:
        return (psutil.virtual_memory().available + psutil.swap_memory().free) - 2 ** 27
    except Exception:
        return BIGMAX


def load_video(video, force_rate=0, custom_width=0, custom_height=0,
               frame_load_cap=0, skip_first_frames=0, select_every_nth=1,
               start_time=None, format="None", generator=resized_cv_frame_gen):
    fmt = LOAD_FORMATS.get(format, {})
    video = _strip_path(video)
    # 与 VHS 一致：format=None 时不对齐宽高（dim 默认 1），模型预设则各自指定粒度
    downscale_ratio = fmt.get("dim", (1,))[0]

    gen_kwargs = dict(video=video, force_rate=force_rate, frame_load_cap=frame_load_cap,
                      custom_width=custom_width, custom_height=custom_height)
    if generator is resized_cv_frame_gen:
        gen_kwargs.update(skip_first_frames=skip_first_frames,
                          select_every_nth=select_every_nth)
    else:
        gen_kwargs.update(start_time=start_time or 0.0)

    gen = generator(downscale_ratio=downscale_ratio, **gen_kwargs)
    (width, height, fps, duration, total_frames, target_frame_time,
     yieldable_frames, new_width, new_height, alpha) = next(gen)

    memory_limit = _memory_limit()
    # 粗估一帧 f32 常驻 + 拷贝的空间
    max_loadable_frames = int(memory_limit // (max(1, width * height) * 3 * 0.1)) if memory_limit < BIGMAX else BIGMAX
    gen = itertools.islice(gen, max_loadable_frames)

    dtype = np.dtype((np.float32, (new_height, new_width, 4 if alpha else 3)))
    images = torch.from_numpy(np.fromiter(gen, dtype))

    if len(images) == 0:
        raise RuntimeError("没有解出任何帧：请检查视频文件、起始时间与帧数限制")

    if "frames" in fmt and len(images) % fmt["frames"][0] != fmt["frames"][1]:
        err_msg = (f"读取到 {len(images)} 帧，不满足所选格式对帧数的要求"
                   f"（{fmt['frames'][0]}n+{fmt['frames'][1]}）")
        if len(fmt["frames"]) > 2 and fmt["frames"][2]:
            raise RuntimeError(err_msg)
        div, mod = fmt["frames"][:2]
        frames = (len(images) - mod) // div * div + mod
        images = images[:frames]

    if start_time is None:
        start_time = skip_first_frames * target_frame_time
    target_frame_time *= (select_every_nth or 1)

    audio = _LazyAudioMap(video, start_time,
                          (frame_load_cap or 0) * target_frame_time if frame_load_cap else 0)

    video_info = {
        "source_fps": fps,
        "source_frame_count": total_frames,
        "source_duration": duration,
        "source_width": width,
        "source_height": height,
        "loaded_fps": 1 / target_frame_time,
        "loaded_frame_count": len(images),
        "loaded_duration": len(images) * target_frame_time,
        "loaded_width": new_width,
        "loaded_height": new_height,
    }
    return images, len(images), audio, video_info


# ============================================================================
# 节点 1：JY_LoadVideo（opencv）
# ============================================================================

class JYLoadVideo:
    """opencv 解码视频为 IMAGE 帧序列；上传/预览方式与 JY 视频取帧参考一致。"""

    CATEGORY = "JYImageProcess/视频"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "video": (_video_options(), {
                    "tooltip": "放在 ComfyUI input 目录的视频；节点内可直接预览与上传",
                }),
                "force_rate": ("FLOAT", {"default": 0, "min": 0, "max": 60, "step": 1,
                                         "tooltip": "0=保持源帧率；>0=按该帧率重采样"}),
                "custom_width": ("INT", {"default": 0, "min": 0, "max": DIMMAX, "step": 8,
                                         "tooltip": "0=按源宽；只填一边会等比推算另一边"}),
                "custom_height": ("INT", {"default": 0, "min": 0, "max": DIMMAX, "step": 8}),
                "frame_load_cap": ("INT", {"default": 0, "min": 0, "max": BIGMAX, "step": 1,
                                           "tooltip": "最多读取多少帧；0=全部"}),
                "skip_first_frames": ("INT", {"default": 0, "min": 0, "max": BIGMAX, "step": 1,
                                              "tooltip": "跳过开头多少帧"}),
                "select_every_nth": ("INT", {"default": 1, "min": 1, "max": BIGMAX, "step": 1,
                                             "tooltip": "每 N 帧取 1 帧（降帧率）"}),
            },
            "optional": {
                "format": (list(LOAD_FORMATS.keys()), {
                    "default": "AnimateDiff",
                    "tooltip": "目标模型格式：决定宽高对齐粒度与帧数整除要求",
                }),
            },
        }

    RETURN_TYPES = ("IMAGE", "INT", "AUDIO", VIDEO_INFO_TYPE)
    RETURN_NAMES = ("IMAGE", "frame_count", "audio", "video_info")
    FUNCTION = "load"

    def load(self, video, force_rate=0, custom_width=0, custom_height=0,
             frame_load_cap=0, skip_first_frames=0, select_every_nth=1, format="AnimateDiff"):
        name = _strip_path(video)
        if not name:
            raise RuntimeError("没有选择视频：把视频放进 ComfyUI 的 input 目录，或点「上传视频」。")
        path = folder_paths.get_annotated_filepath(name)
        if not os.path.isfile(path):
            raise RuntimeError(f"视频不存在：{path}")

        _say(f"加载视频（opencv）：{os.path.basename(path)}")
        return load_video(
            video=path,
            force_rate=int(force_rate) if float(force_rate).is_integer() else float(force_rate),
            custom_width=int(custom_width),
            custom_height=int(custom_height),
            frame_load_cap=int(frame_load_cap),
            skip_first_frames=int(skip_first_frames),
            select_every_nth=int(select_every_nth),
            format=format,
            generator=resized_cv_frame_gen,
        )

    @classmethod
    def IS_CHANGED(cls, video, **kwargs):
        return _calculate_file_hash(folder_paths.get_annotated_filepath(_strip_path(video)))

    @classmethod
    def VALIDATE_INPUTS(cls, video):
        if not video or not folder_paths.exists_annotated_filepath(_strip_path(video)):
            return f"Invalid video file: {video}"
        return True


# ============================================================================
# 节点 2：JY_LoadVideoFFmpeg（ffmpeg，额外输出 alpha 蒙版）
# ============================================================================

class JYLoadVideoFFmpeg:
    """ffmpeg 解码，兼容性更强（webm/HEVC/带 alpha），额外输出 MASK。"""

    CATEGORY = "JYImageProcess/视频"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "video": (_video_options(), {
                    "tooltip": "放在 ComfyUI input 目录的视频；节点内可直接预览与上传",
                }),
                "force_rate": ("FLOAT", {"default": 0, "min": 0, "max": 60, "step": 1,
                                         "tooltip": "0=保持源帧率；>0=按该帧率重采样"}),
                "custom_width": ("INT", {"default": 0, "min": 0, "max": DIMMAX, "step": 8,
                                         "tooltip": "0=按源宽；只填一边会等比推算另一边"}),
                "custom_height": ("INT", {"default": 0, "min": 0, "max": DIMMAX, "step": 8}),
                "frame_load_cap": ("INT", {"default": 0, "min": 0, "max": BIGMAX, "step": 1,
                                           "tooltip": "最多读取多少帧；0=全部"}),
                "start_time": ("FLOAT", {"default": 0.0, "min": 0.0, "max": BIGMAX, "step": 0.001,
                                         "tooltip": "从第几秒开始读取"}),
            },
            "optional": {
                "format": (list(LOAD_FORMATS.keys()), {
                    "default": "AnimateDiff",
                    "tooltip": "目标模型格式：决定宽高对齐粒度与帧数整除要求",
                }),
            },
        }

    RETURN_TYPES = ("IMAGE", "MASK", "AUDIO", VIDEO_INFO_TYPE)
    RETURN_NAMES = ("IMAGE", "mask", "audio", "video_info")
    FUNCTION = "load"

    def load(self, video, force_rate=0, custom_width=0, custom_height=0,
             frame_load_cap=0, start_time=0.0, format="AnimateDiff"):
        name = _strip_path(video)
        if not name:
            raise RuntimeError("没有选择视频：把视频放进 ComfyUI 的 input 目录，或点「上传视频」。")
        path = folder_paths.get_annotated_filepath(name)
        if not os.path.isfile(path):
            raise RuntimeError(f"视频不存在：{path}")

        _say(f"加载视频（ffmpeg）：{os.path.basename(path)}")
        image, _, audio, video_info = load_video(
            video=path,
            force_rate=int(force_rate) if float(force_rate).is_integer() else float(force_rate),
            custom_width=int(custom_width),
            custom_height=int(custom_height),
            frame_load_cap=int(frame_load_cap),
            start_time=float(start_time),
            format=format,
            generator=ffmpeg_frame_generator,
        )
        if image.shape[-1] == 4:
            return (image[:, :, :, :3], 1 - image[:, :, :, 3], audio, video_info)
        # 没有 alpha 的素材给一张全 0 掩码，保持接口稳定
        return (image, torch.zeros((image.shape[0], 64, 64)), audio, video_info)

    @classmethod
    def IS_CHANGED(cls, video, **kwargs):
        return _calculate_file_hash(folder_paths.get_annotated_filepath(_strip_path(video)))

    @classmethod
    def VALIDATE_INPUTS(cls, video):
        if not video or not folder_paths.exists_annotated_filepath(_strip_path(video)):
            return f"Invalid video file: {video}"
        return True


# ============================================================================
# 节点 3：Video_Info_JY（功能与 VHS_VideoInfo 一致）
# ============================================================================

class VideoInfoJY:
    """把加载节点输出的 video_info 拆成源视频 / 实际载入两部分数值。"""

    CATEGORY = "JYImageProcess/视频"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"video_info": (VIDEO_INFO_TYPE,)}}

    RETURN_TYPES = ("FLOAT", "INT", "FLOAT", "INT", "INT",
                    "FLOAT", "INT", "FLOAT", "INT", "INT")
    RETURN_NAMES = (
        "source_fps🟨", "source_frame_count🟨", "source_duration🟨",
        "source_width🟨", "source_height🟨",
        "loaded_fps🟦", "loaded_frame_count🟦", "loaded_duration🟦",
        "loaded_width🟦", "loaded_height🟦",
    )
    FUNCTION = "get_video_info"

    def get_video_info(self, video_info):
        keys = ["fps", "frame_count", "duration", "width", "height"]
        source_info = [video_info[f"source_{k}"] for k in keys]
        loaded_info = [video_info[f"loaded_{k}"] for k in keys]
        return (*source_info, *loaded_info)


# ============================================================================
# 注册
# ============================================================================

JY_VIDEO_NODE_CLASSES = {
    "JY_LoadVideo": JYLoadVideo,
    "JY_LoadVideoFFmpeg": JYLoadVideoFFmpeg,
    "Video_Info_JY": VideoInfoJY,
}

JY_VIDEO_NODE_DISPLAY_NAMES = {
    "JY_LoadVideo": "JY 加载视频",
    "JY_LoadVideoFFmpeg": "JY 加载视频 FFmpeg",
    "Video_Info_JY": "Video Info JY",
}


# ============================================================================
# 前端辅助接口：/jy/video_meta（面板时间轴需要 fps 与总帧数）
# ============================================================================

def _video_meta(path):
    """读取视频基础参数，供节点面板绘制时间轴。"""
    try:
        import av

        with av.open(str(path)) as container:
            if not container.streams.video:
                return None
            stream = container.streams.video[0]
            fps = 0.0
            for cand in (stream.average_rate, getattr(stream, "base_rate", None),
                         getattr(stream, "guessed_rate", None)):
                try:
                    if cand:
                        fps = float(cand)
                        break
                except Exception:
                    continue
            if not fps or fps <= 0:
                fps = 30.0
            duration = 0.0
            if container.duration:
                duration = float(container.duration) / 1_000_000.0
            elif stream.duration and stream.time_base:
                duration = float(stream.duration * stream.time_base)
            frames = int(stream.frames) if stream.frames else int(round(duration * fps))
            return {
                "filename": os.path.basename(str(path)),
                "fps": round(fps, 4),
                "frame_count": frames,
                "duration": round(duration, 4),
                "width": int(stream.codec_context.width or 0),
                "height": int(stream.codec_context.height or 0),
                "codec": stream.codec_context.name,
            }
    except Exception:
        return None


try:
    from server import PromptServer as _JYPromptServer

    _JY_SERVER = getattr(_JYPromptServer, "instance", None)
except Exception:  # 非 ComfyUI 环境（单独测试）时不注册路由
    _JY_SERVER = None


if _JY_SERVER is not None:

    @_JY_SERVER.routes.get("/jy/video_meta")
    async def _jy_video_meta(request):
        """返回视频的 fps / 帧数 / 时长 / 分辨率，供节点面板时间轴使用。"""
        from aiohttp import web

        name = (request.query.get("filename") or "").strip()
        if not name:
            return web.json_response({"error": "缺少 filename 参数"}, status=400)

        try:
            path = Path(getattr(folder_paths, "get_annotated_filepath")(name))
        except Exception as exc:
            return web.json_response({"error": f"无法解析视频路径：{exc}"}, status=400)
        if not path.is_file():
            return web.json_response({"error": f"视频不存在：{path}"}, status=404)

        meta = await asyncio.to_thread(_video_meta, path)
        if meta is None:
            return web.json_response({"error": "无法解析视频元信息"}, status=415)
        return web.json_response(meta)
