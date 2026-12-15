// Image picker for "JY 文件夹图片加载器" (JYLoadImageFromFolder).
//
// Folder browser + thumbnail grid with multi-select:
//   - pick any server-side folder (native dialog with built-in browser fallback),
//   - only image files in that folder are listed (subfolders and other files ignored),
//   - click thumbnails to toggle selection; each selected image adds one image_N output.

const { app } = window.comfyAPI.app;

const NODE_NAME = "JYLoadImageFromFolder";
const NODE_DISPLAY = "JY 文件夹图片加载器";
const MAX_IMAGES = 20;

const findWidget = (node, name) => node.widgets?.find((w) => w.name === name);

const FAV_KEY = "jy.imageprocess.favoriteFolders.v1";
const MAX_FAVS = 3;

function loadFavs() {
  try {
    const raw = JSON.parse(localStorage.getItem(FAV_KEY) || "[]");
    return Array.isArray(raw)
      ? raw.filter((f) => f && typeof f.path === "string").slice(0, MAX_FAVS)
      : [];
  } catch (err) {
    return [];
  }
}

function saveFavs(list) {
  try {
    localStorage.setItem(FAV_KEY, JSON.stringify(list.slice(0, MAX_FAVS)));
  } catch (err) {
    /* localStorage 不可用时忽略 */
  }
}

function favoriteName(path) {
  const trimmed = String(path || "").replace(/[\\/]+$/, "");
  const parts = trimmed.split(/[\\/]/);
  return parts[parts.length - 1] || String(path);
}

function styleButton(btn) {
  btn.style.cssText =
    "padding:4px 8px;border:1px solid #3a3a3a;border-radius:5px;background:#2a2a2a;" +
    "color:#ddd;font-size:11px;cursor:pointer;white-space:nowrap;";
  btn.addEventListener("mouseenter", () => (btn.style.background = "#343434"));
  btn.addEventListener("mouseleave", () => (btn.style.background = "#2a2a2a"));
}

function setup(node) {
  const folderWidget = findWidget(node, "folder_path");
  const imagesWidget = findWidget(node, "images");
  if (!folderWidget) return;

  // images 只是持久化选中列表，界面上隐藏
  if (imagesWidget) {
    imagesWidget.hidden = true;
    imagesWidget.computeSize = () => [0, -4];
  }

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

  const btnRefresh = document.createElement("button");
  btnRefresh.textContent = "🔄 刷新";
  styleButton(btnRefresh);

  header.append(pathLabel, btnRefresh, btnFolder);

  const tools = document.createElement("div");
  tools.style.cssText = "display:flex;gap:6px;align-items:center;flex:0 0 auto;";

  const countLabel = document.createElement("div");
  countLabel.style.cssText =
    "flex:1;font-size:10px;color:#9a9a9a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
  countLabel.textContent = "未选择图片";

  const btnAll = document.createElement("button");
  btnAll.textContent = "全选";
  styleButton(btnAll);
  const btnClear = document.createElement("button");
  btnClear.textContent = "清空";
  styleButton(btnClear);
  tools.append(countLabel, btnAll, btnClear);

  const grid = document.createElement("div");
  grid.style.cssText =
    "display:grid;grid-template-columns:repeat(4,1fr);gap:4px;flex:0 0 auto;max-height:230px;min-height:96px;" +
    "overflow:auto;padding:0;background:transparent;align-content:start;";

  const preview = document.createElement("div");
  preview.style.cssText =
    "position:relative;flex:1 1 auto;min-height:140px;background:#0b0b0b;border-radius:6px;" +
    "overflow:hidden;display:flex;align-items:center;justify-content:center;";

  const previewImg = document.createElement("img");
  previewImg.style.cssText = "max-width:100%;max-height:100%;object-fit:contain;display:none;";

  const previewEmpty = document.createElement("div");
  previewEmpty.textContent = "选中图片后在此预览";
  previewEmpty.style.cssText = "font-size:11px;color:#666;";

  const previewLabel = document.createElement("div");
  previewLabel.style.cssText =
    "position:absolute;left:8px;bottom:6px;font-size:10px;color:#ddd;background:rgba(0,0,0,.55);" +
    "padding:2px 6px;border-radius:4px;max-width:calc(100% - 16px);white-space:nowrap;" +
    "overflow:hidden;text-overflow:ellipsis;display:none;";

  const arrowCss =
    "position:absolute;top:50%;transform:translateY(-50%);width:30px;height:46px;display:none;" +
    "align-items:center;justify-content:center;border:0;border-radius:6px;background:rgba(0,0,0,.45);" +
    "color:#fff;font-size:24px;line-height:1;cursor:pointer;z-index:2;";
  const btnPrev = document.createElement("button");
  btnPrev.textContent = "‹";
  btnPrev.style.cssText = arrowCss + "left:6px;";
  const btnNext = document.createElement("button");
  btnNext.textContent = "›";
  btnNext.style.cssText = arrowCss + "right:6px;";

  preview.append(previewImg, previewEmpty, previewLabel, btnPrev, btnNext);

  const status = document.createElement("div");
  status.style.cssText =
    "font-size:10px;color:#9a9a9a;line-height:1.35;white-space:nowrap;overflow:hidden;" +
    "text-overflow:ellipsis;flex:0 0 auto;";
  status.textContent = "请选择文件夹";

  box.append(header, tools, grid, preview, status);

  const domWidget = node.addDOMWidget("image_picker", "jy_image_picker", box, {
    serialize: false,
    hideOnZoom: false,
    margin: 0,
    getMinHeight: () => 170,
    getMaxHeight: () => 100000,
  });

  // 面板宽度跟随节点当前宽度（避免使用缓存的渲染宽度导致面板不贴合右边缘）
  const originalOnDraw = domWidget.options.onDraw;
  domWidget.options.onDraw = function (w) {
    const currentWidth = w.node?.size?.[0];
    if (currentWidth) w.width = currentWidth;
    if (originalOnDraw) originalOnDraw.call(this, w);
  };

  const width = Math.max(node.size?.[0] ?? 0, 460);
  const height = Math.max(node.size?.[1] ?? 0, 660);
  node.setSize([width, height]);

  let currentFolder = "";
  let currentItems = [];
  let selected = [];
  let previewIndex = 0;
  try {
    const saved = JSON.parse(String(imagesWidget?.value || "[]"));
    if (Array.isArray(saved)) selected = saved.map(String).filter(Boolean).slice(0, MAX_IMAGES);
  } catch (err) {
    selected = [];
  }

  function syncWidget() {
    if (!imagesWidget) return;
    imagesWidget.value = JSON.stringify(selected);
    imagesWidget.callback?.(imagesWidget.value);
  }

  // 每个选中图片对应一个 image_N 输出（至少保留 1 个输出槽）
  function syncOutputs() {
    const n = Math.max(1, Math.min(selected.length, MAX_IMAGES));
    const outs = node.outputs || [];
    if (n > outs.length) {
      for (let i = outs.length; i < n; i++) node.addOutput(`image_${i + 1}`, "IMAGE");
    } else if (n < outs.length) {
      for (let i = outs.length - 1; i >= n; i--) {
        try { node.disconnectOutput(i); } catch (e) { /* ignore */ }
        try { node.removeOutput(i); } catch (e) { node.outputs.splice(i, 1); }
      }
    }
    node.setDirtyCanvas?.(true, true);
  }

  function refreshSelectionUI() {
    for (const cell of grid.children) {
      const name = cell.dataset?.name;
      if (!name) continue;
      const idx = selected.indexOf(name);
      cell.style.borderColor = idx >= 0 ? "#ffb347" : "transparent";
      const badge = cell.querySelector(".jy-check");
      if (badge) {
        badge.style.display = idx >= 0 ? "flex" : "none";
        badge.textContent = String(idx + 1);
      }
      const res = cell.querySelector(".jy-res");
      if (res) {
        if (idx >= 0 && cell.dataset.w && cell.dataset.h) {
          res.textContent = `${cell.dataset.w}×${cell.dataset.h}`;
          res.style.display = "block";
        } else {
          res.style.display = "none";
        }
      }
    }
    const n = selected.length;
    countLabel.textContent = n ? `已选 ${n} / ${currentItems.length} 张` : `未选择图片 · 共 ${currentItems.length} 张`;
    status.textContent = n
      ? `已选 ${n} 张 · 输出 ${Math.max(1, Math.min(n, MAX_IMAGES))} 个 image`
      : "点击缩略图多选；每选中一张增加一个输出";
    btnAll.disabled = !currentItems.length;
    btnClear.disabled = !n;
    updatePreview();
  }

  // 大图预览：展示当前选中项，多选时可用左右箭头切换
  function updatePreview() {
    if (!selected.length || !currentFolder) {
      previewImg.style.display = "none";
      previewEmpty.style.display = "block";
      previewLabel.style.display = "none";
      btnPrev.style.display = "none";
      btnNext.style.display = "none";
      return;
    }
    previewIndex = Math.max(0, Math.min(previewIndex, selected.length - 1));
    const name = selected[previewIndex];
    const url = `/jy/image_thumb?folder=${encodeURIComponent(currentFolder)}&name=${encodeURIComponent(name)}&size=1024`;
    if (previewImg.dataset.url !== url) {
      previewImg.dataset.url = url;
      previewImg.src = url;
    }
    previewImg.style.display = "block";
    previewEmpty.style.display = "none";
    previewLabel.style.display = "block";
    const item = currentItems.find((it) => it.name === name);
    const resText = item && item.width ? ` · ${item.width}×${item.height}` : "";
    previewLabel.textContent = `${previewIndex + 1}/${selected.length} · ${name}${resText}`;
    const multi = selected.length > 1;
    btnPrev.style.display = multi ? "flex" : "none";
    btnNext.style.display = multi ? "flex" : "none";
  }

  function toggle(name) {
    const i = selected.indexOf(name);
    if (i >= 0) {
      selected.splice(i, 1);
      if (previewIndex >= selected.length) previewIndex = Math.max(0, selected.length - 1);
    } else {
      if (selected.length >= MAX_IMAGES) {
        status.textContent = `最多选择 ${MAX_IMAGES} 张`;
        return;
      }
      selected.push(name);
      previewIndex = selected.length - 1;
    }
    syncWidget();
    refreshSelectionUI();
    syncOutputs();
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
      cell.dataset.w = item.width || "";
      cell.dataset.h = item.height || "";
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
      const badge = document.createElement("span");
      badge.className = "jy-check";
      badge.style.cssText =
        "display:none;position:absolute;top:3px;right:3px;width:18px;height:18px;border-radius:50%;" +
        "background:#ffb347;color:#111;font:bold 11px/18px sans-serif;text-align:center;" +
        "align-items:center;justify-content:center;box-shadow:0 0 0 2px rgba(0,0,0,.5);";
      const res = document.createElement("span");
      res.className = "jy-res";
      res.style.cssText =
        "display:none;position:absolute;left:3px;top:3px;font-size:9px;color:#fff;" +
        "background:rgba(0,0,0,.62);padding:1px 4px;border-radius:3px;pointer-events:none;";
      cell.append(img, label, badge, res);
      cell.onclick = () => toggle(item.name);
      grid.appendChild(cell);
    }
    refreshSelectionUI();
  }

  async function loadImages() {
    const folder = String(folderWidget.value || "").trim();
    currentFolder = folder;
    pathLabel.textContent = folder || "未选择文件夹";
    pathLabel.title = folder;
    if (!folder) {
      currentItems = [];
      render([]);
      refreshSelectionUI();
      return;
    }
    status.textContent = "扫描中…";
    try {
      const resp = await fetch(`/jy/list_images?folder=${encodeURIComponent(folder)}`);
      const data = await resp.json().catch(() => ({}));
      if (data.error) {
        currentItems = [];
        render([]);
        refreshSelectionUI();
        status.textContent = `扫描失败：${data.error}`;
        return;
      }
      currentItems = data.images || [];
      const names = new Set(currentItems.map((it) => it.name));
      selected = selected.filter((n) => names.has(n)).slice(0, MAX_IMAGES);
      previewIndex = Math.min(previewIndex, Math.max(0, selected.length - 1));
      syncWidget();
      render(currentItems);
      syncOutputs();
      status.textContent = `共 ${currentItems.length} 张图片 · 点击多选`;
      node.setDirtyCanvas?.(true, true);
    } catch (err) {
      status.textContent = `扫描失败：${err}`;
    }
  }

  function setFolder(folder) {
    folderWidget.value = folder;
    folderWidget.callback?.(folder);
    selected = [];
    previewIndex = 0;
    syncWidget();
    loadImages();
  }

  function openBrowser() {
    const overlay = document.createElement("div");
    overlay.style.cssText =
      "position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,.55);" +
      "display:flex;align-items:center;justify-content:center;";

    const panel = document.createElement("div");
    panel.style.cssText =
      "width:min(880px,94vw);height:min(78vh,640px);display:flex;flex-direction:column;" +
      "background:#1e1e1e;border:1px solid #444;border-radius:10px;overflow:hidden;";

    const title = document.createElement("div");
    title.textContent = "选择图片文件夹（可预览图片）";
    title.style.cssText = "padding:10px 12px;font-size:13px;color:#eee;border-bottom:1px solid #333;";

    const pathRow = document.createElement("div");
    pathRow.style.cssText = "display:flex;gap:6px;align-items:center;padding:8px 12px;";
    const pathInput = document.createElement("input");
    pathInput.type = "text";
    pathInput.placeholder = "输入绝对路径后可回车跳转";
    pathInput.style.cssText =
      "flex:1;min-width:0;background:#161616;border:1px solid #3a3a3a;border-radius:6px;" +
      "padding:5px 8px;font-size:11px;color:#ddd;outline:none;";
    pathInput.addEventListener("focus", () => (pathInput.style.borderColor = "#5b8cff"));
    pathInput.addEventListener("blur", () => (pathInput.style.borderColor = "#3a3a3a"));
    const btnGo = document.createElement("button");
    btnGo.textContent = "转到";
    styleButton(btnGo);
    const btnFav = document.createElement("button");
    btnFav.textContent = "⭐ 收藏当前";
    styleButton(btnFav);
    const btnUp = document.createElement("button");
    btnUp.textContent = "上一级";
    styleButton(btnUp);
    pathRow.append(pathInput, btnGo, btnFav, btnUp);

    const body = document.createElement("div");
    body.style.cssText = "display:flex;gap:8px;flex:1;min-height:0;padding:0 12px;";

    const left = document.createElement("div");
    left.style.cssText =
      "width:230px;flex:0 0 230px;overflow:auto;background:#161616;border-radius:6px;padding:4px;";

    const right = document.createElement("div");
    right.style.cssText =
      "flex:1;display:flex;flex-direction:column;gap:6px;min-height:0;min-width:0;";

    const previewBox = document.createElement("div");
    previewBox.style.cssText =
      "position:relative;flex:0 0 46%;min-height:120px;background:#000;border-radius:6px;" +
      "display:flex;align-items:center;justify-content:center;overflow:hidden;";
    const previewImg = document.createElement("img");
    previewImg.style.cssText = "max-width:100%;max-height:100%;object-fit:contain;display:none;";
    const previewHint = document.createElement("div");
    previewHint.textContent = "点击右侧缩略图预览大图";
    previewHint.style.cssText = "font-size:11px;color:#777;";
    const previewLabel = document.createElement("div");
    previewLabel.style.cssText =
      "position:absolute;left:8px;bottom:6px;font-size:10px;color:#ddd;background:rgba(0,0,0,.55);" +
      "padding:2px 6px;border-radius:4px;max-width:calc(100% - 16px);white-space:nowrap;" +
      "overflow:hidden;text-overflow:ellipsis;display:none;";
    previewBox.append(previewImg, previewHint, previewLabel);

    const thumbs = document.createElement("div");
    thumbs.style.cssText =
      "flex:1 1 auto;min-height:0;overflow:auto;display:grid;grid-template-columns:repeat(4,1fr);" +
      "gap:4px;align-content:start;";

    right.append(previewBox, thumbs);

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

    body.append(left, right);
    panel.append(title, pathRow, body, foot);
    overlay.appendChild(panel);
    document.body.appendChild(overlay);

    let currentPath = "";
    let parentPath = null;
    let favs = loadFavs();

    function updateFavButton() {
      const saved = favs.some((f) => f.path === currentPath);
      const full = favs.length >= MAX_FAVS;
      btnFav.textContent = saved ? "★ 已收藏" : "⭐ 收藏当前";
      btnFav.disabled = saved || full;
      btnFav.title = saved
        ? "当前目录已在常用地址中"
        : full
          ? "最多 3 个常用地址，请先移除一个"
          : "把当前目录保存为常用地址";
    }

    function addFavorite() {
      if (!currentPath || favs.some((f) => f.path === currentPath) || favs.length >= MAX_FAVS) return;
      favs.push({ name: favoriteName(currentPath), path: currentPath });
      saveFavs(favs);
      nav(currentPath);
    }

    function addRow(text, onClick) {
      const row = document.createElement("div");
      row.textContent = text;
      row.style.cssText =
        "padding:7px 10px;font-size:12px;color:#ddd;cursor:pointer;border-radius:5px;" +
        "white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
      row.addEventListener("mouseenter", () => (row.style.background = "#2b2b2b"));
      row.addEventListener("mouseleave", () => (row.style.background = "transparent"));
      row.onclick = onClick;
      left.appendChild(row);
    }

    function showPreview(url, name) {
      previewImg.src = url;
      previewImg.style.display = "block";
      previewHint.style.display = "none";
      previewLabel.style.display = "block";
      previewLabel.textContent = name;
    }

    function renderThumbs(items) {
      thumbs.innerHTML = "";
      if (!items.length) {
        const empty = document.createElement("div");
        empty.textContent = "该文件夹下没有图片";
        empty.style.cssText = "grid-column:1/-1;padding:10px;font-size:11px;color:#777;";
        thumbs.appendChild(empty);
        previewImg.style.display = "none";
        previewHint.style.display = "block";
        previewLabel.style.display = "none";
        return;
      }
      for (const item of items) {
        const cell = document.createElement("div");
        cell.style.cssText =
          "cursor:pointer;border-radius:4px;overflow:hidden;background:#000;";
        const img = document.createElement("img");
        img.src = item.thumb;
        img.loading = "lazy";
        img.style.cssText = "width:100%;height:64px;object-fit:cover;display:block;";
        const label = document.createElement("div");
        label.textContent = item.name;
        label.title = item.name;
        label.style.cssText =
          "font-size:9px;color:#bbb;padding:2px 3px;white-space:nowrap;overflow:hidden;" +
          "text-overflow:ellipsis;background:rgba(0,0,0,.6);";
        cell.append(img, label);
        cell.onclick = () => {
          const url = `/jy/image_thumb?folder=${encodeURIComponent(currentPath)}&name=${encodeURIComponent(item.name)}&size=1024`;
          showPreview(url, item.name);
        };
        thumbs.appendChild(cell);
      }
      const firstUrl = `/jy/image_thumb?folder=${encodeURIComponent(currentPath)}&name=${encodeURIComponent(items[0].name)}&size=1024`;
      showPreview(firstUrl, items[0].name);
    }

    function joinPath(base, name) {
      if (!base) return name;
      const sep = base.includes("\\") ? "\\" : "/";
      return base.endsWith("/") || base.endsWith("\\") ? base + name : base + sep + name;
    }

    async function nav(path) {
      try {
        const browseResp = await fetch(`/jy/browse?path=${encodeURIComponent(path || "")}`);
        const data = await browseResp.json().catch(() => ({}));
        currentPath = data.path || "";
        parentPath = data.parent || null;
        pathInput.value = currentPath || "";
        left.innerHTML = "";

        // 常用地址（最多 3 个，localStorage 持久化）
        const favHdr = document.createElement("div");
        favHdr.textContent = "⭐ 常用地址";
        favHdr.style.cssText = "padding:4px 10px;font-size:10px;color:#777;";
        left.appendChild(favHdr);
        if (favs.length) {
          for (const fav of favs) {
            const row = document.createElement("div");
            row.style.cssText = "display:flex;align-items:center;border-radius:5px;padding:0 2px 0 0;";
            row.addEventListener("mouseenter", () => (row.style.background = "#2b2b2b"));
            row.addEventListener("mouseleave", () => (row.style.background = "transparent"));
            const name = document.createElement("div");
            name.textContent = "⭐ " + fav.name;
            name.title = fav.path;
            name.style.cssText =
              "flex:1;padding:6px 4px 6px 10px;font-size:12px;color:#ddd;cursor:pointer;" +
              "white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
            name.onclick = () => nav(fav.path);
            const del = document.createElement("button");
            del.textContent = "×";
            del.title = "移除该常用地址";
            del.style.cssText =
              "border:0;background:transparent;color:#888;font-size:14px;line-height:1;" +
              "cursor:pointer;padding:2px 6px;";
            del.onclick = (ev) => {
              ev.stopPropagation();
              favs = favs.filter((f) => f.path !== fav.path);
              saveFavs(favs);
              nav(currentPath);
            };
            row.append(name, del);
            left.appendChild(row);
          }
        } else {
          const hint = document.createElement("div");
          hint.textContent = "暂无，点击上方「⭐ 收藏当前」添加";
          hint.style.cssText = "padding:4px 10px 6px;font-size:10px;color:#666;";
          left.appendChild(hint);
        }

        if ((data.roots || []).length) {
          const hdr = document.createElement("div");
          hdr.textContent = "根目录 / 磁盘";
          hdr.style.cssText = "padding:4px 10px;font-size:10px;color:#777;";
          left.appendChild(hdr);
        }
        for (const root of data.roots || []) {
          addRow("💾 " + root, () => nav(root));
        }
        if (data.home && data.home !== currentPath) addRow("🏠 主目录", () => nav(data.home));
        if (parentPath) addRow(".. 上一级", () => nav(parentPath));
        for (const name of data.dirs || []) {
          addRow("📁 " + name, () => nav(joinPath(currentPath, name)));
        }
        updateFavButton();
        if (!left.children.length) {
          const empty = document.createElement("div");
          empty.textContent = "该目录下没有可进入的子文件夹";
          empty.style.cssText = "padding:10px;font-size:11px;color:#777;";
          left.appendChild(empty);
        }

        // 用解析后的实际路径取图片（首次打开 path 为空时 browse 会回落到主目录）
        let items = [];
        if (currentPath) {
          try {
            const imagesResp = await fetch(`/jy/list_images?folder=${encodeURIComponent(currentPath)}`);
            const imgData = await imagesResp.json().catch(() => ({}));
            items = imgData.images || [];
          } catch (err) {
            items = [];
          }
        }
        renderThumbs(items);
      } catch (err) {
        left.innerHTML = "";
        thumbs.innerHTML = "";
        const errBox = document.createElement("div");
        errBox.textContent = `无法读取目录：${err}`;
        errBox.style.cssText = "padding:10px;font-size:11px;color:#e07b7b;";
        left.appendChild(errBox);
      }
    }

    const close = () => overlay.remove();
    const go = () => {
      const p = pathInput.value.trim();
      if (p) nav(p);
    };
    pathInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        go();
      }
    });
    btnGo.onclick = go;
    btnFav.onclick = addFavorite;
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

  btnFolder.onclick = () => openBrowser();

  btnRefresh.onclick = async () => {
    const folder = String(folderWidget.value || "").trim();
    if (!folder) {
      status.textContent = "请先选择文件夹";
      return;
    }
    await loadImages();
    status.textContent = `已刷新：共 ${currentItems.length} 张图片 · 点击多选`;
  };

  btnAll.onclick = () => {
    selected = currentItems.slice(0, MAX_IMAGES).map((it) => it.name);
    previewIndex = 0;
    syncWidget();
    refreshSelectionUI();
    syncOutputs();
  };

  btnClear.onclick = () => {
    selected = [];
    previewIndex = 0;
    syncWidget();
    refreshSelectionUI();
    syncOutputs();
  };

  btnPrev.onclick = (ev) => {
    ev.stopPropagation();
    if (selected.length < 2) return;
    previewIndex = (previewIndex - 1 + selected.length) % selected.length;
    updatePreview();
  };

  btnNext.onclick = (ev) => {
    ev.stopPropagation();
    if (selected.length < 2) return;
    previewIndex = (previewIndex + 1) % selected.length;
    updatePreview();
  };

  if (folderWidget.inputEl) {
    folderWidget.inputEl.addEventListener("change", () => loadImages());
  }

  node.__jyImageRefresh = loadImages;
  node.__jyImageSyncOutputs = syncOutputs;

  // 创建时先保留全部输出槽，等工作流连线恢复后再按选中数量裁剪，避免丢失已保存的连线。
  setTimeout(() => {
    if (String(folderWidget.value || "").trim()) loadImages();
    else {
      refreshSelectionUI();
      syncOutputs();
    }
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
