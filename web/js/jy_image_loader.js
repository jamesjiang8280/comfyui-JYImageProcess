// Image picker for "JY 图片加载器（文件夹）" (JYLoadImageFromFolder).
//
// Adds an in-node folder browser + thumbnail grid on top of the Python node:
//   - pick any server-side folder (not limited to ComfyUI's input dir),
//   - only image files in that folder are listed (subfolders and other files ignored),
//   - click a thumbnail to select the image; the file is loaded in place.

const { app } = window.comfyAPI.app;

const NODE_NAME = "JYLoadImageFromFolder";
const NODE_DISPLAY = "JY 图片加载器（文件夹）";

const findWidget = (node, name) => node.widgets?.find((w) => w.name === name);

function styleButton(btn) {
  btn.style.cssText =
    "padding:4px 8px;border:1px solid #3a3a3a;border-radius:5px;background:#2a2a2a;" +
    "color:#ddd;font-size:11px;cursor:pointer;white-space:nowrap;";
  btn.addEventListener("mouseenter", () => (btn.style.background = "#343434"));
  btn.addEventListener("mouseleave", () => (btn.style.background = "#2a2a2a"));
}

function setup(node) {
  const folderWidget = findWidget(node, "folder_path");
  const imageWidget = findWidget(node, "image");
  if (!folderWidget) return;

  const box = document.createElement("div");
  box.style.cssText =
    "display:flex;flex-direction:column;gap:6px;padding:6px;background:#151515;" +
    "border-radius:0 0 8px 8px;box-sizing:border-box;width:100%;height:100%;min-height:0;";

  const header = document.createElement("div");
  header.style.cssText = "display:flex;gap:6px;align-items:center;flex:0 0 auto;";

  const pathLabel = document.createElement("div");
  pathLabel.style.cssText =
    "flex:1;font-size:10px;color:#9a9a9a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
  pathLabel.textContent = "未选择文件夹";

  const btnFolder = document.createElement("button");
  btnFolder.textContent = "📁 选择文件夹";
  styleButton(btnFolder);
  header.append(pathLabel, btnFolder);

  const grid = document.createElement("div");
  grid.style.cssText =
    "display:grid;grid-template-columns:repeat(4,1fr);gap:4px;flex:1 1 auto;min-height:0;" +
    "overflow:auto;padding:0;background:transparent;align-content:start;";

  const status = document.createElement("div");
  status.style.cssText =
    "font-size:10px;color:#9a9a9a;line-height:1.35;white-space:nowrap;overflow:hidden;" +
    "text-overflow:ellipsis;flex:0 0 auto;";
  status.textContent = "请选择文件夹";

  box.append(header, grid, status);

  node.addDOMWidget("image_picker", "jy_image_picker", box, {
    serialize: false,
    hideOnZoom: false,
    margin: 0,
    getMinHeight: () => 140,
    getMaxHeight: () => 100000,
  });

  const width = Math.max(node.size?.[0] ?? 0, 460);
  const height = Math.max(node.size?.[1] ?? 0, 620);
  node.setSize([width, height]);

  let currentFolder = "";
  let currentImage = "";

  function highlight(name) {
    for (const cell of grid.children) {
      if (!cell.dataset || !cell.dataset.name) continue;
      cell.style.borderColor = cell.dataset.name === name ? "#ffb347" : "transparent";
    }
  }

  function selectImage(name) {
    currentImage = name || "";
    if (imageWidget) {
      imageWidget.value = currentImage;
      imageWidget.callback?.(currentImage);
    }
    highlight(currentImage);
    status.textContent = currentImage ? `已选择：${currentImage}` : "请选择图片";
    node.setDirtyCanvas?.(true, true);
  }

  function render(items) {
    grid.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("div");
      empty.textContent = "该文件夹中没有图片文件";
      empty.style.cssText = "grid-column:1/-1;font-size:10px;color:#777;padding:8px;";
      grid.appendChild(empty);
      return;
    }
    for (const item of items) {
      const cell = document.createElement("div");
      cell.dataset.name = item.name;
      cell.style.cssText =
        "position:relative;cursor:pointer;border:2px solid transparent;border-radius:5px;" +
        "overflow:hidden;background:#000;";
      const img = document.createElement("img");
      img.src = item.thumb;
      img.loading = "lazy";
      img.style.cssText = "width:100%;height:84px;object-fit:cover;display:block;";
      const label = document.createElement("div");
      label.textContent = item.name;
      label.title = `${item.name}（${item.width}×${item.height}）`;
      label.style.cssText =
        "font-size:9px;color:#ccc;padding:2px 3px;white-space:nowrap;overflow:hidden;" +
        "text-overflow:ellipsis;background:rgba(0,0,0,.65);";
      cell.append(img, label);
      cell.onclick = () => selectImage(item.name);
      grid.appendChild(cell);
    }
    highlight(currentImage);
  }

  async function loadImages() {
    const folder = String(folderWidget.value || "").trim();
    currentFolder = folder;
    pathLabel.textContent = folder || "未选择文件夹";
    pathLabel.title = folder;
    if (!folder) {
      render([]);
      status.textContent = "请先选择文件夹";
      return;
    }
    status.textContent = "扫描中…";
    try {
      const resp = await fetch(`/jy/list_images?folder=${encodeURIComponent(folder)}`);
      const data = await resp.json().catch(() => ({}));
      if (data.error) {
        render([]);
        status.textContent = `扫描失败：${data.error}`;
        return;
      }
      const items = data.images || [];
      if (imageWidget) {
        imageWidget.options = imageWidget.options || {};
        imageWidget.options.values = items.length ? items.map((it) => it.name) : [""];
      }
      const saved = String(imageWidget?.value || "").trim();
      currentImage = items.some((it) => it.name === saved) ? saved : "";
      if (imageWidget && imageWidget.value !== currentImage) imageWidget.value = currentImage;
      render(items);
      status.textContent = `共 ${items.length} 张图片` + (currentImage ? ` · 已选 ${currentImage}` : "");
      node.setDirtyCanvas?.(true, true);
    } catch (err) {
      status.textContent = `扫描失败：${err}`;
    }
  }

  function setFolder(folder) {
    folderWidget.value = folder;
    folderWidget.callback?.(folder);
    loadImages();
  }

  function openBrowser() {
    const overlay = document.createElement("div");
    overlay.style.cssText =
      "position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,.55);" +
      "display:flex;align-items:center;justify-content:center;";

    const panel = document.createElement("div");
    panel.style.cssText =
      "width:min(560px,90vw);height:min(70vh,560px);display:flex;flex-direction:column;" +
      "background:#1e1e1e;border:1px solid #444;border-radius:10px;overflow:hidden;";

    const title = document.createElement("div");
    title.textContent = "选择图片文件夹";
    title.style.cssText = "padding:10px 12px;font-size:13px;color:#eee;border-bottom:1px solid #333;";

    const pathRow = document.createElement("div");
    pathRow.style.cssText = "display:flex;gap:6px;align-items:center;padding:8px 12px;";
    const pathText = document.createElement("div");
    pathText.style.cssText =
      "flex:1;font-size:11px;color:#bbb;word-break:break-all;max-height:44px;overflow:auto;";
    const btnUp = document.createElement("button");
    btnUp.textContent = "上一级";
    styleButton(btnUp);
    pathRow.append(pathText, btnUp);

    const list = document.createElement("div");
    list.style.cssText = "flex:1;overflow:auto;padding:0 8px 8px;";

    const foot = document.createElement("div");
    foot.style.cssText =
      "display:flex;gap:8px;justify-content:flex-end;padding:10px 12px;border-top:1px solid #333;";
    const btnCancel = document.createElement("button");
    btnCancel.textContent = "取消";
    const btnOk = document.createElement("button");
    btnOk.textContent = "选择此文件夹";
    styleButton(btnCancel);
    styleButton(btnOk);
    foot.append(btnCancel, btnOk);

    panel.append(title, pathRow, list, foot);
    overlay.appendChild(panel);
    document.body.appendChild(overlay);

    let currentPath = "";
    let parentPath = null;

    function addRow(text, onClick) {
      const row = document.createElement("div");
      row.textContent = text;
      row.style.cssText =
        "padding:7px 10px;font-size:12px;color:#ddd;cursor:pointer;border-radius:5px;" +
        "white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
      row.addEventListener("mouseenter", () => (row.style.background = "#2b2b2b"));
      row.addEventListener("mouseleave", () => (row.style.background = "transparent"));
      row.onclick = onClick;
      list.appendChild(row);
    }

    async function nav(path) {
      try {
        const resp = await fetch(`/jy/browse?path=${encodeURIComponent(path || "")}`);
        const data = await resp.json().catch(() => ({}));
        currentPath = data.path || "";
        parentPath = data.parent || null;
        pathText.textContent = currentPath || "（未知路径）";
        list.innerHTML = "";
        if (parentPath) addRow(".. 上一级", () => nav(parentPath));
        for (const name of data.dirs || []) {
          addRow(name, () => nav(`${currentPath}/${name}`));
        }
        if (!list.children.length) {
          const empty = document.createElement("div");
          empty.textContent = "该目录下没有可进入的子文件夹";
          empty.style.cssText = "padding:10px;font-size:11px;color:#777;";
          list.appendChild(empty);
        }
      } catch (err) {
        list.innerHTML = "";
        const errBox = document.createElement("div");
        errBox.textContent = `无法读取目录：${err}`;
        errBox.style.cssText = "padding:10px;font-size:11px;color:#e07b7b;";
        list.appendChild(errBox);
      }
    }

    const close = () => overlay.remove();
    btnUp.onclick = () => parentPath && nav(parentPath);
    btnCancel.onclick = close;
    btnOk.onclick = () => {
      if (currentPath) setFolder(currentPath);
      close();
    };
    overlay.addEventListener("click", (ev) => {
      if (ev.target === overlay) close();
    });

    nav(currentFolder || "");
  }

  btnFolder.onclick = async () => {
    btnFolder.disabled = true;
    btnFolder.textContent = "选择中…";
    let native = null;
    try {
      const resp = await fetch("/jy/choose_folder");
      if (resp.ok) native = await resp.json().catch(() => null);
    } catch (err) {
      native = null;
    }
    btnFolder.disabled = false;
    btnFolder.textContent = "📁 选择文件夹";
    if (native?.path) {
      setFolder(native.path);
      return;
    }
    if (native?.cancelled) return;
    // 系统对话框不可用时回退到内置目录浏览
    openBrowser();
  };

  // 手动输入路径后自动扫描
  if (folderWidget.inputEl) {
    folderWidget.inputEl.addEventListener("change", () => loadImages());
  }

  imageWidget?.addEventListener?.("change", () => highlight(imageWidget.value));

  // 原生下拉框变化时同步高亮
  if (imageWidget) {
    const original = imageWidget.callback;
    imageWidget.callback = function () {
      currentImage = String(imageWidget.value || "");
      highlight(currentImage);
      return original?.apply(this, arguments);
    };
  }

  node.__jyImageRefresh = loadImages;
  node.__jyImageSelect = selectImage;

  setTimeout(() => {
    if (String(folderWidget.value || "").trim()) loadImages();
  }, 0);
}

app.registerExtension({
  name: "jy.imageprocess.image_loader",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_NAME && nodeData.display_name !== NODE_DISPLAY) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      try {
        setup(this);
      } catch (err) {
        console.warn("[jy] image loader UI failed:", err);
      }
      return result;
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const result = onConfigure?.apply(this, arguments);
      setTimeout(() => this.__jyImageRefresh?.(), 0);
      return result;
    };
  },
});
