# -*- coding: utf-8 -*-
"""
JY 音频节点
===========

1. JYAudioCrop —— 音频区间裁剪（分轨）
   接收分轨（FL Audio Separation 等）输出的 bass / drums / others / vocals，
   按统一时间区间裁剪，分别输出每一条裁剪后的分轨，并额外输出
   「bass + drums + others」的合并音频（即去掉人声的伴奏）。

AUDIO 类型沿用 ComfyUI 原生格式：{"waveform": (B, C, N) float32, "sample_rate": int}
"""

import math

import torch


CATEGORY = "JYImageProcess/音频"

# 分轨输入顺序：决定参考采样率与参考批次的取值优先级
STEM_KEYS = ("bass", "drums", "others", "vocals")
# 参与「伴奏」合并的分轨（不含 vocals）
BACKING_KEYS = ("bass", "drums", "others")


def _say(message):
    print("[JYImageProcess] " + message)


# ============================================================================
# 工具函数：AUDIO 字典的读取与处理
# ============================================================================

def _waveform_of(audio, name):
    """取出 (B, C, N) float32 波形与采样率；未连接时返回 (None, None)。"""
    if audio is None:
        return None, None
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


def _resample(waveform, src_rate, dst_rate):
    """线性重采样到目标采样率（只在采样率不一致时调用）。"""
    if src_rate == dst_rate or waveform.shape[-1] == 0:
        return waveform
    length = max(1, int(round(waveform.shape[-1] * float(dst_rate) / float(src_rate))))
    return torch.nn.functional.interpolate(
        waveform, size=length, mode="linear", align_corners=False
    )


def _match_channels(waveform, channels):
    """把声道数对齐到 channels（单声道升混 / 多声道降为单声道 / 其余循环补齐）。"""
    current = waveform.shape[1]
    if current == channels:
        return waveform
    if current == 1:
        return waveform.repeat(1, channels, 1)
    if channels == 1:
        return waveform.mean(dim=1, keepdim=True)
    if current < channels:
        repeat = math.ceil(channels / current)
        return waveform.repeat(1, repeat, 1)[:, :channels, :]
    return waveform[:, :channels, :]


def _match_batch(waveform, batch):
    """把批次对齐到 batch（只重复单批次，避免合并时形状不匹配）。"""
    if waveform.shape[0] == batch:
        return waveform
    if waveform.shape[0] == 1:
        return waveform.repeat(batch, 1, 1)
    return waveform[:batch]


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
# 节点：JYAudioCrop — 音频区间裁剪（分轨）
# ============================================================================

class JYAudioCrop:
    """按时间区间裁剪分轨音频，并输出去掉人声的伴奏（bass + drums + others）。

    输入四路分轨都是可选的：接哪几路就裁哪几路，没接的输出静音；
    只要接了任意一路，采样率与声道数会以参考分轨为准自动对齐。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "start_time": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 36000.0, "step": 0.01,
                    "tooltip": "裁剪区间起点（秒）",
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
                "bass": ("AUDIO", {"tooltip": "分轨：贝斯（bass / buss）"}),
                "drums": ("AUDIO", {"tooltip": "分轨：鼓"}),
                "others": ("AUDIO", {"tooltip": "分轨：其他乐器"}),
                "vocals": ("AUDIO", {"tooltip": "分轨：人声"}),
            },
        }

    RETURN_TYPES = ("AUDIO", "AUDIO", "AUDIO", "AUDIO", "AUDIO")
    RETURN_NAMES = ("bass", "drums", "others", "vocals", "instrumental")
    FUNCTION = "crop_audio"
    CATEGORY = "JYImageProcess/音频"
    DESCRIPTION = (
        "按时间区间裁剪分轨音频：分别输出 bass / drums / others / vocals，"
        "并输出去掉人声的伴奏（bass + drums + others）"
    )

    def crop_audio(self, start_time=0.0, end_time=0.0, fade_ms=0.0,
                   bass=None, drums=None, others=None, vocals=None):
        inputs = {"bass": bass, "drums": drums, "others": others, "vocals": vocals}

        parsed = {}
        for name in STEM_KEYS:
            waveform, rate = _waveform_of(inputs[name], name)
            if waveform is not None:
                parsed[name] = (waveform, rate)
        if not parsed:
            raise RuntimeError(
                "[JYAudioCrop] 没有连接任何音频输入：请至少连接 "
                "bass / drums / others / vocals 中的一路"
            )

        # 参考分轨：决定采样率、声道数与批次
        ref_name = next(k for k in STEM_KEYS if k in parsed)
        ref_waveform, sample_rate = parsed[ref_name]
        duration = ref_waveform.shape[-1] / float(sample_rate)
        batch = max(w.shape[0] for w, _ in parsed.values())
        channels = max(w.shape[1] for w, _ in parsed.values())

        # 统一时间区间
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

        # 逐路裁剪（采样率 / 声道 / 批次先对齐到参考）
        cropped = {}
        for name, (waveform, rate) in parsed.items():
            waveform = _resample(waveform, rate, sample_rate)
            waveform = _match_channels(waveform, channels)
            waveform = _match_batch(waveform, batch)
            cropped[name] = _crop(waveform, start, end, sample_rate, fade)

        length = next(iter(cropped.values())).shape[-1]
        silence = torch.zeros((batch, channels, length), dtype=torch.float32)

        # 伴奏 = bass + drums + others（未连接的分轨按静音处理）
        instrumental = torch.zeros_like(silence)
        for name in BACKING_KEYS:
            instrumental += cropped.get(name, silence)

        _say(
            f"音频裁剪：{start:.3f}s ~ {end:.3f}s（{(end - start):.3f}s / "
            f"{sample_rate}Hz / {channels}ch / batch={batch}）"
            f" 分轨：{', '.join(k for k in STEM_KEYS if k in cropped)}"
            + (f" fade={int(fade_ms)}ms" if fade > 0 else "")
        )

        def pack(tensor):
            return {"waveform": tensor, "sample_rate": sample_rate}

        outputs = tuple(
            pack(cropped[name] if name in cropped else silence.clone()) for name in STEM_KEYS
        )
        return outputs + (pack(instrumental),)


JY_AUDIO_NODE_CLASSES = {
    "JYAudioCrop": JYAudioCrop,
}

JY_AUDIO_NODE_DISPLAY_NAMES = {
    "JYAudioCrop": "JY 音频区间裁剪（分轨）",
}
