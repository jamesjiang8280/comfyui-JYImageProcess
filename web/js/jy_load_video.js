// 视频加载节点（JY 加载视频 / JY 加载视频 FFmpeg）的前端面板。
//
// 界面结构与「JY 视频取帧参考」保持一致：
//   播放器 → 时间轴（高亮出本次会载入的片段）→ 按钮行 → 状态与提示
//
// 视频来源同样一致：
//   - video 控件是 input 目录里的视频下拉框
//   - 「上传视频」走 /upload/image，上传后自动加入下拉框并载入预览
//   - 「刷新列表」走 /jy/video_list
//   - 预览走 /jy/video_proxy（HEVC 等自动转 H.264），元信息走 /jy/video_meta
//
// 加载节点不做抓帧，因此「抓取当前帧」换成「设为起点」：把当前播放位置写成
// 起始点（FFmpeg 版写 start_time，opencv 版写 skip_first_frames）。

const { app } = window.comfyAPI.app;

const NODE_NAMES = ["JY_LoadVideo", "JY_LoadVideoFFmpeg"];

// 新版前端在 nodeCreated 里传入的节点，type 可能为空串，真实类型在 comfyClass 上
const isTargetNode = (node) =>
  !!node && (NODE_NAMES.includes(node.type) || NODE_NAMES.includes(node.comfyClass));

const findWidget = (node, name) => node.widgets?.find((w) => w.name === name);

function inputUrl(name) {
  const parts = String(name || "").split("/");
  const file = parts.pop() || "";
  const subfolder = parts.join("/");
  const q = new URLSearchParams({ filename: file, subfolder, type: "input" });
  return `/view?${q.toString()}`;
}

function styleButton(btn) {
  btn.style.cssText =
    "flex:1;padding:5px 6px;border:1px solid #3a3a3a;border-radius:5px;background:#2a2a2a;" +
    "color:#ddd;font-size:11px;cursor:pointer;white-space:nowrap;";
  btn.addEventListener("mouseenter", () => (btn.style.background = "#343434"));
  btn.addEventListener("mouseleave", () => (btn.style.background = "#2a2a2a"));
}

function setup(node) {
  const videoWidget = findWidget(node, "video");
  if (!videoWidget) return;

  const isFFmpeg = (node.comfyClass || node.type) === "JY_LoadVideoFFmpeg";
  const startWidget = findWidget(node, isFFmpeg ? "start_time" : "skip_first_frames");
  const capWidget = findWidget(node, "frame_load_cap");
  const forceWidget = findWidget(node, "force_rate");
  const nthWidget = findWidget(node, "select_every_nth");

  const box = document.createElement("div");
  box.style.cssText =
    "display:flex;flex-direction:column;gap:6px;padding:6px;background:#151515;" +
    "border-radius:8px;box-sizing:border-box;height:100%;overflow:hidden;";

  const video = document.createElement("video");
  video.controls = true;
  video.preload = "metadata";
  video.playsInline = true;
  video.muted = true;
  // 高度随面板伸缩，保证时间轴、按钮行与提示行始终完整可见
  video.style.cssText =
    "width:100%;flex:1 1 auto;min-height:150px;background:#000;border-radius:6px;object-fit:contain;";

  const canvas = document.createElement("canvas");
  canvas.style.cssText =
    "width:100%;height:46px;flex:0 0 46px;display:block;cursor:pointer;";

  const row = document.createElement("div");
  row.style.cssText = "display:flex;gap:6px;align-items:center;flex:0 0 auto;";

  const btnUpload = document.createElement("button");
  btnUpload.textContent = "上传视频";
  const btnRefresh = document.createElement("button");
  btnRefresh.textContent = "刷新列表";
  const btnPlay = document.createElement("button");
  btnPlay.textContent = "▶ 播放片段";
  const btnSetStart = document.createElement("button");
  btnSetStart.textContent = "＋ 设为起点";
  const btnClear = document.createElement("button");
  btnClear.textContent = "清空";
  [btnUpload, btnRefresh, btnPlay, btnSetStart, btnClear].forEach(styleButton);
  btnPlay.style.flex = "0 0 28%";
  btnClear.style.flex = "0 0 40px";
  btnUpload.style.flex = "0 0 60px";
  btnRefresh.style.flex = "0 0 56px";

  const uploadInput = document.createElement("input");
  uploadInput.type = "file";
  uploadInput.accept = "video/*";
  uploadInput.style.display = "none";

  const status = document.createElement("div");
  status.style.cssText =
    "flex:0 0 auto;font-size:10px;color:#9a9a9a;line-height:1.35;" +
    "white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";

  row.append(btnUpload, btnRefresh, btnPlay, btnSetStart, btnClear);
  box.append(video, canvas, row, status, uploadInput);

  const hint = document.createElement("div");
  hint.style.cssText = "flex:0 0 auto;font-size:10px;color:#777;line-height:1.35;";
  hint.textContent = isFFmpeg
    ? "点击时间轴定位 · 蓝色区间=本次会载入的片段 · 设为起点写入 start_time"
    : "点击时间轴定位 · 蓝色区间=本次会载入的片段 · 设为起点写入跳过的帧数";
  box.append(hint);

  const domWidget = node.addDOMWidget("jy_video_preview", "jy_video_preview", box, {
    serialize: false,
    hideOnZoom: false,
    getMinHeight: () => 362,
    getMaxHeight: () => 362,
    getHeight: () => 362,
  });

  const originalOnDraw = domWidget.options.onDraw;
  domWidget.options.onDraw = function (w) {
    const currentWidth = w.node?.size?.[0];
    if (currentWidth) w.width = currentWidth;
    if (originalOnDraw) originalOnDraw.call(this, w);
  };

  const width = Math.max(node.size?.[0] ?? 0, 500);
  const height = Math.max(node.size?.[1] ?? 0, 620);
  node.setSize([width, height]);

  let meta = null;          // {fps, duration, frame_count, width, height, codec}
  let segmentEnd = 0;

  const fmt = (t) => `${(Number(t) || 0).toFixed(2)}s`;
  const getDuration = () =>
    (meta && meta.duration > 0 ? meta.duration : (Number.isFinite(video.duration) ? video.duration : 0));
  const getFps = () => (meta && meta.fps > 0 ? meta.fps : 30);

  // 本次会载入片段的起点（秒）
  function loadStart() {
    if (!startWidget) return 0;
    if (isFFmpeg) return Math.max(0, Number(startWidget.value) || 0);
    return Math.max(0, (Number(startWidget.value) || 0) / getFps());
  }

  // 本次会载入片段的时长（秒）
  function loadSpan() {
    const D = getDuration();
    const cap = capWidget ? Number(capWidget.value) || 0 : 0;
    if (!cap) return Math.max(0, D - loadStart());
    const rate = forceWidget ? Number(forceWidget.value) || 0 : 0;
    if (rate > 0) return cap / rate;
    const nth = nthWidget ? Math.max(1, Number(nthWidget.value) || 1) : 1;
    return (cap * nth) / getFps();
  }

  function draw() {
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(120, canvas.clientWidth || box.clientWidth || 300);
    const h = 46;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    ctx.fillStyle = "#232323";
    ctx.fillRect(0, 6, w, h - 20);

    const D = getDuration();
    if (!D) {
      ctx.fillStyle = "#666";
      ctx.font = "10px sans-serif";
      ctx.fillText("加载视频后显示时间轴", 8, 26);
      return;
    }

    const x = (t) => Math.max(0, Math.min(w, (t / D) * w));
    const start = Math.min(D, loadStart());
    const end = Math.min(D, start + Math.max(0, loadSpan()));

    ctx.fillStyle = "#2f4f6f";
    ctx.fillRect(x(start), 6, Math.max(2, x(end) - x(start)), h - 20);

    ctx.strokeStyle = "#4a4a4a";
    ctx.strokeRect(0.5, 6.5, w - 1, h - 21);

    const px = x(video.currentTime || 0);
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(px, 4);
    ctx.lineTo(px, h - 6);
    ctx.stroke();
    ctx.lineWidth = 1;

    ctx.fillStyle = "#8a8a8a";
    ctx.font = "9px sans-serif";
    ctx.fillText(fmt(start), x(start) + 3, 16);
    ctx.fillText(fmt(end), Math.max(0, x(end) - 28), 16);
  }

  let loadToken = 0;
  async function load() {
    const token = ++loadToken;
    const name = String(videoWidget.value || "").trim();
    if (!name) {
      video.removeAttribute("src");
      video.load();
      meta = null;
      status.textContent = "未选择视频";
      draw();
      return;
    }
    status.textContent = "加载视频…";
    let url = inputUrl(name);
    let transcoded = "";
    try {
      const [metaResp, proxyResp] = await Promise.all([
        fetch(`/jy/video_meta?filename=${encodeURIComponent(name)}`),
        fetch(`/jy/video_proxy?filename=${encodeURIComponent(name)}`),
      ]);
      const metaData = await metaResp.json().catch(() => ({}));
      const proxyData = await proxyResp.json().catch(() => ({}));
      if (token !== loadToken) return;
      if (metaResp.ok && !metaData.error) meta = metaData;
      if (proxyResp.ok && proxyData.url) {
        url = proxyData.url;
        if (proxyData.transcoded) transcoded = `已转码预览（${proxyData.codec} → H.264） · `;
      } else if (proxyData.error) {
        status.textContent = `预览不可用：${proxyData.error}`;
      }
    } catch (err) {
      if (token !== loadToken) return;
      status.textContent = `预览请求失败：${err}`;
    }
    if (token !== loadToken) return;
    video.src = url;
    video.load();
    draw();

    if (meta) {
      status.textContent =
        `${transcoded}${fmt(meta.duration)} · ${meta.width}×${meta.height} · ` +
        `${Number(meta.fps).toFixed(2)}fps · ${meta.frame_count}帧`;
    }
  }

  video.addEventListener("loadedmetadata", () => {
    if (!meta) {
      status.textContent = `${fmt(getDuration())} · ${video.videoWidth}×${video.videoHeight}`;
    }
    draw();
  });
  video.addEventListener("timeupdate", () => {
    if (segmentEnd && video.currentTime >= segmentEnd) {
      video.pause();
      segmentEnd = 0;
      btnPlay.textContent = "▶ 播放片段";
    }
    draw();
  });
  video.addEventListener("error", () => {
    status.textContent = "无法预览（编码不支持？改用 FFmpeg 版节点或先转 H.264 MP4）";
  });

  videoWidget.callback = () => load();
  [capWidget, forceWidget, nthWidget, startWidget].forEach((wgt) => {
    if (!wgt) return;
    const original = wgt.callback;
    wgt.callback = function () {
      if (typeof original === "function") original.apply(this, arguments);
      draw();
    };
  });

  btnUpload.addEventListener("click", () => uploadInput.click());
  uploadInput.addEventListener("change", async () => {
    const file = uploadInput.files?.[0];
    if (!file) return;
    status.textContent = "上传中…";
    try {
      const form = new FormData();
      form.append("image", file, file.name);
      form.append("type", "input");
      form.append("subfolder", "");
      const resp = await fetch("/upload/image", { method: "POST", body: form });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      const name = data.subfolder ? `${data.subfolder}/${data.name}` : data.name;
      const values = videoWidget.options?.values;
      if (Array.isArray(values) && !values.includes(name)) values.push(name);
      videoWidget.value = name;
      node.setDirtyCanvas?.(true, true);
      load();
      status.textContent = `已上传 ${name}`;
    } catch (err) {
      status.textContent = `上传失败：${err}`;
    } finally {
      uploadInput.value = "";
    }
  });

  btnRefresh.addEventListener("click", async () => {
    try {
      const resp = await fetch("/jy/video_list");
      const data = await resp.json();
      const vals = (data.videos || []).filter(Boolean);
      if (videoWidget.options) videoWidget.options.values = vals.length ? vals : [""];
      node.setDirtyCanvas?.(true, true);
      status.textContent = `已刷新视频列表（${vals.length} 个）`;
      load();
    } catch (err) {
      status.textContent = `刷新失败：${err}`;
    }
  });

  btnPlay.addEventListener("click", () => {
    const D = getDuration();
    if (!D) return;
    if (!video.paused) {
      video.pause();
      segmentEnd = 0;
      btnPlay.textContent = "▶ 播放片段";
      return;
    }
    const start = Math.min(D, loadStart());
    const end = Math.min(D, start + Math.max(0.05, loadSpan()));
    segmentEnd = end;
    video.currentTime = start;
    video.play();
    btnPlay.textContent = "⏸ 暂停";
  });

  btnSetStart.addEventListener("click", () => {
    const D = getDuration();
    if (!D || !startWidget) return;
    const t = Math.min(D, Math.max(0, video.currentTime || 0));
    if (isFFmpeg) {
      startWidget.value = Number(t.toFixed(3));
    } else {
      startWidget.value = Math.max(0, Math.round(t * getFps()));
    }
    node.setDirtyCanvas?.(true, true);
    status.textContent = isFFmpeg
      ? `起点设为 ${fmt(t)}`
      : `起点设为 ${fmt(t)}（跳过 ${startWidget.value} 帧）`;
    draw();
  });

  btnClear.addEventListener("click", () => {
    if (startWidget) startWidget.value = isFFmpeg ? 0 : 0;
    video.currentTime = 0;
    segmentEnd = 0;
    btnPlay.textContent = "▶ 播放片段";
    node.setDirtyCanvas?.(true, true);
    status.textContent = "起点已重置";
    draw();
  });

  canvas.addEventListener("pointerdown", (ev) => {
    ev.stopPropagation();
    const D = getDuration();
    if (!D) return;
    const rect = canvas.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
    video.currentTime = ratio * D;
    draw();
  });

  box.addEventListener("pointerdown", (ev) => ev.stopPropagation());

  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => draw()).observe(box);
  }

  node.__jyReloadVideo = load;
  requestAnimationFrame(draw);
  setTimeout(load, 0);
}

const setupOnce = (node) => {
  if (!node || node.__jyLvReady) return;
  node.__jyLvReady = true;
  try {
    setup(node);
  } catch (err) {
    console.warn("[jy] load video UI failed:", err);
  }
};

const patchNodeType = (nodeType) => {
  if (!nodeType || nodeType.__jyLvPatched) return;
  nodeType.__jyLvPatched = true;

  const onNodeCreated = nodeType.prototype.onNodeCreated;
  nodeType.prototype.onNodeCreated = function () {
    const result = onNodeCreated?.apply(this, arguments);
    setupOnce(this);
    return result;
  };

  const onConfigure = nodeType.prototype.onConfigure;
  nodeType.prototype.onConfigure = function () {
    const result = onConfigure?.apply(this, arguments);
    setTimeout(() => {
      // 旧工作流里保存的节点尺寸可能偏小，会把面板压扁，这里兜底放大
      if (this.size && (this.size[1] < 620 || this.size[0] < 500)) {
        this.setSize([Math.max(this.size[0], 500), Math.max(this.size[1], 620)]);
      }
      this.__jyReloadVideo?.();
    }, 0);
    return result;
  };
};

app.registerExtension({
  name: "jy.imageprocess.load_video",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (NODE_NAMES.includes(nodeData?.name)) patchNodeType(nodeType);
  },
  nodeCreated(node) {
    if (isTargetNode(node)) setupOnce(node);
  },
  loadedGraphNode(node) {
    if (isTargetNode(node)) setupOnce(node);
  },
});

// 兜底：新版前端里 onNodeCreated 的 prototype 补丁有时不生效，
// 这里在图载入后直接扫一遍，把面板补挂上去。
const sweep = () => {
  try {
    const regs = window.LiteGraph?.registered_node_types || {};
    NODE_NAMES.forEach((name) => patchNodeType(regs[name]));
    const nodes = app.graph?._nodes || [];
    nodes.forEach((n) => {
      if (isTargetNode(n)) setupOnce(n);
    });
  } catch (err) {
    console.warn("[jy] load video sweep failed:", err);
  }
};

setTimeout(sweep, 600);
setTimeout(sweep, 2000);
setTimeout(sweep, 4000);
// 新版前端不一定回调 onNodeCreated，这里持续轻量巡检，保证任意时刻新增的节点都能挂上面板
setInterval(() => { if (!document.hidden) sweep(); }, 1500);


