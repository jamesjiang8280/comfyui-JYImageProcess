// Save-result text display for "图像保存 JPG" (ImageSaveJPG).

const { app } = window.comfyAPI.app;

const NODE_NAME = "ImageSaveJPG";
const NODE_DISPLAY = "图像保存 JPG";

function setup(node) {
  const box = document.createElement("div");
  box.style.cssText =
    "background:#151515;border:1px solid #2a2f3a;border-radius:6px;padding:8px 10px;" +
    "font:11.5px/1.6 ui-monospace,Menlo,Consolas,monospace;color:#cfd6e0;" +
    "white-space:pre-wrap;word-break:break-all;box-sizing:border-box;" +
    "width:100%;height:100%;min-height:0;overflow:auto;";
  box.textContent = "运行后显示保存结果";
  node.__jySaveBox = box;

  const widget = node.addDOMWidget("jy_save_result", "jy_save_result", box, {
    serialize: false,
    hideOnZoom: false,
    margin: 0,
    getMinHeight: () => 64,
    getMaxHeight: () => 100000,
  });

  const originalOnDraw = widget.options.onDraw;
  widget.options.onDraw = function (w) {
    const currentWidth = w.node?.size?.[0];
    if (currentWidth) w.width = currentWidth;
    if (originalOnDraw) originalOnDraw.call(this, w);
  };
}

app.registerExtension({
  name: "jy.imageprocess.image_save",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_NAME && nodeData.display_name !== NODE_DISPLAY) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      try {
        setup(this);
      } catch (err) {
        console.warn("[jy] image save UI failed:", err);
      }
      return result;
    };

    const onExecuted = nodeType.prototype.onExecuted;
    nodeType.prototype.onExecuted = function (message) {
      const result = onExecuted?.apply(this, arguments);
      const texts = message?.text;
      if (this.__jySaveBox && texts) {
        this.__jySaveBox.textContent = Array.isArray(texts) ? texts.join("\n\n") : String(texts);
      }
      return result;
    };
  },
});
