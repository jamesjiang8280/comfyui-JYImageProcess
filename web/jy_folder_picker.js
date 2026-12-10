// JYLoadImagesFromFolder - folder picker + folder/subfolder tree preview.
// Manual input, system native folder dialog, and a tree of the selected folder
// and its subfolders (image counts per folder, no image thumbnails).

const { app } = window.comfyAPI.app;

const NODE_NAME = "JYLoadImagesFromFolder";

function styleButton(btn) {
  btn.style.cssText =
    "padding:3px 8px;border:1px solid #3a3a3a;border-radius:5px;background:#2a2a2a;" +
    "color:#ddd;font-size:11px;cursor:pointer;white-space:nowrap;";
  btn.addEventListener("mouseenter", () => (btn.style.background = "#343434"));
  btn.addEventListener("mouseleave", () => (btn.style.background = "#2a2a2a"));
}

function setup(node) {
  const folderWidget = node.widgets?.find((w) => w.name === "folder_path");
  const subWidget = node.widgets?.find((w) => w.name === "include_subfolders");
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

  const tree = document.createElement("div");
  tree.style.cssText =
    "flex:1 1 auto;min-height:0;overflow:auto;padding:0;background:transparent;";

  const status = document.createElement("div");
  status.style.cssText =
    "font-size:10px;color:#9a9a9a;line-height:1.35;white-space:nowrap;overflow:hidden;" +
    "text-overflow:ellipsis;flex:0 0 auto;";
  status.textContent = "请选择文件夹";

  box.append(header, tree, status);

  node.addDOMWidget("folder_tree_preview", "jy_folder_tree", box, {
    serialize: false,
    hideOnZoom: false,
    margin: 0,
    getMinHeight: () => 160,
    getMaxHeight: () => 100000,
  });

  const width = Math.max(node.size?.[0] ?? 0, 460);
  const height = Math.max(node.size?.[1] ?? 0, 420);
  node.setSize([width, height]);

  let totalImages = 0;

  function placeholder(text) {
    const div = document.createElement("div");
    div.textContent = text;
    div.style.cssText = "font-size:10px;color:#777;padding:6px 4px;";
    return div;
  }

  function renderTree(root) {
    tree.innerHTML = "";
    totalImages = 0;
    if (!root) {
      tree.appendChild(placeholder("请选择文件夹"));
      return;
    }
    const addNode = (item, depth) => {
      totalImages += item.images || 0;
      const row = document.createElement("div");
      row.style.cssText =
        `display:flex;gap:6px;align-items:center;padding:2px 4px;padding-left:${4 + depth * 14}px;` +
        "font-size:11px;color:#ddd;white-space:nowrap;overflow:hidden;";
      const name = document.createElement("span");
      name.textContent = `${depth === 0 ? "📂" : "📁"} ${item.name}`;
      name.title = item.path;
      name.style.cssText = "overflow:hidden;text-overflow:ellipsis;";
      const count = document.createElement("span");
      count.textContent = item.images ? `${item.images} 张` : "";
      count.style.cssText = "margin-left:auto;flex:0 0 auto;font-size:10px;color:#ffb347;";
      row.append(name, count);
      tree.appendChild(row);
      (item.children || []).forEach((child) => addNode(child, depth + 1));
    };
    addNode(root, 0);
  }

  function updateStatus() {
    const sub = Boolean(subWidget?.value);
    status.textContent =
      `${totalImages} 张图片 · ` + (sub ? "包含子文件夹" : "不含子文件夹");
  }

  async function loadTree() {
    const folder = String(folderWidget.value || "").trim();
    pathLabel.textContent = folder || "未选择文件夹";
    pathLabel.title = folder;
    if (!folder) {
      renderTree(null);
      status.textContent = "请选择文件夹";
      return;
    }
    status.textContent = "扫描中…";
    try {
      const resp = await fetch(`/jy/folder_tree?folder=${encodeURIComponent(folder)}`);
      const data = await resp.json().catch(() => ({}));
      if (data.error) {
        renderTree(null);
        status.textContent = `扫描失败：${data.error}`;
        return;
      }
      renderTree(data.root);
      updateStatus();
      node.setDirtyCanvas?.(true, true);
    } catch (err) {
      renderTree(null);
      status.textContent = `扫描失败：${err}`;
    }
  }

  function setFolder(folder) {
    folderWidget.value = folder;
    folderWidget.callback?.(folder);
    loadTree();
  }

  async function chooseNative() {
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
    alert("无法打开系统文件夹选择框，请手动输入文件夹绝对路径。");
  }

  btnFolder.onclick = chooseNative;

  if (folderWidget.inputEl) {
    folderWidget.inputEl.addEventListener("change", () => loadTree());
  }

  if (subWidget) {
    const original = subWidget.callback;
    subWidget.callback = function () {
      updateStatus();
      return original?.apply(this, arguments);
    };
  }

  node.__jyFolderTreeRefresh = loadTree;
  setTimeout(loadTree, 0);
}

app.registerExtension({
  name: "JYImageProcess.FolderPicker",
  async nodeCreated(node) {
    if (node.type !== NODE_NAME) return;
    try {
      setup(node);
    } catch (err) {
      console.warn("[jy] folder tree UI failed:", err);
    }
  },
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_NAME) return;
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const result = onConfigure?.apply(this, arguments);
      setTimeout(() => this.__jyFolderTreeRefresh?.(), 0);
      return result;
    };
  },
});
