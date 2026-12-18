// Audio waveform panel for "JY 音频分离裁剪" (JYAudioCrop).
//
// The Python node returns `jy_audio` in its ui payload:
//   { url, duration, sample_rate, peaks: [[min,max], ...], cached, elapsed }
// This extension renders that as an in-node waveform "progress bar":
//   - drag the two amber handles to set start_time / end_time,
//   - drag the highlighted body to move the whole range,
//   - click anywhere to move the playhead,
//   - ▶ 试听选区 plays only the selected window (optional loop).
//
// url + peaks are kept in node.properties.jyAudio so the waveform is still there
// after the workflow is reloaded (re-playback needs the temp file to survive).

const { app } = window.comfyAPI.app;

const NODE_NAME = "JYAudioCrop";
const NODE_DISPLAY = "JY 音频分离裁剪";
const PANEL_HEIGHT = 266;
const HANDLE_HIT = 10; // px

const RULER_H = 13;
const WAVE_TOP = 8;

// 这个节点只应该有 audio / video 两个输入口；旧版工作流里残留的
// bass / drums / others / vocals 输入槽由 litegraph 按序列化数据还原出来，这里清掉。
const ALLOWED_INPUTS = ["audio", "video"];
function stripStaleInputs(node) {
  if (!Array.isArray(node?.inputs)) return;
  let changed = false;
  for (let i = node.inputs.length - 1; i >= 0; i -= 1) {
    const name = node.inputs[i]?.name;
    if (ALLOWED_INPUTS.includes(name)) continue;
    if (typeof node.removeInput === "function") node.removeInput(i);
    else node.inputs.splice(i, 1);
    changed = true;
  }
  if (changed) node.setDirtyCanvas?.(true, true);
}

// ---------------------------------------------------------------- styles ----

const STYLE_ID = "jy-audio-crop-style";
function ensureStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement("style");
  style.id = STYLE_ID;
  style.textContent = `
.jyac-panel {
  display: flex; flex-direction: column; gap: 8px; padding: 10px 11px 11px;
  border-radius: 12px; box-sizing: border-box; overflow: hidden;
  background: linear-gradient(165deg, #161a20 0%, #101318 62%, #0c0e12 100%);
  border: 1px solid rgba(255,255,255,.07);
  box-shadow: inset 0 1px 0 rgba(255,255,255,.05), 0 6px 18px rgba(0,0,0,.35);
  color: #cbd5e1; font-family: inherit; user-select: none;
}
.jyac-head { display: flex; align-items: center; gap: 8px; min-height: 16px; }
.jyac-dot {
  width: 7px; height: 7px; border-radius: 50%; flex: none;
  background: #22d3ee; box-shadow: 0 0 8px rgba(34,211,238,.75);
}
.jyac-title {
  font-size: 10px; letter-spacing: 1.6px; font-weight: 600;
  text-transform: uppercase; color: #7c8794;
}
.jyac-meta { display: flex; gap: 6px; margin-left: auto; align-items: center; }
.jyac-chip {
  font-size: 9.5px; line-height: 1; padding: 3px 6px; border-radius: 999px;
  background: rgba(148,163,184,.10); color: #94a3b8; white-space: nowrap;
  border: 1px solid rgba(148,163,184,.12);
}
.jyac-chip.is-accent { color: #67e8f9; background: rgba(34,211,238,.10); border-color: rgba(34,211,238,.22); }
.jyac-stage { position: relative; height: 96px; border-radius: 9px; overflow: hidden; }
.jyac-canvas { display: block; width: 100%; height: 96px; touch-action: none; }
.jyac-empty {
  position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
  font-size: 11px; color: #55606e; letter-spacing: .3px; pointer-events: none;
  text-align: center; padding: 0 12px;
}
.jyac-readout {
  display: flex; align-items: baseline; gap: 7px; font-size: 11px;
  font-variant-numeric: tabular-nums; letter-spacing: .2px;
}
.jyac-time { color: #e2e8f0; font-weight: 600; }
.jyac-arrow { color: #475569; }
.jyac-span { margin-left: auto; font-size: 10px; color: #22d3ee; }
.jyac-btns { display: flex; gap: 6px; }
.jyac-btn {
  flex: 1; display: inline-flex; align-items: center; justify-content: center; gap: 4px;
  height: 24px; padding: 0 8px; border-radius: 7px; cursor: pointer;
  font-size: 10.5px; line-height: 1; letter-spacing: .2px;
  color: #cbd5e1; background: rgba(148,163,184,.08);
  border: 1px solid rgba(148,163,184,.16); transition: background .12s, border-color .12s, color .12s;
}
.jyac-btn:hover { background: rgba(148,163,184,.16); border-color: rgba(148,163,184,.30); color: #f1f5f9; }
.jyac-btn:active { transform: translateY(.5px); }
.jyac-btn.is-on {
  color: #06121a; background: linear-gradient(180deg, #67e8f9, #22d3ee);
  border-color: rgba(34,211,238,.85); box-shadow: 0 0 10px rgba(34,211,238,.30);
}
.jyac-src { display: flex; align-items: center; gap: 6px; min-height: 22px; }
.jyac-badge {
  flex: none; font-size: 8.5px; letter-spacing: .8px; text-transform: uppercase;
  padding: 3px 6px; border-radius: 6px; color: #a5b4fc;
  background: rgba(99,102,241,.12); border: 1px solid rgba(99,102,241,.26);
}
.jyac-file {
  flex: 1 1 auto; min-width: 0; font-size: 10px; color: #94a3b8;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.jyac-file.is-empty { color: #4d5764; }
.jyac-up {
  flex: none; height: 22px; padding: 0 10px; border-radius: 7px; cursor: pointer;
  font-size: 10px; line-height: 1; letter-spacing: .2px; color: #06121a;
  background: linear-gradient(180deg, #7dd3fc, #22d3ee);
  border: 1px solid rgba(34,211,238,.80); transition: filter .12s, opacity .12s;
}
.jyac-up:hover { filter: brightness(1.08); }
.jyac-up:disabled { opacity: .55; cursor: default; filter: none; }
.jyac-panel.is-drag {
  border-color: rgba(34,211,238,.55);
  box-shadow: 0 0 0 1px rgba(34,211,238,.35), 0 0 18px rgba(34,211,238,.18);
}
.jyac-hint {
  font-size: 9.5px; color: #4d5764; letter-spacing: .2px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
`;
  document.head.appendChild(style);
}

// ---------------------------------------------------------------- utils -----

const findWidget = (node, name) => node.widgets?.find((w) => w.name === name);

function fmt(t) {
  const v = Math.max(0, Number(t) || 0);
  const m = Math.floor(v / 60);
  const s = v - m * 60;
  return `${String(m).padStart(2, "0")}:${s.toFixed(2).padStart(5, "0")}`;
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

// ---------------------------------------------------------------- node UI ---

function setup(node) {
  const startWidget = findWidget(node, "start_time");
  const endWidget = findWidget(node, "end_time");
  if (!startWidget || !endWidget) return;
  const sourceWidget = findWidget(node, "source");
  const fileWidget = findWidget(node, "file");

  ensureStyle();

  const panel = document.createElement("div");
  panel.className = "jyac-panel";

  // ---- header --------------------------------------------------------------
  const head = document.createElement("div");
  head.className = "jyac-head";
  const dot = document.createElement("div");
  dot.className = "jyac-dot";
  const title = document.createElement("div");
  title.className = "jyac-title";
  title.textContent = "Audio Clip";
  const meta = document.createElement("div");
  meta.className = "jyac-meta";
  const chipSr = document.createElement("span");
  chipSr.className = "jyac-chip";
  chipSr.textContent = "—";
  const chipState = document.createElement("span");
  chipState.className = "jyac-chip";
  chipState.textContent = "待运行";
  meta.append(chipSr, chipState);
  head.append(dot, title, meta);

  // ---- source row (模式 + 上传) --------------------------------------------
  const srcRow = document.createElement("div");
  srcRow.className = "jyac-src";
  const srcBadge = document.createElement("span");
  srcBadge.className = "jyac-badge";
  srcBadge.textContent = "文件";
  const fileLabel = document.createElement("span");
  fileLabel.className = "jyac-file is-empty";
  fileLabel.textContent = "未选择文件";
  const fileBtn = document.createElement("button");
  fileBtn.className = "jyac-up";
  fileBtn.textContent = "⬆ 上传音频/视频";
  const fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.accept = "audio/*,video/*,.wav,.mp3,.flac,.m4a,.aac,.ogg,.opus,.mp4,.mov,.mkv,.webm,.avi";
  fileInput.style.display = "none";
  srcRow.append(srcBadge, fileLabel, fileBtn, fileInput);

  // ---- waveform stage ------------------------------------------------------
  const stage = document.createElement("div");
  stage.className = "jyac-stage";
  const canvas = document.createElement("canvas");
  canvas.className = "jyac-canvas";
  const empty = document.createElement("div");
  empty.className = "jyac-empty";
  empty.textContent = "运行一次后在此显示波形，可拖拽两端选择区间";
  stage.append(canvas, empty);

  // 后端还是旧版本（没有 source / file 控件）时给出明确提示，避免按钮点了没反应
  const staleBackend = !sourceWidget || !fileWidget;
  if (staleBackend) {
    fileBtn.disabled = true;
    fileBtn.textContent = "需重启 ComfyUI";
    fileBtn.title = "后端仍是旧版节点，没有 source / file 控件";
    fileLabel.classList.remove("is-empty");
    fileLabel.textContent = "后端版本过旧";
    empty.textContent = "⚠ 后端仍是旧版节点（只有 audio 输入）：请完全退出 ComfyUI 再启动";
  }

  // ---- readout -------------------------------------------------------------
  const readout = document.createElement("div");
  readout.className = "jyac-readout";
  const tStart = document.createElement("span");
  tStart.className = "jyac-time";
  tStart.textContent = "00:00.00";
  const arrow = document.createElement("span");
  arrow.className = "jyac-arrow";
  arrow.textContent = "→";
  const tEnd = document.createElement("span");
  tEnd.className = "jyac-time";
  tEnd.textContent = "00:00.00";
  const spanLabel = document.createElement("span");
  spanLabel.className = "jyac-span";
  spanLabel.textContent = "0.00s";
  readout.append(tStart, arrow, tEnd, spanLabel);

  // ---- buttons -------------------------------------------------------------
  const btns = document.createElement("div");
  btns.className = "jyac-btns";
  const btnPlay = document.createElement("button");
  btnPlay.className = "jyac-btn";
  btnPlay.textContent = "▶ 试听选区";
  const btnLoop = document.createElement("button");
  btnLoop.className = "jyac-btn";
  btnLoop.textContent = "↻ 循环";
  const btnAll = document.createElement("button");
  btnAll.className = "jyac-btn";
  btnAll.textContent = "⤢ 全程";
  btns.append(btnPlay, btnLoop, btnAll);

  const hint = document.createElement("div");
  hint.className = "jyac-hint";
  hint.textContent = "拖动琥珀色手柄设置起止点 · 拖选区整体平移 · 点击定位播放头 · 双击整段";

  panel.append(head, srcRow, stage, readout, btns, hint);

  // ---- state ---------------------------------------------------------------
  const state = {
    duration: 0,
    peaks: null,
    sampleRate: 0,
    playhead: 0,
    mode: null, // "start" | "end" | "move"
    grabOffset: 0,
    audio: null,
    playing: false,
    loop: false,
    hover: null,
    bubble: null, // { x, text }
  };

  // ---- 来源模式 + 上传 ------------------------------------------------------
  const MODE_LABEL = { uploaded_file: "文件", audio: "音频输入", video: "视频输入" };

  function currentMode() {
    const value = sourceWidget?.value;
    return MODE_LABEL[value] ? value : "uploaded_file";
  }

  function refreshSourceRow() {
    if (staleBackend) return; // 旧后端没有 source / file，保持“需重启”提示
    const mode = currentMode();
    const isFile = mode === "uploaded_file";
    srcBadge.textContent = MODE_LABEL[mode];
    srcBadge.title =
      mode === "uploaded_file" ? "source = uploaded_file：用节点内上传的文件"
        : mode === "audio" ? "source = audio：用 audio 输入端的音频"
          : "source = video：用 video 输入端的视频，自动提取音轨";
    // 上传按钮任何模式下都保留：点上传会自动切到「文件」模式
    fileBtn.style.display = "";
    fileBtn.title = isFile ? "选择音频/视频文件上传到 ComfyUI/input" : "上传音频/视频，并自动切换到「文件」模式";

    if (isFile) {
      const name = String(fileWidget?.value || "").trim();
      fileLabel.textContent = name || "未选择文件（支持音频 / 视频）";
      fileLabel.classList.toggle("is-empty", !name);
      fileLabel.title = name;
      if (!state.peaks) {
        empty.textContent = name
          ? "点「运行」后在此显示波形"
          : "点右侧「上传音频/视频」，或把文件拖到面板上";
      }
    } else {
      fileLabel.textContent =
        mode === "audio" ? "使用 audio 输入端的音频" : "使用 video 输入端的视频（自动提取音轨）";
      fileLabel.classList.add("is-empty");
      fileLabel.title = "";
      if (!state.peaks) empty.textContent = "接好输入后运行，在此显示波形";
    }
  }

  function clearPreview() {
    stop();
    state.audio = null;
    state.duration = 0;
    state.peaks = null;
    state.sampleRate = 0;
    state.playhead = 0;
    empty.textContent = "点「运行」后在此显示波形";
    empty.style.display = "flex";
    if (node.properties) node.properties.jyAudio = null;
    chipSr.textContent = "—";
    chipSr.classList.remove("is-accent");
    chipState.textContent = "待运行";
    refreshReadout();
  }

  async function uploadFile(file) {
    if (!file || staleBackend) return;
    fileBtn.disabled = true;
    fileBtn.textContent = "上传中…";
    try {
      const body = new FormData();
      body.append("image", file, file.name); // ComfyUI 统一的上传字段
      body.append("type", "input");
      body.append("subfolder", "");
      const resp = await fetch("/upload/image", { method: "POST", body });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      const name = data.subfolder ? `${data.subfolder}/${data.name}` : data.name;

      if (sourceWidget && currentMode() !== "uploaded_file") sourceWidget.value = "uploaded_file";
      if (fileWidget) {
        fileWidget.value = name;
        fileWidget.callback?.(name);
      }
      clearPreview();
      refreshSourceRow();
      hint.textContent = `已上传：${name} · 点「运行」开始分离`;
      node.setDirtyCanvas?.(true, true);
      app.graph?.setDirtyCanvas(true, true);
    } catch (err) {
      hint.textContent = `上传失败：${err.message || err}`;
    } finally {
      fileBtn.disabled = false;
      fileBtn.textContent = "⬆ 上传音频/视频";
    }
  }

  fileBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    fileInput.click();
  });
  fileInput.addEventListener("change", () => {
    const picked = fileInput.files?.[0];
    fileInput.value = ""; // 允许重复选同一个文件
    uploadFile(picked);
  });

  panel.addEventListener("dragover", (ev) => {
    if (currentMode() !== "uploaded_file") return;
    ev.preventDefault();
    ev.stopPropagation();
    panel.classList.add("is-drag");
  });
  panel.addEventListener("dragleave", () => panel.classList.remove("is-drag"));
  panel.addEventListener("drop", (ev) => {
    if (currentMode() !== "uploaded_file") return;
    ev.preventDefault();
    ev.stopPropagation();
    panel.classList.remove("is-drag");
    uploadFile(ev.dataTransfer?.files?.[0]);
  });

  if (sourceWidget) {
    const originalSourceCallback = sourceWidget.callback;
    sourceWidget.callback = function () {
      const result = originalSourceCallback?.apply(this, arguments);
      refreshSourceRow();
      return result;
    };
  }

  const domWidget = node.addDOMWidget("jy_audio_wave", "jy_audio_wave", panel, {
    serialize: false,
    hideOnZoom: false,
    getMinHeight: () => PANEL_HEIGHT,
    getMaxHeight: () => PANEL_HEIGHT,
    getHeight: () => PANEL_HEIGHT,
  });
  // 面板宽度跟随节点宽度（不用创建时的宽度缓存）
  const originalOnDraw = domWidget.options.onDraw;
  domWidget.options.onDraw = function (w) {
    const currentWidth = w.node?.size?.[0];
    if (currentWidth) w.width = currentWidth;
    if (originalOnDraw) return originalOnDraw.apply(this, arguments);
  };

  // ------------------------------------------------------------- widgets ---
  function startValue() {
    const v = Number(startWidget.value) || 0;
    return clamp(v, 0, state.duration || 1e9);
  }
  function endValue() {
    const v = Number(endWidget.value) || 0;
    return v <= 0 ? state.duration : clamp(v, 0, state.duration);
  }
  function writeWidget(widget, value) {
    const rounded = Math.round(value * 100) / 100;
    if (Number(widget.value) === rounded) return;
    widget.value = rounded;
    widget.callback?.(rounded);
  }
  function commitStart(t) {
    writeWidget(startWidget, clamp(t, 0, Math.max(0, endValue() - 0.05)));
    refreshReadout();
  }
  function commitEnd(t) {
    writeWidget(endWidget, clamp(t, startValue() + 0.05, state.duration || t));
    refreshReadout();
  }

  function refreshReadout() {
    const a = startValue();
    // 还没运行、拿不到时长时，读数直接反映控件里填的值
    const b = state.duration ? endValue() : Math.max(0, Number(endWidget.value) || 0);
    tStart.textContent = fmt(a);
    tEnd.textContent = fmt(b);
    spanLabel.textContent = `${Math.max(0, b - a).toFixed(2)}s`;
    markDirty();
    draw();
    node.graph?.setDirtyCanvas(true, true);
  }

  // ------------------------------------------------------------ playback ---
  function ensureAudio() {
    const url = node.properties?.jyAudio?.url;
    if (!url) return null;
    if (!state.audio || state.audio.dataset.src !== url) {
      const audio = new Audio();
      audio.preload = "auto";
      audio.src = url;
      audio.dataset.src = url;
      audio.addEventListener("ended", () => stop());
      state.audio = audio;
    }
    return state.audio;
  }

  function stop() {
    state.playing = false;
    btnPlay.classList.remove("is-on");
    btnPlay.textContent = "▶ 试听选区";
    if (state.audio) state.audio.pause();
  }

  function playSelection() {
    const audio = ensureAudio();
    if (!audio) {
      hint.textContent = "还没有可试听的音频，先运行一次节点";
      return;
    }
    if (state.playing) {
      stop();
      draw();
      return;
    }

    const begin = () => {
      audio.currentTime = startValue();
      audio.play().then(() => {
        state.playing = true;
        btnPlay.classList.add("is-on");
        btnPlay.textContent = "■ 停止";
        tick();
      }).catch(() => {
        hint.textContent = "预览音频已失效（临时文件被清理），重新运行一次即可";
      });
    };

    // 元数据没加载好时设置 currentTime 会被丢弃，等 readyState 就绪再定位
    if (audio.readyState >= 1) {
      begin();
    } else {
      hint.textContent = "正在载入预览音频…";
      audio.addEventListener("loadedmetadata", () => {
        hint.textContent = "拖动琥珀色手柄设置起止点 · 拖选区整体平移 · 点击定位播放头";
        begin();
      }, { once: true });
      audio.load();
    }
  }

  function tick() {
    if (!state.playing || !state.audio) return;
    const t = state.audio.currentTime;
    const a = startValue();
    const b = state.duration ? endValue() : (state.audio.duration || 0);
    state.playhead = t;
    if (t >= b - 0.01) {
      if (state.loop) {
        state.audio.currentTime = a;
        state.playhead = a;
      } else {
        stop();
        state.playhead = b;
      }
    }
    draw();
    if (state.playing) requestAnimationFrame(tick);
  }

  // -------------------------------------------------------------- drawing ---
  let canvasW = 0;
  let canvasH = 0;
  let dpr = 1;
  let layerDirty = true;
  const layer = document.createElement("canvas");

  function markDirty() {
    layerDirty = true;
  }

  function resize() {
    const rect = canvas.getBoundingClientRect();
    dpr = window.devicePixelRatio || 1;
    canvasW = Math.max(1, Math.round(rect.width));
    canvasH = Math.max(1, Math.round(rect.height));
    canvas.width = Math.round(canvasW * dpr);
    canvas.height = Math.round(canvasH * dpr);
    canvas.getContext("2d").setTransform(dpr, 0, 0, dpr, 0, 0);

    layer.width = canvas.width;
    layer.height = canvas.height;
    layer.getContext("2d").setTransform(dpr, 0, 0, dpr, 0, 0);
    markDirty();
    draw();
  }

  function columnPeaks(count) {
    // 把后端给的 buckets 压缩成 count 个像素列的 (min,max)
    const peaks = state.peaks || [];
    const n = peaks.length;
    const cols = new Array(count);
    if (!n) {
      for (let i = 0; i < count; i++) cols[i] = [0, 0];
      return cols;
    }
    const per = n / count;
    for (let x = 0; x < count; x++) {
      const a = Math.floor(x * per);
      const b = Math.max(a + 1, Math.floor((x + 1) * per));
      let lo = 0;
      let hi = 0;
      for (let i = a; i < b && i < n; i++) {
        lo = Math.min(lo, peaks[i][0]);
        hi = Math.max(hi, peaks[i][1]);
      }
      cols[x] = [lo, hi];
    }
    return cols;
  }

  function fillWave(ctx, cols, top, height, paint) {
    const mid = top + height * 0.5;
    const amp = height * 0.48;
    ctx.beginPath();
    for (let x = 0; x < cols.length; x++) {
      const [lo, hi] = cols[x];
      const y0 = mid - hi * amp;
      const y1 = mid - lo * amp;
      ctx.rect(x, y0, 1, Math.max(1, y1 - y0));
    }
    ctx.fillStyle = paint;
    ctx.fill();
  }

  // 静态层：背景、网格、波形、选区、手柄、标尺（只在数据/尺寸变化时重绘）
  function renderStatic() {
    const ctx = layer.getContext("2d");
    const w = canvasW;
    const h = canvasH;
    const waveH = h - WAVE_TOP - RULER_H - 4;

    ctx.clearRect(0, 0, w, h);

    const bg = ctx.createLinearGradient(0, 0, 0, h);
    bg.addColorStop(0, "rgba(13,16,21,.96)");
    bg.addColorStop(1, "rgba(8,10,14,.98)");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    // 竖向网格
    ctx.strokeStyle = "rgba(148,163,184,.07)";
    ctx.lineWidth = 1;
    for (let i = 1; i < 10; i++) {
      const x = Math.round((w * i) / 10) + 0.5;
      ctx.beginPath();
      ctx.moveTo(x, WAVE_TOP);
      ctx.lineTo(x, h - RULER_H);
      ctx.stroke();
    }

    const dur = state.duration || 0;
    const a = dur ? startValue() / dur : 0;
    const b = dur ? endValue() / dur : 0;
    const xa = clamp(a, 0, 1) * w;
    const xb = clamp(b, 0, 1) * w;

    // 中轴线
    const mid = WAVE_TOP + waveH / 2;
    ctx.strokeStyle = "rgba(148,163,184,.16)";
    ctx.beginPath();
    ctx.moveTo(0, mid);
    ctx.lineTo(w, mid);
    ctx.stroke();

    if (state.peaks) {
      const cols = columnPeaks(Math.max(1, Math.round(w)));
      // 未选中部分
      fillWave(ctx, cols, WAVE_TOP, waveH, "rgba(100,116,139,.45)");
      // 选中部分
      if (xb - xa >= 1) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(xa, 0, xb - xa, h);
        ctx.clip();
        const sel = ctx.createLinearGradient(0, WAVE_TOP, 0, WAVE_TOP + waveH);
        sel.addColorStop(0, "rgba(34,211,238,.10)");
        sel.addColorStop(1, "rgba(59,130,246,.10)");
        ctx.fillStyle = sel;
        ctx.fillRect(xa, 0, xb - xa, h);
        const grad = ctx.createLinearGradient(0, WAVE_TOP, 0, WAVE_TOP + waveH);
        grad.addColorStop(0, "rgba(103,232,249,.95)");
        grad.addColorStop(0.5, "rgba(56,189,248,.95)");
        grad.addColorStop(1, "rgba(59,130,246,.95)");
        fillWave(ctx, cols, WAVE_TOP, waveH, grad);
        ctx.restore();
      }
    }

    // 标尺
    ctx.font = "9px ui-monospace, SFMono-Regular, Menlo, monospace";
    ctx.textBaseline = "bottom";
    for (let i = 0; i <= 4; i++) {
      const x = (w - 1) * (i / 4);
      ctx.strokeStyle = "rgba(148,163,184,.20)";
      ctx.beginPath();
      ctx.moveTo(Math.round(x) + 0.5, h - RULER_H);
      ctx.lineTo(Math.round(x) + 0.5, h - RULER_H + 3);
      ctx.stroke();
      if (!dur) continue;
      const t = (dur * i) / 4;
      const text = `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
      ctx.textAlign = i === 0 ? "left" : i === 4 ? "right" : "center";
      ctx.fillStyle = "rgba(148,163,184,.42)";
      ctx.fillText(text, x, h - 2);
    }

    if (!dur) return;

    // 选区顶部高亮条
    if (xb - xa >= 1) {
      const bar = ctx.createLinearGradient(xa, 0, xb, 0);
      bar.addColorStop(0, "rgba(34,211,238,.85)");
      bar.addColorStop(1, "rgba(59,130,246,.85)");
      ctx.fillStyle = bar;
      ctx.fillRect(xa, 0, xb - xa, 2);
    }

    const handleTop = 5;
    const handleH = Math.min(26, waveH * 0.55);
    const paintHandle = (x, hot) => {
      ctx.strokeStyle = hot ? "#fcd34d" : "#fbbf24";
      ctx.lineWidth = hot ? 2 : 1.5;
      ctx.beginPath();
      ctx.moveTo(Math.round(x) + 0.5, WAVE_TOP);
      ctx.lineTo(Math.round(x) + 0.5, h - RULER_H);
      ctx.stroke();

      const grd = ctx.createLinearGradient(x - 5, 0, x + 5, 0);
      grd.addColorStop(0, hot ? "#fde68a" : "#fbbf24");
      grd.addColorStop(1, hot ? "#fbbf24" : "#f59e0b");
      ctx.fillStyle = grd;
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(x - 5, handleTop, 10, handleH, 4);
      else ctx.rect(x - 5, handleTop, 10, handleH);
      ctx.fill();

      ctx.fillStyle = "rgba(20,16,4,.42)";
      ctx.fillRect(x - 1.5, handleTop + handleH * 0.30, 3, 1.2);
      ctx.fillRect(x - 1.5, handleTop + handleH * 0.52, 3, 1.2);
    };

    paintHandle(xa, state.hover === "start" || state.mode === "start");
    paintHandle(xb, state.hover === "end" || state.mode === "end");
  }

  function drawPlayhead(ctx) {
    const dur = state.duration || 0;
    if (!dur) return;
    if (!state.playhead && !state.playing) return;
    const w = canvasW;
    const h = canvasH;
    const px = clamp(state.playhead / dur, 0, 1) * w;

    ctx.save();
    ctx.shadowColor = "rgba(226,232,240,.55)";
    ctx.shadowBlur = 6;
    ctx.strokeStyle = "rgba(248,250,252,.9)";
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(px, WAVE_TOP - 3);
    ctx.lineTo(px, h - RULER_H);
    ctx.stroke();
    ctx.restore();

    ctx.fillStyle = "rgba(248,250,252,.92)";
    ctx.beginPath();
    ctx.moveTo(px - 3.2, WAVE_TOP - 4);
    ctx.lineTo(px + 3.2, WAVE_TOP - 4);
    ctx.lineTo(px, WAVE_TOP + 1.6);
    ctx.closePath();
    ctx.fill();
  }

  function drawBubble(ctx) {
    if (!state.bubble) return;
    const { x, text } = state.bubble;
    ctx.font = "10px ui-monospace, SFMono-Regular, Menlo, monospace";
    const tw = ctx.measureText(text).width + 12;
    const bx = clamp(x - tw / 2, 2, Math.max(2, canvasW - tw - 2));
    const by = 34;
    ctx.fillStyle = "rgba(10,13,18,.94)";
    ctx.strokeStyle = "rgba(251,191,36,.5)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(bx, by, tw, 16, 4);
    else ctx.rect(bx, by, tw, 16);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#fde68a";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, bx + tw / 2, by + 8.5);
  }

  function draw() {
    if (!canvasW) return;
    if (layerDirty) {
      renderStatic();
      layerDirty = false;
    }
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, canvasW, canvasH);
    ctx.drawImage(layer, 0, 0, canvasW, canvasH);
    drawPlayhead(ctx);
    drawBubble(ctx);
  }

  // ---------------------------------------------------------- interaction ---
  function localX(ev) {
    const rect = canvas.getBoundingClientRect();
    return clamp(ev.clientX - rect.left, 0, rect.width);
  }

  function timeAt(x) {
    if (!state.duration) return 0;
    const rect = canvas.getBoundingClientRect();
    return (x / Math.max(1, rect.width)) * state.duration;
  }

  function hitTest(x) {
    if (!state.duration) return "seek";
    const rect = canvas.getBoundingClientRect();
    const xs = (startValue() / state.duration) * rect.width;
    const xe = (endValue() / state.duration) * rect.width;
    if (Math.abs(x - xs) <= HANDLE_HIT) return "start";
    if (Math.abs(x - xe) <= HANDLE_HIT) return "end";
    if (x > xs && x < xe) return "move";
    return "seek";
  }

  canvas.addEventListener("pointerdown", (ev) => {
    ev.stopPropagation();
    if (!state.duration) return;
    const x = localX(ev);
    const hit = hitTest(x);
    if (hit === "seek") {
      state.playhead = timeAt(x);
      if (state.audio && state.playing) state.audio.currentTime = state.playhead;
      draw();
      return;
    }
    state.mode = hit;
    if (hit === "move") state.grabOffset = timeAt(x) - startValue();
    canvas.setPointerCapture?.(ev.pointerId);
    canvas.style.cursor = hit === "move" ? "grabbing" : "ew-resize";
    markDirty();
    draw();
  });

  canvas.addEventListener("pointermove", (ev) => {
    if (!state.duration) return;
    const x = localX(ev);

    if (!state.mode) {
      const hit = hitTest(x);
      const next = hit === "seek" ? null : hit;
      canvas.style.cursor = next ? (next === "move" ? "grab" : "ew-resize") : "pointer";
      if (next !== state.hover) {
        state.hover = next;
        markDirty();
        draw();
      }
      return;
    }

    ev.preventDefault();
    const t = timeAt(x);
    if (state.mode === "start") {
      commitStart(t);
      state.bubble = { x, text: fmt(startValue()) };
    } else if (state.mode === "end") {
      commitEnd(t);
      state.bubble = { x, text: fmt(endValue()) };
    } else if (state.mode === "move") {
      const spanLen = endValue() - startValue();
      const newStart = clamp(t - state.grabOffset, 0, Math.max(0, state.duration - spanLen));
      writeWidget(startWidget, newStart);
      writeWidget(endWidget, newStart + spanLen);
      refreshReadout();
      state.bubble = { x, text: `${fmt(newStart)} → ${fmt(newStart + spanLen)}` };
    }
    draw();
  });

  function endDrag(ev) {
    if (state.mode) {
      state.mode = null;
      state.bubble = null;
      canvas.style.cursor = "pointer";
      if (state.audio && state.playing) state.audio.currentTime = startValue();
      markDirty();
      draw();
      node.graph?.setDirtyCanvas(true, true);
    }
    try {
      canvas.releasePointerCapture?.(ev.pointerId);
    } catch (e) {
      /* ignore */
    }
  }
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", endDrag);
  canvas.addEventListener("pointerleave", () => {
    if (!state.mode && state.hover) {
      state.hover = null;
      canvas.style.cursor = "pointer";
      markDirty();
      draw();
    }
  });

  // 双击：整段
  canvas.addEventListener("dblclick", (ev) => {
    ev.stopPropagation();
    if (!state.duration) return;
    writeWidget(startWidget, 0);
    writeWidget(endWidget, 0);
    refreshReadout();
  });

  btnPlay.addEventListener("click", (ev) => {
    ev.stopPropagation();
    playSelection();
  });
  btnLoop.addEventListener("click", (ev) => {
    ev.stopPropagation();
    state.loop = !state.loop;
    btnLoop.classList.toggle("is-on", state.loop);
  });
  btnAll.addEventListener("click", (ev) => {
    ev.stopPropagation();
    writeWidget(startWidget, 0);
    writeWidget(endWidget, 0);
    refreshReadout();
  });

  // 数字控件被手动修改时同步面板
  for (const widget of [startWidget, endWidget]) {
    const original = widget.callback;
    widget.callback = function () {
      const result = original?.apply(this, arguments);
      refreshReadout();
      return result;
    };
  }

  panel.addEventListener("pointerdown", (ev) => ev.stopPropagation());
  panel.addEventListener("wheel", (ev) => ev.stopPropagation(), { passive: true });

  // ------------------------------------------------------------ data sync ---
  function applyPreview(payload) {
    if (!payload) return;
    stop();
    state.audio = null; // 新音频，下次播放时重建
    hint.textContent = "拖动琥珀色手柄设置起止点 · 拖选区整体平移 · 点击定位播放头 · 双击整段";
    state.duration = Number(payload.duration) || 0;
    state.peaks = Array.isArray(payload.peaks) ? payload.peaks : null;
    state.sampleRate = Number(payload.sample_rate) || 0;
    state.playhead = 0;
    empty.style.display = state.peaks ? "none" : "flex";

    chipSr.textContent = state.sampleRate ? `${(state.sampleRate / 1000).toFixed(1)} kHz` : "—";
    chipSr.classList.add("is-accent");
    if (payload.cached) {
      chipState.textContent = "分轨已缓存";
    } else if (payload.elapsed != null) {
      chipState.textContent = `分离 ${Number(payload.elapsed).toFixed(1)}s`;
    } else {
      chipState.textContent = "已分离";
    }

    node.properties ||= {};
    node.properties.jyAudio = {
      url: payload.url,
      duration: state.duration,
      sample_rate: state.sampleRate,
      peaks: state.peaks,
      cached: payload.cached,
      elapsed: payload.elapsed,
    };

    refreshReadout();
  }

  function restore() {
    refreshSourceRow();
    const saved = node.properties?.jyAudio;
    if (!saved) {
      // 没有历史波形时也要把控件里的时间同步到读数（加载工作流后立即正确）
      refreshReadout();
      return;
    }
    applyPreview(saved);
    chipState.textContent = saved.cached ? "分轨已缓存" : "已就绪";
  }

  // --------------------------------------------------------------- startup ---
  const originalOnExecuted = node.onExecuted;
  node.onExecuted = function (message) {
    const result = originalOnExecuted?.apply(this, arguments);
    try {
      const payload = message?.jy_audio?.[0];
      if (payload) applyPreview(payload);
    } catch (err) {
      console.warn("[jy] audio crop preview failed:", err);
    }
    return result;
  };

  const originalOnRemoved = node.onRemoved;
  node.onRemoved = function () {
    stop();
    return originalOnRemoved?.apply(this, arguments);
  };

  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => resize()).observe(canvas);
  }
  node.__jyAudioRestore = restore;

  // 节点太矮时（控件太多）把节点高度撑到刚好放下面板。
  // 注意 ComfyUI 给 DOM widget 的容器高度比 getHeight() 少 20px（含边框/内边距）。
  const PANEL_SLACK = 20;
  function ensurePanelFits() {
    const wrap = domWidget.element || panel.parentElement;
    const applied = parseFloat(String(wrap?.style?.height || "0"));
    if (!applied || applied >= PANEL_HEIGHT - PANEL_SLACK - 2) return;
    const size = node.size || [360, 420];
    node.setSize?.([size[0], size[1] + (PANEL_HEIGHT - PANEL_SLACK - applied)]);
    node.setDirtyCanvas?.(true, true);
  }

  refreshSourceRow();
  requestAnimationFrame(() => {
    resize();
    restore();
    ensurePanelFits();
  });
}

app.registerExtension({
  name: "jy.mediaprocess.audio_crop",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_NAME && nodeData.display_name !== NODE_DISPLAY) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      try {
        stripStaleInputs(this);
        setup(this);
        // 波形面板需要的最小宽度
        if (!this.size || this.size[0] < 340) this.setSize?.([340, this.size?.[1] ?? 320]);
      } catch (err) {
        console.warn("[jy] audio crop UI failed:", err);
      }
      return result;
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const result = onConfigure?.apply(this, arguments);
      try {
        stripStaleInputs(this);
      } catch (err) {
        console.warn("[jy] strip stale inputs failed:", err);
      }
      // 序列化的控件值可能晚一拍才写入，稍后再同步一次读数
      setTimeout(() => this.__jyAudioRestore?.(), 30);
      setTimeout(() => this.__jyAudioRestore?.(), 400);
      return result;
    };
  },
});
