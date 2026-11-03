# -*- coding: utf-8 -*-
"""
JYImageProcess
==============

ComfyUI 自定义节点集合，包含：

1. JY 文件夹图片加载器（JYLoadImagesFromFolder）
   - 选择某个文件夹，读取整个文件夹里的图片，逐张输入工作流
   - 显示已加载图片数量（count）
   - 预览当前图片（preview_index），并提示「当前是第几张 / 还剩余几张」
   - 一次性将所有图片加载到内存列表，支持在节点中排除（删除）指定索引的图片
   - 当文件夹内图片尺寸不一致时，以最大尺寸为画布居中填充（原图不缩放），
     安全组成 IMAGE batch，避免 "all input arrays must have the same shape" 报错

2. Image Save JPG (with date folder)（ImageSaveJPG）
   - 始终使用 ComfyUI 服务器自身配置的输出目录
   - 默认保存为 JPG，可配置质量 / DPI / 优化
   - 支持按日期自动建立子文件夹

作者：为本机 ComfyUI 工作流定制
"""

import os
import re
import json
import time

import numpy as np
from PIL import Image

import folder_paths


# ============================================================================
# 工具函数
# ============================================================================

_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".tif"}


def _list_image_files(folder_path):
    """返回文件夹中所有图片文件名（已排序，仅文件名不含路径）。"""
    files = []
    try:
        entries = os.listdir(folder_path)
    except FileNotFoundError:
        return files
    for name in entries:
        full = os.path.join(folder_path, name)
        if not os.path.isfile(full):
            continue
        ext = os.path.splitext(name)[1].lower()
        if ext in _IMAGE_EXTENSIONS:
            files.append(name)
    files.sort()
    return files


def _parse_exclude_indices(exclude_str, total):
    """把逗号分隔的索引字符串解析为整数集合，越界索引会被忽略。

    支持单个索引（如 "0,2,5"）与区间（如 "2-5"）。
    """
    result = set()
    if not exclude_str or not exclude_str.strip():
        return result
    for part in exclude_str.split(","):
        part = part.strip()
        if not part:
            continue
        if part.isdigit():
            idx = int(part)
            if 0 <= idx < total:
                result.add(idx)
        else:
            m = re.match(r"^(\d+)\s*-\s*(\d+)$", part)
            if m:
                start, end = int(m.group(1)), int(m.group(2))
                for i in range(start, end + 1):
                    if 0 <= i < total:
                        result.add(i)
    return result


def _load_image_rgb(file_path):
    """加载单张图片为 RGB 的 numpy 数组，值范围 0~1，shape (H, W, 3)。"""
    img = Image.open(file_path).convert("RGB")
    arr = np.array(img).astype(np.float32) / 255.0
    return arr


def _save_temp_preview(arr, temp_dir, name="jy_folder_preview.jpg"):
    """把 (H, W, 3) 的 0~1 数组保存为临时 JPG，用于 ComfyUI UI 预览。"""
    img = Image.fromarray(np.clip(arr * 255.0, 0, 255).astype(np.uint8))
    path = os.path.join(temp_dir, name)
    img.save(path, format="JPEG", quality=95)
    return path


# ============================================================================
# 节点：JYLoadImagesFromFolder — 文件夹图片批量加载器
# ============================================================================

class JYLoadImagesFromFolder:
    """
    从指定文件夹一次性加载所有图片到内存，形成 IMAGE batch 逐张输入工作流。
    """

    def __init__(self):
        self.temp_dir = folder_paths.get_temp_directory()

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "folder_path": ("STRING", {
                    "default": "",
                    "tooltip": "要加载图片的文件夹路径（绝对路径）。",
                }),
                "exclude_indices": ("STRING", {
                    "default": "",
                    "tooltip": "要排除（删除）的图片索引，逗号分隔，如 0,2,5；支持范围如 2-5。留空表示不排除。",
                }),
                "preview_index": ("INT", {
                    "default": 0,
                    "min": 0,
                    "step": 1,
                    "tooltip": "当前预览第几张图片（从 0 开始），用于节点 UI 预览与进度提示。",
                }),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
            },
        }

    RETURN_TYPES = ("IMAGE", "INT", "INT", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("images", "count", "current_index", "current_filename", "progress", "remaining")
    FUNCTION = "load_images"
    OUTPUT_NODE = True
    CATEGORY = "JYImageProcess/图像"
    DESCRIPTION = (
        "从指定文件夹一次性加载所有图片到内存，作为 IMAGE batch 输出。\n"
        "节点 UI 显示已加载数量、当前预览图、当前是第几张、还剩余几张。\n"
        "可通过 exclude_indices 排除（删除）不需要的图片。"
    )

    def load_images(self, folder_path, exclude_indices="", preview_index=0,
                    prompt=None, extra_pnginfo=None):
        # 验证文件夹路径
        if not folder_path or not folder_path.strip():
            raise RuntimeError("[JYLoadImagesFromFolder] 文件夹路径为空，请指定一个有效的文件夹。")

        folder_path = folder_path.strip()
        if not os.path.isdir(folder_path):
            raise RuntimeError(
                "[JYLoadImagesFromFolder] 文件夹路径不存在或不是目录: %s" % folder_path
            )

        # 列出所有图片文件
        all_files = _list_image_files(folder_path)
        total_files = len(all_files)
        if total_files == 0:
            raise RuntimeError(
                "[JYLoadImagesFromFolder] 文件夹中未发现任何图片文件: %s" % folder_path
            )

        # 解析要排除的索引
        exclude_set = _parse_exclude_indices(exclude_indices, total_files)

        # 构建有效列表（原始索引, 文件名）
        valid_entries = [(i, name) for i, name in enumerate(all_files) if i not in exclude_set]
        count = len(valid_entries)
        if count == 0:
            raise RuntimeError(
                "[JYLoadImagesFromFolder] 排除指定索引后没有剩余图片，请调整 exclude_indices。"
            )

        # 限制 preview_index 到有效范围
        preview_index = max(0, min(int(preview_index), count - 1))

        # 一次性加载所有图片到内存，保持原图尺寸，不做任何缩放。
        # 若各图片尺寸不一致，以文件夹内最大的 H×W 为画布，把小图居中
        # 黑边填充到同一尺寸，原图内容原样保留（不缩放、不变形），从而
        # 可以安全地用 np.stack 组成 IMAGE batch，避免
        #   ValueError: all input arrays must have the same shape
        images = []
        max_h = 0
        max_w = 0
        for _, fname in valid_entries:
            fpath = os.path.join(folder_path, fname)
            try:
                arr = _load_image_rgb(fpath)
            except Exception as e:
                raise RuntimeError(
                    "[JYLoadImagesFromFolder] 无法读取图片 %s: %s" % (fname, e)
                )
            images.append(arr)
            h, w = arr.shape[0], arr.shape[1]
            if h > max_h:
                max_h = h
            if w > max_w:
                max_w = w

        # 把各图居中填充到 (max_h, max_w, 3)，不足部分补黑色
        padded_images = []
        for arr in images:
            h, w = arr.shape[0], arr.shape[1]
            if h == max_h and w == max_w:
                padded_images.append(arr)
                continue
            canvas = np.zeros((max_h, max_w, 3), dtype=np.float32)
            top = (max_h - h) // 2
            left = (max_w - w) // 2
            canvas[top:top + h, left:left + w, :] = arr
            padded_images.append(canvas)
        images = padded_images

        # 堆叠为 ComfyUI IMAGE batch (B, H, W, C)，值范围 0~1 float32
        batch = np.stack(images, axis=0)

        # 当前预览信息
        current_index = preview_index
        current_filename = valid_entries[current_index][1]
        remaining = count - current_index - 1
        progress = "第 %d 张 / 共 %d 张" % (current_index + 1, count)
        remaining_text = "还剩余 %d 张" % remaining

        # UI 预览：保存当前预览图到 temp 目录，ComfyUI 会在节点右侧显示
        try:
            preview_path = _save_temp_preview(images[current_index], self.temp_dir)
            ui_images = [{
                "filename": os.path.basename(preview_path),
                "subfolder": "",
                "type": "temp",
            }]
        except Exception:
            ui_images = []

        return {
            "ui": {"images": ui_images},
            "result": (
                batch,
                count,
                current_index,
                current_filename,
                progress,
                remaining_text,
            ),
        }

    @classmethod
    def IS_CHANGED(cls, folder_path, exclude_indices="", preview_index=0):
        """文件夹内容变化时触发重新执行（用于缓存控制）。"""
        if not folder_path or not os.path.isdir(folder_path):
            return float("NaN")
        try:
            mtime = os.path.getmtime(folder_path)
            files = _list_image_files(folder_path)
            return float(mtime) + len(files) * 1e-6
        except Exception:
            return float("NaN")

    @classmethod
    def VALIDATE_INPUTS(cls, folder_path, exclude_indices="", preview_index=0):
        """验证输入。"""
        if not folder_path or not folder_path.strip():
            return "文件夹路径为空，请指定一个有效的文件夹。"
        if not os.path.isdir(folder_path.strip()):
            return "文件夹路径不存在或不是目录: %s" % folder_path
        return True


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
        results = []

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

            results.append({
                "filename": file_name,
                "subfolder": sub,
                "type": self.type,
            })

            if overwrite != "true":
                counter += 1

        return {"ui": {"images": results}, "result": (images,)}


# ============================================================================
# 节点注册
# ============================================================================

NODE_CLASS_MAPPINGS = {
    "JYLoadImagesFromFolder": JYLoadImagesFromFolder,
    "ImageSaveJPG": ImageSaveJPG,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "JYLoadImagesFromFolder": "JY 文件夹图片加载器",
    "ImageSaveJPG": "图像保存 JPG",
}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
