// JYLoadImagesFromFolder - folder picker: manual input + system native folder dialog.
const { app } = window.comfyAPI.app;

app.registerExtension({
  name: "JYImageProcess.FolderPicker",
  async nodeCreated(node) {
    if (node.type !== "JYLoadImagesFromFolder") return;

    const folderPathWidget = node.widgets?.find((w) => w.name === "folder_path");
    if (!folderPathWidget) return;

    const inputEl = folderPathWidget.inputEl || null;
    if (inputEl) inputEl.placeholder = "手动输入路径，或点击按钮选择文件夹";

    const box = document.createElement("div");
    box.style.cssText = "display:flex;gap:6px;align-items:center;padding:2px 0;";

    const btn = document.createElement("button");
    btn.textContent = "📁 选择文件夹";
    btn.style.cssText =
      "padding:3px 8px;border:1px solid #3a3a3a;border-radius:5px;background:#2a2a2a;" +
      "color:#ddd;font-size:11px;cursor:pointer;white-space:nowrap;";
    box.appendChild(btn);

    btn.onclick = async () => {
      btn.disabled = true;
      btn.textContent = "选择中…";
      try {
        const resp = await fetch("/jy/choose_folder");
        const data = await resp.json().catch(() => ({}));
        if (data.path) {
          folderPathWidget.value = data.path;
          folderPathWidget.callback?.(data.path);
          if (inputEl) inputEl.value = data.path;
        }
      } catch (err) {
        alert(`无法打开系统文件夹选择框，请手动输入文件夹绝对路径。\n${err}`);
      } finally {
        btn.disabled = false;
        btn.textContent = "📁 选择文件夹";
      }
    };

    node.addDOMWidget("folder_picker", "jy_folder_picker", box, {
      serialize: false,
      hideOnZoom: false,
      getMinHeight: () => 26,
      getMaxHeight: () => 26,
      getHeight: () => 26,
    });
  },
});
