// Video frame picker for "JY 视频取帧参考" (JYVideoFrames).
// Migrated from comfyui-qwen21-mlx's qwen21_video_frames.js.
//
// Adds an in-node video preview + timeline on top of the Python node:
//   - seek/play the source video,
//   - a highlighted 10 s window (start_time / duration widgets),
//   - click "抓取当前帧" to store a timestamp (relative to the window),
//   - markers on the timeline, click to seek, Shift+click to delete.
// The Python side decodes those timestamps and exposes frame_1..frame_10.

const { app } = window.comfyAPI.app;

const NODE_NAME = "JYVideoFrames";
const NODE_DISPLAY = "JY 视频取帧参考";
const MAX_FRAMES = 10;

const findWidget = (node, name) => node.widgets?.find((w) => w.name === name);

function inputUrl(name) {
  const parts = String(name || "").split("/");
  const file = parts.pop() || "";
  const subfolder = parts.join("/");
  const q = new URLSearchParams({ filename: file, subfolder, type: "input" });
  return `/view?${q.toString()}`;
}

function parseTimestamps(raw) {
  const out = [];
  for (const token of String(raw || "").replace(/;/g, ",").split(",")) {
    const t = Number.parseFloat(token.trim());
    if (!Number.isFinite(t)) continue;
    const v = Math.max(0, t);
    if (!out.some((x) => Math.abs(x - v) < 0.01)) out.push(v);
    if (out.length >= MAX_FRAMES) break;
  }
  return out.sort((a, b) => a - b);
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
  const startWidget = findWidget(node, "start_time");
  const durationWidget = findWidget(node, "duration");
  const tsWidget = findWidget(node, "timestamps");
  if (!videoWidget || !startWidget || !durationWidget || !tsWidget) return;

  const box = document.createElement("div");
  box.style.cssText =
    "display:flex;flex-direction:column;gap:6px;padding:6px;background:#151515;" +
    "border-radius:8px;box-sizing:border-box;";

  const video = document.createElement("video");
  video.controls = true;
  video.preload = "metadata";
  video.playsInline = true;
  video.muted = true;
  video.style.cssText =
    "width:100%;height:210px;background:#000;border-radius:6px;object-fit:contain;";

  const canvas = document.createElement("canvas");
  canvas.style.cssText = "width:100%;height:46px;display:block;cursor:pointer;";

  const row = document.createElement("div");
  row.style.cssText = "display:flex;gap:6px;align-items:center;";

  const btnUpload = document.createElement("button");
  btnUpload.textContent = "上传视频";
  const btnRefresh = document.createElement("button");
  btnRefresh.textContent = "刷新列表";
  const btnPlay = document.createElement("button");
  btnPlay.textContent = "▶ 播放片段";
  const btnCap = document.createElement("button");
  btnCap.textContent = "＋ 抓取当前帧";
  const btnClear = document.createElement("button");
  btnClear.textContent = "清空";
  [btnUpload, btnRefresh, btnPlay, btnCap, btnClear].forEach(styleButton);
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
    "font-size:10px;color:#9a9a9a;line-height:1.35;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";

  row.append(btnUpload, btnRefresh, btnPlay, btnCap, btnClear);
  box.append(video, canvas, row, status, uploadInput);

  const hint = document.createElement("div");
  hint.style.cssText = "font-size:10px;color:#777;";
  hint.textContent = "点击时间轴定位 · 右键黄点取消该帧（自动重排）· Shift+点击也可删除 · 最多 10 帧";
  box.append(hint);

  const domWidget = node.addDOMWidget("video_frames_preview", "jy_video_frames", box, {
    serialize: false,
    hideOnZoom: false,
    getMinHeight: () => 330,
    getMaxHeight: () => 330,
    getHeight: () => 330,
  });

  // 面板宽度同步节点当前宽度，避免使用创建时的宽度缓存
  const originalOnDraw = domWidget.options.onDraw;
  domWidget.options.onDraw = function (w) {
    const currentWidth = w.node?.size?.[0];
    if (currentWidth) w.width = currentWidth;
    if (originalOnDraw) originalOnDraw.call(this, w);
  };

  const width = Math.max(node.size?.[0] ?? 0, 500);
  const height = Math.max(node.size?.[1] ?? 0, 660);
  node.setSize([width, height]);

  let markers = parseTimestamps(tsWidget.value);
  let segmentEnd = 0;

  const getStart = () => Math.max(0, Number(startWidget.value) || 0);
  const getWindow = () => {
    const raw = Math.max(1, Number(durationWidget.value) || 10);
    const d = getDuration();
    return d > 0 ? Math.min(raw, d) : raw;
  };
  const getDuration = () => Number.isFinite(video.duration) ? video.duration : 0;

  const fmt = (t) => `${(Number(t) || 0).toFixed(2)}s`;

  function syncTimestamps() {
    tsWidget.value = markers.map((t) => Number(t.toFixed(2))).join(",");
    syncOutputs();
    node.setDirtyCanvas?.(true, true);
    draw();
  }

  // 按抓取帧数动态调整 frame_1..frame_N 输出槽（最多 10；未抓取时按自动取 10 帧显示）
  function syncOutputs() {
    const n = markers.length > 0 ? Math.min(markers.length, MAX_FRAMES) : MAX_FRAMES;
    const outs = node.outputs || [];
    if (n > outs.length) {
      for (let i = outs.length; i < n; i++) {
        node.addOutput(`frame_${i + 1}`, "IMAGE");
      }
    } else if (n < outs.length) {
      for (let i = outs.length - 1; i >= n; i--) {
        try { node.disconnectOutput(i); } catch (e) { /* ignore */ }
        try { node.removeOutput(i); } catch (e) { node.outputs.splice(i, 1); }
      }
    }
    node.setDirtyCanvas?.(true, true);
  }

  function clampMarkers() {
    const win = getWindow();
    const kept = markers.filter((m) => m <= win + 0.01);
    if (kept.length !== markers.length) {
      markers = kept;
      syncTimestamps();
    }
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
    const start = getStart();
    const end = Math.min(D, start + getWindow());

    ctx.fillStyle = "#2f4f6f";
    ctx.fillRect(x(start), 6, Math.max(2, x(end) - x(start)), h - 20);

    ctx.strokeStyle = "#4a4a4a";
    ctx.strokeRect(0.5, 6.5, w - 1, h - 21);

    markers.forEach((offset, index) => {
      const mx = x(Math.min(D, start + offset));
      ctx.beginPath();
      ctx.arc(mx, h - 13, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = "#ffb347";
      ctx.fill();
      ctx.fillStyle = "#111";
      ctx.font = "bold 8px sans-serif";
      ctx.fillText(String(index + 1), mx - 2.4, h - 10);
    });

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
      status.textContent = "未选择视频";
      draw();
      return;
    }
    status.textContent = "加载视频…";
    let url = inputUrl(name);
    try {
      const resp = await fetch(`/jy/video_proxy?filename=${encodeURIComponent(name)}`);
      const data = await resp.json().catch(() => ({}));
      if (token !== loadToken) return;
      if (resp.ok && data.url) {
        url = data.url;
        if (data.transcoded) {
          status.textContent = `已转码预览（${data.codec} → H.264）`;
        }
      } else if (data.error) {
        status.textContent = `预览不可用：${data.error}`;
      }
    } catch (err) {
      if (token !== loadToken) return;
      status.textContent = `预览请求失败：${err}`;
    }
    if (token !== loadToken) return;
    video.src = url;
    video.load();
    draw();
  }

  video.addEventListener("loadedmetadata", () => {
    const d = getDuration();
    status.textContent = `${fmt(d)} · ${video.videoWidth}×${video.videoHeight}`;
    if (d > 0 && Number(durationWidget.value) > d) {
      durationWidget.value = Number(d.toFixed(2));
    }
    const maxStart = Math.max(0, d - getWindow());
    if (getStart() > maxStart) {
      startWidget.value = Number(maxStart.toFixed(2));
    }
    clampMarkers();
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
    status.textContent = "无法加载视频（编码不支持？先转成 H.264 MP4）";
  });

  startWidget.callback = () => {
    if (video.duration) video.currentTime = Math.min(video.duration, getStart());
    draw();
  };
  durationWidget.callback = () => {
    const d = getDuration();
    if (d > 0 && Number(durationWidget.value) > d) {
      durationWidget.value = Number(d.toFixed(2));
    }
    clampMarkers();
    draw();
  };
  videoWidget.callback = () => load();
  tsWidget.callback = () => {
    markers = parseTimestamps(tsWidget.value);
    syncOutputs();
    draw();
  };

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
      if (videoWidget.options) {
        videoWidget.options.values = vals.length ? vals : [""];
      }
      node.setDirtyCanvas?.(true, true);
      status.textContent = `已刷新视频列表（${vals.length} 个）`;
      load();
    } catch (err) {
      status.textContent = `刷新失败：${err}`;
    }
  });

  btnPlay.addEventListener("click", () => {
    if (!video.duration) return;
    if (!video.paused) {
      video.pause();
      segmentEnd = 0;
      btnPlay.textContent = "▶ 播放片段";
      return;
    }
    const start = getStart();
    const end = Math.min(getDuration(), start + getWindow());
    if (end <= start) return;
    segmentEnd = end;
    video.currentTime = start;
    video.play();
    btnPlay.textContent = "⏸ 暂停";
  });

  btnCap.addEventListener("click", () => {
    if (!video.duration) return;
    const start = getStart();
    const win = getWindow();
    const t = video.currentTime;
    if (t < start - 0.01 || t > start + win + 0.01) {
      status.textContent = "当前画面不在选取窗口内，先拖到高亮区";
      return;
    }
    if (markers.length >= MAX_FRAMES) {
      status.textContent = "已抓满 10 帧，先删除或清空";
      return;
    }
    const offset = Math.max(0, Math.min(win, t - start));
    if (markers.some((m) => Math.abs(m - offset) < 0.02)) {
      status.textContent = "这个位置已经抓过了";
      return;
    }
    markers.push(Number(offset.toFixed(2)));
    markers.sort((a, b) => a - b);
    syncTimestamps();
    status.textContent = `已抓 ${markers.length}/10 帧 · 当前 ${fmt(t)}`;
  });

  btnClear.addEventListener("click", () => {
    markers = [];
    syncTimestamps();
    status.textContent = "已清空";
  });

  canvas.addEventListener("pointerdown", (ev) => {
    ev.stopPropagation();
    if (!video.duration) return;
    const rect = canvas.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
    const t = ratio * video.duration;

    if (ev.shiftKey) {
      const start = getStart();
      let hit = -1;
      let best = 8;
      markers.forEach((offset, i) => {
        const mx = ((Math.min(video.duration, start + offset) / video.duration) * rect.width);
        const dist = Math.abs(mx - (ev.clientX - rect.left));
        if (dist < best) {
          best = dist;
          hit = i;
        }
      });
      if (hit >= 0) {
        markers.splice(hit, 1);
        syncTimestamps();
        status.textContent = `已删除第 ${hit + 1} 帧`;
        return;
      }
    }
    video.currentTime = t;
    draw();
  });

  canvas.addEventListener("contextmenu", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    if (!video.duration || markers.length === 0) return;
    const rect = canvas.getBoundingClientRect();
    const px = ev.clientX - rect.left;
    const start = getStart();
    let hit = -1;
    let best = 10;
    markers.forEach((offset, i) => {
      const mx = ((Math.min(video.duration, start + offset) / video.duration) * rect.width);
      const dist = Math.abs(mx - px);
      if (dist < best) {
        best = dist;
        hit = i;
      }
    });
    if (hit < 0) {
      status.textContent = "右键请点在黄色圆点上（圆点=已抓取的帧）";
      return;
    }
    const removed = markers.splice(hit, 1)[0];
    // 取消后按时间重新排序并重编号，timestamps 同步写回
    markers.sort((a, b) => a - b);
    syncTimestamps();
    status.textContent = `已取消 ${fmt(start + removed)} 处的帧 · 剩余 ${markers.length}/10`;
  });

  box.addEventListener("pointerdown", (ev) => ev.stopPropagation());

  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => draw()).observe(box);
  }

  node.__jyReloadVideo = load;
  node.__jySyncOutputs = syncOutputs;
  node.__jyRefresh = () => {
    markers = parseTimestamps(tsWidget.value);
    syncOutputs();
    draw();
  };
  requestAnimationFrame(draw);
  setTimeout(load, 0);
  syncOutputs();
}

app.registerExtension({
  name: "jy.imageprocess.video_frames",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_NAME && nodeData.display_name !== NODE_DISPLAY) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      try {
        setup(this);
      } catch (err) {
        console.warn("[jy] video frames UI failed:", err);
      }
      return result;
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const result = onConfigure?.apply(this, arguments);
      setTimeout(() => {
        this.__jyRefresh?.();
        this.__jyReloadVideo?.();
      }, 0);
      return result;
    };
  },
});
