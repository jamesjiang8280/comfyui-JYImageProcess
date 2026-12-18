# -*- coding: utf-8 -*-
"""
JY 音频节点
===========

JYAudioCrop —— 音频分离与区间裁剪
    输入一条完整音频（歌曲 / 视频音轨），节点内部用 Demucs（htdemucs）分离成
    bass / drums / others / vocals 四路分轨，再按统一时间区间裁剪，输出：

        bass、drums、others、vocals   —— 裁剪后的分轨
        instrumental                  —— bass + drums + others（去掉人声的伴奏）

    同时把完整音频的波形峰值与预览 WAV 回传给前端，节点内的波形面板据此绘制
    进度条，并支持在进度条上拖拽 start_time / end_time。

AUDIO 类型沿用 ComfyUI 原生格式：{"waveform": (B, C, N) float32, "sample_rate": int}
"""

import hashlib
import shutil
import time
import wave
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlencode

import torch

import folder_paths

try:
    from comfy.utils import ProgressBar
except Exception:  # 非 ComfyUI 环境（单独测试）时的兜底
    class ProgressBar:  # type: ignore
        def __init__(self, total, node_id=None):
            self.total = total

        def update_absolute(self, value, total=None, preview=None):
            pass


CATEGORY = "JYImageProcess/音频"

# 输出用的分轨顺序
STEM_KEYS = ("bass", "drums", "others", "vocals")
# 参与「伴奏」合并的分轨（不含 vocals）
BACKING_KEYS = ("bass", "drums", "others")
# Demucs 的源名 -> 本节点的分轨名
DEMUCS_SOURCES = {"bass": "bass", "drums": "drums", "other": "others", "vocals": "vocals"}

# 分离模型（htdemucs，Meta 官方权重）
MODEL_NAME = "htdemucs"
MODEL_FILE = "955717e8-8726e21a.th"
MODEL_URL = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th"
MODEL_SIZE_HINT = "约 80 MB"
MODEL_SAMPLE_RATE = 44100

# 预览音频参数（面板绘制与试听，与输出音频无关）
PREVIEW_SR = 22050
PREVIEW_BUCKETS = 1200

# 内存里缓存最近一首歌的分轨，重复裁剪不再跑模型
_STEM_CACHE = OrderedDict()
_STEM_CACHE_MAX = 1
# 模型实例缓存（按运行设备）
_SEPARATORS = {}


def _say(message):
    print("[JYImageProcess] " + message)


# ============================================================================
# 工具函数：AUDIO 字典的读取与处理
# ============================================================================

def _waveform_of(audio, name="audio"):
    """取出 (B, C, N) float32 波形与采样率。"""
    if audio is None:
        raise RuntimeError(f"[JYAudioCrop] {name} 为空，请连接一条音频")
    if not isinstance(audio, dict) or audio.get("waveform") is None:
        raise RuntimeError(f"[JYAudioCrop] {name} 不是有效的 AUDIO 输入（缺少 waveform 字段）")

    waveform = audio["waveform"]
    if not torch.is_tensor(waveform):
        waveform = torch.as_tensor(waveform)
    if waveform.dim() == 1:
        waveform = waveform[None, None, :]
    elif waveform.dim() == 2:
        waveform = waveform[None, :, :]
    elif waveform.dim() != 3:
        raise RuntimeError(f"[JYAudioCrop] {name} 的 waveform 维度异常：{tuple(waveform.shape)}")

    sample_rate = int(audio.get("sample_rate") or 0)
    if sample_rate <= 0:
        sample_rate = 44100
    return waveform.float(), sample_rate


def _f32_pcm(waveform):
    """整数 PCM 转 float32（-1~1）；已是浮点时原样返回。"""
    if waveform.dtype.is_floating_point:
        return waveform
    if waveform.dtype == torch.int16:
        return waveform.float() / (2 ** 15)
    if waveform.dtype == torch.int32:
        return waveform.float() / (2 ** 31)
    raise RuntimeError(f"[JYAudioCrop] 不支持的 PCM 数据类型：{waveform.dtype}")


def _decode_media_audio(source, label):
    """用 PyAV 从音频/视频文件（路径或文件对象）里解出第一条音轨。

    视频文件同样适用：只解音频流，不解视频帧，所以长视频也很快。
    返回 ((1, C, N) float32, sample_rate)。
    """
    import av

    try:
        container = av.open(source)
    except Exception as exc:
        raise RuntimeError(f"[JYAudioCrop] 无法打开 {label}：{exc}") from exc

    with container:
        streams = container.streams.audio
        if not streams:
            raise RuntimeError(
                f"[JYAudioCrop] {label} 里没有音轨。"
                "如果这是纯画面视频，请先换一个带声音的文件，或改用 audio 输入。"
            )
        stream = streams[0]
        sample_rate = int(stream.codec_context.sample_rate or 0) or int(
            getattr(stream, "rate", 0) or 0
        ) or 44100
        channels = int(getattr(stream, "channels", 0) or 0) or int(
            stream.codec_context.channels or 1
        )

        frames = []
        for frame in container.decode(streams=stream.index):
            buf = torch.from_numpy(frame.to_ndarray())
            if buf.dim() == 1:
                buf = buf[None, :]
            # 打包格式（如 s16）解出来是 (1, n*channels)，重排成 (channels, n)
            if buf.shape[0] != channels:
                if buf.numel() % channels == 0:
                    buf = buf.reshape(-1, channels).t()
                else:
                    channels = buf.shape[0]
            frames.append(buf)

        if not frames:
            raise RuntimeError(f"[JYAudioCrop] {label} 解码不到音频帧")

        waveform = torch.cat(frames, dim=1)

    return _f32_pcm(waveform).unsqueeze(0).contiguous(), sample_rate


def _load_media_file(name):
    """按 input 目录里的文件名读取音频/视频（支持 `xxx.mp4 [input]` 注解写法）。"""
    name = (name or "").strip()
    if not name:
        raise RuntimeError(
            "[JYAudioCrop] 当前模式是「上传文件」，但还没有选择文件。"
            "请点节点里的「上传音频/视频」按钮。"
        )
    path = folder_paths.get_annotated_filepath(name)
    if not path or not Path(path).is_file():
        raise RuntimeError(
            f"[JYAudioCrop] 找不到文件：{name}（应位于 ComfyUI/input 目录）。请重新上传。"
        )
    _say(f"从文件读取音频：{Path(path).name}")
    return _decode_media_audio(path, f"文件 {Path(path).name}")


def _audio_from_video(video):
    """从 VIDEO 输入里取音轨。

    优先直接读源文件/流（只解音频），避免为了拿音轨把整段视频帧都解出来；
    拿不到源（例如内存里拼出来的视频）时再退回 get_components().audio。
    """
    if video is None:
        raise RuntimeError("[JYAudioCrop] 当前模式是「视频输入」，但 video 没有连线")

    source = None
    getter = getattr(video, "get_stream_source", None)
    if callable(getter):
        try:
            source = getter()
        except Exception as exc:
            _say(f"读取视频源失败，改用解码组件：{exc}")

    if source is not None:
        waveform, sample_rate = _decode_media_audio(source, "video 输入")
        # VideoFromFile 可能带着裁剪窗口，按窗口切一下保持一致
        try:
            window = video.get_active_trim_window()
        except Exception:
            window = None
        if isinstance(window, (tuple, list)) and len(window) >= 2:
            start, duration = float(window[0] or 0.0), window[1]
            begin = max(0, int(round(start * sample_rate)))
            end = waveform.shape[-1] if not duration else min(
                waveform.shape[-1], begin + int(round(float(duration) * sample_rate))
            )
            if end - begin > 0:
                waveform = waveform[..., begin:end].contiguous()
        return waveform, sample_rate

    components = video.get_components()
    audio = getattr(components, "audio", None)
    if audio is None and isinstance(components, (tuple, list)):
        audio = next(
            (item for item in components if isinstance(item, dict) and item.get("waveform") is not None),
            None,
        )
    if audio is None:
        raise RuntimeError("[JYAudioCrop] 这个视频没有音轨，无法分离")
    return _waveform_of(audio, "video 音轨")


def _resample(waveform, src_rate, dst_rate):
    """重采样到目标采样率（优先 torchaudio 的 sinc 插值，退化为线性插值）。"""
    if src_rate == dst_rate or waveform.shape[-1] == 0:
        return waveform
    try:
        import torchaudio.functional as AF

        return AF.resample(waveform, src_rate, dst_rate)
    except Exception:
        length = max(1, int(round(waveform.shape[-1] * float(dst_rate) / float(src_rate))))
        return torch.nn.functional.interpolate(
            waveform, size=length, mode="linear", align_corners=False
        )


def _fit_length(waveform, length):
    """把波形补零 / 截断到固定采样点数，保证输出时间轴与输入严格对齐。"""
    current = waveform.shape[-1]
    if current == length:
        return waveform
    if current > length:
        return waveform[..., :length]
    pad = torch.zeros((*waveform.shape[:-1], length - current), dtype=waveform.dtype)
    return torch.cat([waveform, pad], dim=-1)


def _crop(waveform, start, end, sample_rate, fade):
    """按秒裁剪，fade 为两端淡入淡出的采样数（0 = 不处理）。"""
    total = waveform.shape[-1]
    a = max(0, min(total, int(round(start * sample_rate))))
    b = max(0, min(total, int(round(end * sample_rate))))
    if b - a <= 0:
        raise RuntimeError("[JYAudioCrop] 裁剪区间为空，请检查 start_time / end_time")

    out = waveform[..., a:b].contiguous().clone()
    if fade > 0:
        length = min(fade, out.shape[-1] // 2)
        if length > 0:
            ramp = torch.linspace(0.0, 1.0, length, dtype=out.dtype)
            out[..., :length] *= ramp
            out[..., -length:] *= ramp.flip(0)
    return out


# ============================================================================
# 分离：模型目录、设备、Demucs 调用
# ============================================================================

def _model_repo_dir():
    """分轨模型目录：ComfyUI/models/demucs（与权重放一起，重装节点不丢）。"""
    root = Path(getattr(folder_paths, "models_dir", "models")) / "demucs"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _ensure_model_repo():
    """确保本地模型目录里有 htdemucs 的 bag 配置与权重，返回该目录。

    走本地 repo 而不是模型名，是为了绕开 Demucs 4.1 启动时访问 HuggingFace 的
    清单请求（国内网络常常超时，会让首次加载卡上几分钟）。
    """
    root = _model_repo_dir()

    bag_yaml = root / "htdemucs.yaml"
    if not bag_yaml.is_file():
        import demucs as _demucs

        src = Path(_demucs.__file__).parent / "remote" / "htdemucs.yaml"
        shutil.copy2(src, bag_yaml)

    weights = root / MODEL_FILE
    if not weights.is_file() or weights.stat().st_size == 0:
        cached = Path(torch.hub.get_dir()) / "checkpoints" / MODEL_FILE
        if cached.is_file() and cached.stat().st_size > 0:
            shutil.copy2(cached, weights)
            _say(f"已从 torch 缓存复制模型权重：{weights}")
        else:
            _say(f"首次使用：下载分离模型 {MODEL_NAME}（{MODEL_SIZE_HINT}）…")
            tmp = weights.with_name(weights.name + ".part")
            torch.hub.download_url_to_file(MODEL_URL, str(tmp), progress=True)
            tmp.replace(weights)
            _say(f"模型已保存：{weights}")
    return root


def _resolve_device(preference):
    pref = (preference or "auto").lower()
    if pref == "cpu":
        return "cpu"
    if pref == "cuda":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if pref == "mps":
        return "mps" if torch.backends.mps.is_available() else "cpu"
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _get_separator(device, repo_dir):
    """按设备缓存 Separator（模型加载一次后常驻内存）。"""
    separator = _SEPARATORS.get(device)
    if separator is not None:
        return separator
    try:
        from demucs.api import Separator
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "[JYAudioCrop] 缺少音频分离依赖 demucs，请在 ComfyUI 的 Python 环境执行：\n"
            "  pip install demucs\n"
            "（若担心重装 torch，可改用：pip install --no-deps demucs "
            "&& pip install julius lameenc sphn einops）\n"
            f"原始错误：{exc}"
        ) from exc

    separator = Separator(model=MODEL_NAME, repo=repo_dir, device=device, shifts=1,
                          overlap=0.25, split=True, progress=False)
    _SEPARATORS[device] = separator
    _say(f"分离模型 {MODEL_NAME} 已加载（{device}）")
    return separator


def _separate(waveform, sample_rate, device, repo_dir, pbar=None):
    """把 (B, C, N) 混音分离成 4 路分轨，返回 {stem: (C, N)}。

    多声道输入取前两条声道（模型固定双声道）；单声道输入复制成双声道。
    分轨采样率固定为模型的 44.1k，随后由调用方重新采样回输入采样率。
    """
    separator = _get_separator(device, repo_dir)

    mix = waveform[0] if waveform.dim() == 3 else waveform
    if mix.shape[0] == 1:
        mix = mix.repeat(2, 1)
    elif mix.shape[0] > 2:
        mix = mix[:2]

    progress = {"pct": 0}

    def on_progress(info):
        if pbar is None:
            return
        try:
            total = max(1, int(info.get("audio_length") or 1))
            offset = int(info.get("segment_offset") or 0)
            index = int(info.get("model_idx_in_bag") or 0)
            count = max(1, int(info.get("models") or 1))
            ratio = (index + min(1.0, offset / total)) / count
            pct = int(max(progress["pct"], min(100, ratio * 100)))
            if pct - progress["pct"] >= 5:
                progress["pct"] = pct
                pbar.update_absolute(pct)
                _say(f"分离中 {pct}%")
        except Exception:
            pass

    # Separator 的 callback 只能在构造时传入，这里临时挂到实例上（用完还原）
    previous_callback = getattr(separator, "_callback", None)
    separator._callback = on_progress
    try:
        _, stems = separator.separate_tensor(mix, sr=sample_rate)
    finally:
        separator._callback = previous_callback
    if pbar is not None:
        pbar.update_absolute(100)

    result = {}
    for source, key in DEMUCS_SOURCES.items():
        tensor = stems.get(source)
        if tensor is None:
            continue
        tensor = tensor if tensor.dim() == 2 else tensor[0]
        result[key] = tensor.float().cpu()
    missing = [k for k in STEM_KEYS if k not in result]
    if missing:
        raise RuntimeError(f"[JYAudioCrop] 分离结果缺少分轨：{', '.join(missing)}")
    return result


def _audio_fingerprint(waveform, sample_rate):
    """音频指纹：内容 + 采样率，用于分轨缓存命中判断。"""
    digest = hashlib.blake2b(digest_size=16)
    digest.update(str(tuple(waveform.shape)).encode("ascii"))
    digest.update(str(sample_rate).encode("ascii"))
    digest.update(waveform.contiguous().numpy().tobytes())
    return digest.hexdigest()


def _cache_get(key):
    stems = _STEM_CACHE.get(key)
    if stems is None:
        return None
    _STEM_CACHE.move_to_end(key)
    return stems


def _cache_put(key, stems):
    _STEM_CACHE[key] = stems
    _STEM_CACHE.move_to_end(key)
    while len(_STEM_CACHE) > _STEM_CACHE_MAX:
        _STEM_CACHE.popitem(last=False)


# ============================================================================
# 预览：波形峰值 + 试听 WAV
# ============================================================================

def _preview_peaks(mono, buckets=PREVIEW_BUCKETS):
    """把单声道波形压成 buckets 组 (min, max)，供前端绘制进度条。"""
    total = mono.shape[-1]
    if total <= 0:
        return [[0.0, 0.0] for _ in range(buckets)]
    edges = torch.linspace(0, total, buckets + 1).long().tolist()
    peaks = []
    for i in range(buckets):
        a, b = edges[i], max(edges[i] + 1, edges[i + 1])
        seg = mono[a:b]
        peaks.append([round(float(seg.min()), 3), round(float(seg.max()), 3)])
    return peaks


def _preview_wav(mono, sample_rate, key):
    """把整条音频写成临时 WAV（单声道 22.05k），返回 url。"""
    name = f"jy_acrop_{key[:12]}.wav"
    temp_dir = Path(folder_paths.get_temp_directory())
    temp_dir.mkdir(parents=True, exist_ok=True)
    path = temp_dir / name

    if not path.is_file() or path.stat().st_size == 0:
        data = torch.clamp(mono, -1.0, 1.0).numpy()
        pcm = (data * 32767.0).astype("<i2").tobytes()
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(pcm)

    url = "/view?" + urlencode({"filename": name, "subfolder": "", "type": "temp", "rand": key[:8]})
    return url


def _build_preview(waveform, sample_rate, key):
    """生成前端需要的预览数据：时长、峰值、试听 URL。"""
    mix = waveform[0]
    mono = mix.mean(dim=0) if mix.shape[0] > 1 else mix[0]
    preview = _resample(mono, sample_rate, PREVIEW_SR)
    url = _preview_wav(preview, PREVIEW_SR, key)
    return {
        "url": url,
        "duration": round(float(waveform.shape[-1]) / float(sample_rate), 4),
        "sample_rate": sample_rate,
        "peaks": _preview_peaks(preview),
    }


# ============================================================================
# 节点：JYAudioCrop — 音频分离 + 区间裁剪
# ============================================================================

class JYAudioCrop:
    """一条音频（可来自节点内上传的文件 / audio 输入 / video 输入）进，四路分轨 + 伴奏出。

    内部流程：取音轨 → htdemucs 分离 → 按统一时间区间裁剪 → 输出裁剪后的分轨与伴奏。
    分离结果按音频内容缓存在内存里，同一首歌反复调整区间不会重复跑模型。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "source": (["uploaded_file", "audio", "video"], {
                    "default": "uploaded_file",
                    "tooltip": "音频来源：uploaded_file = 节点内上传的音频/视频文件；"
                               "audio = 用 audio 输入；video = 用 video 输入（自动提取音轨）",
                }),
                "file": ("STRING", {
                    "default": "",
                    "tooltip": "已上传的文件名（节点内的上传按钮自动填写，位于 ComfyUI/input 目录）",
                }),
                "start_time": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 36000.0, "step": 0.01,
                    "tooltip": "裁剪区间起点（秒）；可直接在节点面板的进度条上拖拽",
                }),
                "end_time": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 36000.0, "step": 0.01,
                    "tooltip": "裁剪区间终点（秒）；0 = 到音频结尾，超过时长自动截断",
                }),
                "fade_ms": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 1000.0, "step": 1.0,
                    "tooltip": "两端淡入淡出时长（毫秒）；0 = 原样裁剪，5~20 可消除爆音",
                }),
            },
            "optional": {
                "audio": ("AUDIO", {
                    "tooltip": "source = audio 时使用：直接接一条音频",
                }),
                "video": ("VIDEO", {
                    "tooltip": "source = video 时使用：接视频，节点会自动提取音轨",
                }),
                "device": (["auto", "cuda", "mps", "cpu"], {
                    "default": "auto",
                    "tooltip": "分离用的运行设备；auto = 有 CUDA 用 CUDA，其次 MPS，最后 CPU",
                }),
            },
        }

    RETURN_TYPES = ("AUDIO", "AUDIO", "AUDIO", "AUDIO", "AUDIO")
    RETURN_NAMES = ("bass", "drums", "others", "vocals", "instrumental")
    FUNCTION = "crop_audio"
    CATEGORY = "JYImageProcess/音频"
    DESCRIPTION = (
        "三种音频来源（节点内上传文件 / audio 输入 / video 输入）：内部用 Demucs 分离出 "
        "bass / drums / others / vocals，按时间区间裁剪后分别输出，"
        "并输出 bass+drums+others 的伴奏；节点内波形面板可直接拖拽起止点"
    )

    @classmethod
    def VALIDATE_INPUTS(cls, source="uploaded_file", file="", **kwargs):
        if source == "uploaded_file":
            name = (file or "").strip()
            if not name:
                return "模式是「uploaded file」，请先在节点里上传音频或视频"
            try:
                path = folder_paths.get_annotated_filepath(name)
            except Exception:
                path = None
            if not path or not Path(path).is_file():
                return f"找不到文件：{name}，请重新上传"
        return True

    @classmethod
    def IS_CHANGED(cls, source="uploaded_file", file="", **kwargs):
        # 每次都执行：分离有内存缓存兜底，重跑很快；这样面板每次都能拿到最新波形
        return float("NaN")

    def _resolve_source(self, source, file, audio, video):
        """按来源模式拿到 (waveform, sample_rate, 来源说明)。"""
        mode = (source or "uploaded_file").lower()
        if mode == "audio":
            if audio is None:
                raise RuntimeError(
                    "[JYAudioCrop] 模式是「audio」，但 audio 输入端没有连线。"
                    "请接一条音频，或把模式改成「uploaded file」。"
                )
            return (*_waveform_of(audio, "audio 输入"), "audio 输入")
        if mode == "video":
            return (*_audio_from_video(video), "video 输入")
        return (*_load_media_file(file), f"文件 {Path(file).name}")

    def crop_audio(self, source="uploaded_file", file="", start_time=0.0, end_time=0.0,
                   fade_ms=0.0, audio=None, video=None, device="auto"):
        started = time.time()
        waveform, sample_rate, origin = self._resolve_source(source, file, audio, video)
        _say(f"音频来源：{origin}（{waveform.shape[-1] / float(sample_rate):.2f}s / {sample_rate}Hz）")
        if waveform.shape[0] > 1:
            _say(f"输入是 {waveform.shape[0]} 条批处理音频，只处理第一条")
            waveform = waveform[:1]

        total_samples = waveform.shape[-1]
        if total_samples <= 0:
            raise RuntimeError("[JYAudioCrop] 输入音频为空")
        duration = total_samples / float(sample_rate)

        # ---- 1. 分离（同一首歌命中内存缓存则跳过） -------------------------
        key = _audio_fingerprint(waveform, sample_rate)
        stems = _cache_get(key)
        cached = stems is not None
        if cached:
            _say(f"分轨命中缓存（{duration:.2f}s / {sample_rate}Hz），跳过分离")
        else:
            pbar = ProgressBar(100)
            repo_dir = _ensure_model_repo()
            run_device = _resolve_device(device)
            _say(
                f"开始分离：{duration:.2f}s / {sample_rate}Hz / {waveform.shape[1]}ch "
                f"/ {run_device}（首次会先下载模型）"
            )
            stems = _separate(waveform, sample_rate, run_device, repo_dir, pbar)
            _cache_put(key, stems)
            _say(f"分离完成，用时 {time.time() - started:.1f}s")

        # ---- 2. 对齐到输入采样率与长度 -------------------------------------
        aligned = {}
        for name in STEM_KEYS:
            stem = _resample(stems[name], MODEL_SAMPLE_RATE, sample_rate)
            aligned[name] = _fit_length(stem[None, ...], total_samples)[0]

        # ---- 3. 裁剪 --------------------------------------------------------
        start = max(0.0, float(start_time))
        end = float(end_time)
        if end <= 0:
            end = duration
        end = min(duration, end)
        if end - start <= 0:
            raise RuntimeError(
                f"[JYAudioCrop] 裁剪区间无效：{start:.3f}s ~ {end:.3f}s"
                f"（音频长度 {duration:.3f}s）"
            )

        fade = int(round(max(0.0, float(fade_ms)) / 1000.0 * sample_rate))
        cropped = {
            name: _crop(aligned[name], start, end, sample_rate, fade) for name in STEM_KEYS
        }

        instrumental = cropped[BACKING_KEYS[0]].clone()
        for name in BACKING_KEYS[1:]:
            instrumental += cropped[name]

        # ---- 4. 预览数据 ----------------------------------------------------
        try:
            preview = _build_preview(waveform, sample_rate, key)
        except Exception as exc:  # 预览失败不影响输出
            _say(f"预览生成失败（不影响输出）：{exc}")
            preview = None

        _say(
            f"音频裁剪：{start:.3f}s ~ {end:.3f}s（{end - start:.3f}s / {sample_rate}Hz）"
            + (f" fade={int(fade_ms)}ms" if fade > 0 else "")
            + f" 用时 {time.time() - started:.1f}s"
        )

        def pack(tensor):
            return {"waveform": tensor[None, ...], "sample_rate": sample_rate}

        outputs = tuple(pack(cropped[name]) for name in STEM_KEYS) + (pack(instrumental),)

        if preview is None:
            return outputs
        preview["cached"] = cached
        preview["elapsed"] = round(time.time() - started, 2)
        return {"ui": {"jy_audio": [preview]}, "result": outputs}


JY_AUDIO_NODE_CLASSES = {
    "JYAudioCrop": JYAudioCrop,
}

JY_AUDIO_NODE_DISPLAY_NAMES = {
    "JYAudioCrop": "JY 音频分离裁剪",
}
