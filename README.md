# JYImageProcess — ComfyUI 自定义节点集合

本节点组包含以下节点：

## 1. JY 文件夹图片加载器（JYLoadImagesFromFolder）

从指定文件夹一次性加载所有图片到内存，作为 IMAGE batch 逐张输入工作流。

### 功能特点

- **选择文件夹加载**：在节点中输入文件夹绝对路径，读取整个文件夹里的所有图片（支持 `.png/.jpg/.jpeg/.webp/.bmp/.gif/.tiff/.tif`）。
- **显示图片数量**：节点输出 `count`（已加载图片总数），可在工作流中查看或连接到其他节点。
- **预览当前图片**：通过 `preview_index` 指定当前预览第几张图片，节点右侧会显示预览图。
- **进度提示**：输出 `progress`（如「第 3 张 / 共 10 张」）和 `remaining`（如「还剩余 7 张」），方便了解当前处理进度。
- **排除（删除）指定图片**：通过 `exclude_indices` 参数，可在加载时排除不要的图片，例如 `0,2,5` 或 `2-5`，不加载到内存中。
- **一次性加载到内存**：所有图片在节点执行时一次性读入内存形成列表，随后逐张输入工作流。

### 输入参数

| 参数 | 类型 | 说明 |
|---|---|---|
| folder_path | STRING | 要加载图片的文件夹绝对路径 |
| exclude_indices | STRING | 要排除（删除）的图片索引，逗号分隔，如 `0,2,5`；支持范围如 `2-5`。留空表示不排除 |
| preview_index | INT | 当前预览第几张图片（从 0 开始），用于节点 UI 预览与进度提示 |

### 输出

| 输出 | 类型 | 说明 |
|---|---|---|
| images | IMAGE | 加载的图片 batch（B, H, W, C），逐张输入工作流 |
| count | INT | 已加载图片总数（扣除排除后） |
| current_index | INT | 当前预览图片的索引（从 0 开始） |
| current_filename | STRING | 当前预览图片的文件名 |
| progress | STRING | 进度提示，如「第 3 张 / 共 10 张」 |
| remaining | STRING | 剩余数量提示，如「还剩余 7 张」 |

### 使用示例

1. 将 `JY 文件夹图片加载器` 节点添加到工作流。
2. 在 `folder_path` 填写图片文件夹的绝对路径，如 `/Users/jamesjiang/Pictures/my_images`。
3. 如需排除某些图片，在 `exclude_indices` 填写索引，如 `0,3` 表示跳过第 1 张和第 4 张。
4. 在 `preview_index` 填写要预览的图片索引，节点右侧会显示该图片预览，并提示「第 X 张 / 共 Y 张」「还剩余 Z 张」。
5. 将 `images` 输出连接到后续工作流节点，逐张处理。

---

## 2. 图像保存 JPG（日期文件夹）（ImageSaveJPG）

原有保存节点，始终使用 ComfyUI 服务器自身配置的输出目录，默认保存为 JPG，支持按日期建立子文件夹。

## 安装

将整个 `JYImageProcess` 文件夹放入 ComfyUI 的 `custom_nodes` 目录，然后**重启 ComfyUI**。

```
ComfyUI/custom_nodes/JYImageProcess/__init__.py
```

节点位于 `JYImageProcess/图像` 分类。
# comfyui-JYImageProcess
