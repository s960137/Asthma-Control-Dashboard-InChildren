// PEF 吹氣判讀 PWA (frontend)
const CLASSES = ["控制良好", "部分控制", "控制不佳"];
const ADVICE = [
  "判讀屬控制良好。請依醫師的治療計畫持續規律用藥與追蹤。",
  "判讀屬部分控制。建議依醫師提供的氣喘行動計畫處理並留意症狀；症狀持續時請回診。",
  "判讀屬控制不佳。請依氣喘行動計畫使用緩解藥物；若症狀未改善或呼吸困難，請立即就醫。",
];
const ACCENT = "#e6007e", GRAPHITE = "#3a4046", LINE = "#e2e5e8", MUTED = "#6b737b";
const $ = (id) => document.getElementById(id);
const state = { w: 1, l3: false, tau: 0.6, result: null, modelKey: null };
const STATIC = !!window.PEF_STATIC;                    // GitHub Pages 線上試用版：瀏覽器端分析、不含模型

// ---------- 導覽 ----------
function showView(v) {
  document.querySelectorAll(".view").forEach((s) => s.classList.toggle("on", s.id === "v-" + v));
  document.querySelectorAll(".sidenav a").forEach((a) => a.classList.toggle("on", a.dataset.view === v));
  if (location.hash !== "#" + v) history.replaceState(null, "", "#" + v);
  window.scrollTo({ top: 0 });
  if (state.result) requestAnimationFrame(renderAll);   // canvases need a visible size
  if (v === "about") requestAnimationFrame(runCountUp);
  $("steps").classList.toggle("hidden", v === "home" || v === "about");
  moveGlow();
  eduTimer(v === "home");
  const view = $("v-" + v); if (view) { view.classList.remove("sweep"); void view.offsetWidth; view.classList.add("sweep"); }
}
document.addEventListener("pointermove", (e) => {     // 玻璃卡片的游標光暈
  const p = e.target.closest && e.target.closest(".panel"); if (!p) return;
  const r = p.getBoundingClientRect(); p.style.setProperty("--mx", `${e.clientX - r.left}px`); p.style.setProperty("--my", `${e.clientY - r.top}px`);
}, { passive: true });
document.querySelectorAll(".sidenav a").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); showView(a.dataset.view); }));
window.addEventListener("hashchange", () => showView(location.hash.slice(1) || "home"));
document.querySelectorAll("[data-go]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); showView(a.dataset.go); }));

function moveGlow() {                                 // 選單的桃紅滑塊移到目前頁面
  const a = document.querySelector(".sidenav a.on"), g = $("navGlow"); if (!a || !g) return;
  g.style.width = a.offsetWidth + "px"; g.style.height = a.offsetHeight + "px";
  g.style.transform = `translate(${a.offsetLeft}px, ${a.offsetTop}px)`; g.style.opacity = 1;
}
document.querySelectorAll(".sidenav a").forEach((a) => a.addEventListener("pointermove", (e) => {   // 折射高光跟著游標
  const r = a.getBoundingClientRect(); a.style.setProperty("--mx", `${e.clientX - r.left}px`); a.style.setProperty("--my", `${e.clientY - r.top}px`);
}, { passive: true }));
window.addEventListener("load", moveGlow);
if (window.ResizeObserver) new ResizeObserver(() => moveGlow()).observe(document.querySelector(".sidenav"));   // 版面切換（側欄↔底部列）時重新定位
if (document.fonts) document.fonts.ready.then(moveGlow);
$("sidenav").addEventListener("pointermove", (e) => {   // 選單背景的游標光暈（天氣卡同款）
  const r = e.currentTarget.getBoundingClientRect();
  e.currentTarget.style.setProperty("--nx", `${e.clientX - r.left}px`); e.currentTarget.style.setProperty("--ny", `${e.clientY - r.top}px`);
}, { passive: true });
$("sidenav").addEventListener("transitionend", (e) => { if (e.target === e.currentTarget && e.propertyName === "width") moveGlow(); });
function setNavCollapsed(on) {                         // 收合／展開選單，並記住選擇
  document.documentElement.classList.toggle("nav-collapsed", on);
  const b = $("navToggle"), label = on ? "展開選單" : "收合選單";
  b.setAttribute("aria-expanded", String(!on)); b.setAttribute("aria-label", label); b.title = label;
  document.querySelectorAll(".sidenav a").forEach((a) => { if (on) a.title = a.querySelector(".nav-t").textContent; else a.removeAttribute("title"); });
  try { localStorage.setItem("navCollapsed", on ? "1" : "0"); } catch {}
  moveGlow();
}
$("navToggle").addEventListener("click", () => setNavCollapsed(!document.documentElement.classList.contains("nav-collapsed")));
setNavCollapsed(document.documentElement.classList.contains("nav-collapsed"));

// ---------- 預估 PEF ----------
function predictedPef() {
  const a = +$("age").value, h = +$("height").value, w = +$("weight").value, male = $("sex").value === "male";
  if (!a || !h || !w) return null;
  return male ? 9.35 * a + 2.03 * h + 0.81 * w - 130.5 : 7.37 * a + 1.68 * h + 1.28 * w - 98.87;
}
const zoneOfPct = (p) => (p >= 80 ? 0 : p >= 50 ? 1 : 2);
const tag = (k, text) => `<span class="tag z${k}">${text ?? CLASSES[k]}</span>`;
function updateProfile() {
  const pred = predictedPef(), t = +$("truePef").value;
  $("predPef").textContent = pred ? pred.toFixed(0) : "—";
  if (pred && t > 0) {
    const pct = (t / pred) * 100;
    $("trueZone").innerHTML = `${tag(zoneOfPct(pct))}<small class="num">${pct.toFixed(1)}%</small>`;
  } else $("trueZone").innerHTML = `<span class="muted">未填實測值</span>`;
  if (state.result) renderVerdict();
}
["age", "height", "weight", "sex", "truePef"].forEach((id) => $(id).addEventListener("input", updateProfile));

// ---------- 判讀設定 ----------
document.querySelectorAll("#settingSeg button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("#settingSeg button").forEach((x) => { x.classList.remove("on"); x.setAttribute("aria-checked", "false"); });
  b.classList.add("on"); b.setAttribute("aria-checked", "true"); state.w = +b.dataset.w; renderVerdict();
}));
$("l3Enable").addEventListener("change", (e) => {
  state.l3 = e.target.checked; $("tau").disabled = !state.l3; $("tauWrap").classList.toggle("off", !state.l3); renderVerdict();
});
$("tau").addEventListener("input", (e) => { state.tau = +e.target.value; $("tauVal").textContent = "τ " + state.tau.toFixed(2); renderVerdict(); });
$("tauWrap").classList.add("off");

async function loadStatus() {
  if (STATIC) {
    $("modelChip").textContent = "線上試用版・不含模型";
    $("modelChip").title = "錄音、吹氣偵測與品質篩選在瀏覽器中執行；PEF 控制區間判讀需下載專案在本機執行";
    return;
  }
  try {
    const s = await (await fetch("/api/status")).json(), list = Object.values(s.models), n = list.filter((m) => m.loaded).length;
    $("modelChip").textContent = `模型 ${n}/${list.length} 已載入`;
    $("modelChip").title = list.map((m) => `${m.name}：${m.message}`).join("\n");
  } catch { $("modelChip").textContent = "後端未連線"; }
}


// ---------- 角色「漂亮Amber氣喘助理」 ----------
let mascotMood = "", mascotText = "";
fetch("/static/mascot.svg").then((r) => r.text()).then((t) => {
  const svg = t.replace(/width="\d+" height="\d+"/, "");
  // 兩處各用一份 SVG，漸層 id 加上前綴避免重複（重複時會引用到隱藏頁面那份而失去頭髮與瞳孔顏色）
  const uniq = (p) => svg.replace(/id="(\w+)G"/g, `id="${p}$1G"`).replace(/url\(#(\w+)G\)/g, `url(#${p}$1G)`);
  $("mascotFig").innerHTML = uniq("m-"); $("homeMascot").innerHTML = uniq("h-"); $("demoMascot").innerHTML = uniq("a-");
  say(mascotText || $("mascotSay").textContent, mascotMood || "normal"); renderEdu(eduIdx);
}).catch(() => {});
function moodOn(f, mood) { ["normal", "happy", "worry"].forEach((m) => f.style.setProperty("--m-" + m, mood === m ? 1 : 0)); }
function say(text, mood = "normal") {
  if (text === mascotText && mood === mascotMood) return;
  mascotText = text; mascotMood = mood;
  const f = $("mascotFig"), b = $("mascotSay");
  moodOn(f, mood);
  b.textContent = text; b.classList.remove("pop"); void b.offsetWidth; b.classList.add("pop");
}

// ---------- 繪圖工具 ----------
const MAGMA = [[0, 0, 4], [59, 15, 112], [140, 41, 129], [222, 73, 104], [254, 159, 109], [252, 253, 191]];
function cmap(t) {
  t = Math.max(0, Math.min(1, t)); const x = t * (MAGMA.length - 1), i = Math.min(Math.floor(x), MAGMA.length - 2), f = x - i;
  return MAGMA[i].map((c, k) => Math.round(c + (MAGMA[i + 1][k] - c) * f));
}
function fit(c) {   // match the canvas buffer to its displayed size for crisp lines
  const r = c.getBoundingClientRect(), d = window.devicePixelRatio || 1, ratio = c.height / c.width;
  if (r.width > 0) { c.width = Math.round(r.width * d); c.height = Math.round(r.width * ratio * d); }
  const ctx = c.getContext("2d"); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, c.width, c.height); ctx.scale(d, d);
  return { ctx, w: c.width / d, h: c.height / d };
}
const PAD = { l: 44, r: 10, t: 10, b: 22 };
function axes(g, xmax, ymin, ymax, ylab) {
  const { ctx, w, h } = g, W = w - PAD.l - PAD.r, H = h - PAD.t - PAD.b;
  const X = (x) => PAD.l + (x / xmax) * W, Y = (y) => PAD.t + (1 - (y - ymin) / (ymax - ymin)) * H;
  ctx.font = "11px " + getComputedStyle(document.body).fontFamily; ctx.fillStyle = MUTED; ctx.strokeStyle = LINE; ctx.lineWidth = 1;
  const step = xmax > 8 ? 2 : xmax > 3 ? 1 : 0.5;
  for (let x = 0; x <= xmax + 1e-9; x += step) {
    ctx.beginPath(); ctx.moveTo(X(x), PAD.t); ctx.lineTo(X(x), PAD.t + H); ctx.stroke();
    ctx.fillText(x.toFixed(step < 1 ? 1 : 0), X(x) - 5, h - 6);
  }
  ctx.fillText("秒", w - 18, h - 6);
  ctx.save(); ctx.translate(11, PAD.t + H / 2 + 18); ctx.rotate(-Math.PI / 2); ctx.fillText(ylab, 0, 0); ctx.restore();
  return { X, Y, W, H };
}
const span = (g, a, x0, x1, color) => { g.ctx.fillStyle = color; g.ctx.fillRect(a.X(x0), PAD.t, a.X(x1) - a.X(x0), a.H); };
function line(g, a, xs, ys, color, width = 1.5) {
  const { ctx } = g; ctx.strokeStyle = color; ctx.lineWidth = width; ctx.lineJoin = "round"; ctx.beginPath();
  xs.forEach((x, i) => { const px = a.X(x), py = a.Y(ys[i]); i ? ctx.lineTo(px, py) : ctx.moveTo(px, py); }); ctx.stroke();
}

// ---------- 錄音 ----------
let audioCtx, analyser, processor, mediaStream, chunks = [], recording = false, t0 = 0, rafId;
$("recBtn").addEventListener("pointerdown", (e) => {          // ripple
  const b = e.currentTarget, r = b.getBoundingClientRect(), s = document.createElement("span"), d = Math.max(r.width, r.height);
  s.className = "ripple"; s.style.cssText = `width:${d}px;height:${d}px;left:${e.clientX - r.left - d / 2}px;top:${e.clientY - r.top - d / 2}px`;
  b.appendChild(s); setTimeout(() => s.remove(), 650);
});
$("recBtn").addEventListener("click", () => (recording ? stopRec() : startRec()));

async function startRec() {
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 },
    });
  } catch (e) { $("recStatus").textContent = "無法使用麥克風：" + e.message; return; }
  audioCtx = new AudioContext();
  const src = audioCtx.createMediaStreamSource(mediaStream);
  analyser = audioCtx.createAnalyser(); analyser.fftSize = 2048; analyser.smoothingTimeConstant = 0;
  analyser.minDecibels = -100; analyser.maxDecibels = -25;
  processor = audioCtx.createScriptProcessor(4096, 1, 1);
  const mute = audioCtx.createGain(); mute.gain.value = 0;
  src.connect(analyser); src.connect(processor); processor.connect(mute); mute.connect(audioCtx.destination);
  chunks = [];
  processor.onaudioprocess = (e) => { if (recording) chunks.push(new Float32Array(e.inputBuffer.getChannelData(0))); };
  recording = true; t0 = performance.now();
  const b = $("recBtn"); b.classList.add("recording"); b.setAttribute("aria-label", "停止並分析");
  b.querySelector("use").setAttribute("href", "#i-stop");
  $("liveDot").classList.add("on"); $("recStatus").textContent = "錄音中：請用力吹一口氣，再按停止";
  say("開始囉！先安靜一下，再對著麥克風用力吹～");
  setStep("rec", "busy"); fit($("liveSpec")); drawLive(); $("feedbackPanel").classList.add("hidden");
}
function stopRec() {
  recording = false; cancelAnimationFrame(rafId);
  mediaStream.getTracks().forEach((t) => t.stop());
  const sr = audioCtx.sampleRate; audioCtx.close();
  const b = $("recBtn"); b.classList.remove("recording"); b.setAttribute("aria-label", "開始錄音");
  b.querySelector("use").setAttribute("href", "#i-mic"); $("liveDot").classList.remove("on");
  const n = chunks.reduce((s, c) => s + c.length, 0), pcm = new Float32Array(n); let o = 0;
  chunks.forEach((c) => { pcm.set(c, o); o += c.length; });
  if (n < sr * 0.5) { $("recStatus").textContent = "錄音太短，請再試一次"; setStep("rec", "fail"); return; }
  analyse(encodeWav(pcm, sr), "錄音");
}
const live = { hist: [], blowSec: 0, clipped: false, last: 0, lastUi: 0, start: 0, fromMic: false };
function resetLive() { const t = performance.now(); Object.assign(live, { hist: [], blowSec: 0, clipped: false, last: t, lastUi: 0, start: t, fromMic: true }); }
const warmedUp = () => performance.now() - live.start > 600;   // 先量 0.6 秒背景
function setTag(id, cls, text) { const el = $(id); el.className = "tag " + cls; el.textContent = text; }
function updateLiveUi(lvl, floor, st) {
  if (!warmedUp()) { $("fbNoise").textContent = "量測中"; setTag("fbNoiseTag", "zx", "請先保持安靜"); }
  else {
    $("fbNoise").textContent = `${floor.toFixed(0)} dBFS`;
    if (floor <= -50) setTag("fbNoiseTag", "pass", "安靜");
    else if (floor <= -40) setTag("fbNoiseTag", "review", "普通");
    else setTag("fbNoiseTag", "fail", "偏吵，請換安靜處");
  }
  if (warmedUp() && floor > -40) say("這裡有點吵，換個安靜的地方再吹吧", "worry");
  else if (live.blowSec >= 0.7) say("夠長了！吹完就可以按停止囉", "happy");
  else if (st === "blow") say("很好，繼續吹！", "happy");
  else if (st === "voice") say("噓～只要吹氣，不用說話喔", "worry");
  const S = { idle: ["等待吹氣", "zx", "請對麥克風吹氣"], blow: ["吹氣中", "pass", "很好，持續吹"], voice: ["像是說話", "review", "請保持安靜，只吹氣"], sound: ["有聲音", "zx", "請用力吹長一點"] }[st];
  $("fbState").textContent = S[0]; setTag("fbStateTag", S[1], S[2]);
  $("fbBlow").textContent = `${live.blowSec.toFixed(1)} / 0.7 秒以上`;
  const bar = $("fbBlowBar"); bar.style.width = Math.min(100, live.blowSec * 100) + "%"; bar.classList.toggle("ok", live.blowSec >= 0.7);
  $("fbLevel").style.width = Math.max(0, Math.min(100, (lvl + 70) / 70 * 100)) + "%";
  $("fbClip").classList.toggle("hidden", !live.clipped); if (live.clipped) setTag("fbClip", "fail", "音量過大（爆音），請稍微遠離");
}
function drawLive() {
  const sc = $("liveSpec"), sctx = sc.getContext("2d"), wc = $("liveWave"), g = fit(wc);
  const freq = new Uint8Array(analyser.frequencyBinCount), fdb = new Float32Array(analyser.frequencyBinCount), time = new Float32Array(analyser.fftSize);
  const maxBin = Math.floor((8000 / (audioCtx.sampleRate / 2)) * analyser.frequencyBinCount), colW = 3;
  const binHz = audioCtx.sampleRate / analyser.fftSize, lo = Math.ceil(100 / binHz);
  sctx.setTransform(1, 0, 0, 1, 0, 0); resetLive();
  const step = () => {
    if (!recording) return;
    const now = performance.now(), dt = (now - live.last) / 1000, el = (now - t0) / 1000; live.last = now;
    $("recTimer").innerHTML = `${el.toFixed(1)}<small> 秒</small>`;
    if (el > 12) { stopRec(); return; }
    analyser.getByteFrequencyData(freq);
    sctx.drawImage(sc, -colW, 0);
    const col = sctx.createImageData(colW, sc.height);
    for (let y = 0; y < sc.height; y++) {
      const [r, gg, bl] = cmap(freq[Math.floor((1 - y / sc.height) * maxBin)] / 255);
      for (let x = 0; x < colW; x++) { const k = (y * colW + x) * 4; col.data[k] = r; col.data[k + 1] = gg; col.data[k + 2] = bl; col.data[k + 3] = 255; }
    }
    sctx.putImageData(col, sc.width - colW, 0);
    analyser.getFloatTimeDomainData(time);           // 桃紅波形線
    const { ctx, w, h } = g; ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = LINE; ctx.beginPath(); ctx.moveTo(0, h / 2); ctx.lineTo(w, h / 2); ctx.stroke();
    ctx.strokeStyle = ACCENT; ctx.lineWidth = 1.6; ctx.beginPath();
    let ss = 0, pk = 0;
    for (let i = 0; i < time.length; i++) { const v = time[i]; ss += v * v; pk = Math.max(pk, Math.abs(v)); }
    for (let i = 0; i < time.length; i += 2) { const x = (i / time.length) * w, y = h / 2 - Math.max(-1, Math.min(1, time[i] * 2.2)) * (h / 2 - 4); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); }
    ctx.stroke();
    // 即時回饋：音量、背景噪音（近 4 秒第 20 百分位）、頻譜平坦度（寬頻為吹氣、偏低為人聲）
    const lvl = 20 * Math.log10(Math.sqrt(ss / time.length) + 1e-9);
    live.hist.push([now, lvl]); while (live.hist.length && now - live.hist[0][0] > 4000) live.hist.shift();
    const sorted = live.hist.map((e) => e[1]).sort((x, y) => x - y), floor = sorted[Math.floor(sorted.length * 0.2)];
    analyser.getFloatFrequencyData(fdb);
    let sl = 0, sp = 0, n = 0;
    for (let i = lo; i <= maxBin; i++) { const p = Math.pow(10, fdb[i] / 10) + 1e-20; sl += Math.log(p); sp += p; n++; }
    const flat = Math.exp(sl / n) / (sp / n);
    if (pk >= 0.99) live.clipped = true;
    const active = warmedUp() && lvl >= floor + 12 && lvl > -60;
    const st = !active ? "idle" : flat >= 0.25 ? "blow" : flat < 0.12 ? "voice" : "sound";
    if (st === "blow") live.blowSec += dt;
    if (now - live.lastUi > 100) { live.lastUi = now; updateLiveUi(lvl, floor, st); }
    rafId = requestAnimationFrame(step);
  };
  step();
}
function encodeWav(pcm, sr) {
  const buf = new ArrayBuffer(44 + pcm.length * 2), v = new DataView(buf);
  const w = (o, s) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)));
  w(0, "RIFF"); v.setUint32(4, 36 + pcm.length * 2, true); w(8, "WAVE"); w(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, sr, true);
  v.setUint32(28, sr * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); w(36, "data"); v.setUint32(40, pcm.length * 2, true);
  for (let i = 0; i < pcm.length; i++) v.setInt16(44 + i * 2, Math.max(-1, Math.min(1, pcm[i])) * 0x7fff, true);
  return new Blob([buf], { type: "audio/wav" });
}
$("fileInput").addEventListener("change", (e) => { const f = e.target.files[0]; live.fromMic = false; live.clipped = false; if (f) analyse(f, f.name); e.target.value = ""; });

// ---------- 分析 ----------
const STEP_WORD = {        // 流程進度列的狀態文字：顏色只是輔助，文字說清楚
  rec: { busy: "錄音中", done: "錄音已完成", fail: "太短" },
  l1: { busy: "分析中", done: "有吹氣", warn: "需確認", fail: "沒有偵測到吹氣" },
  l2: { done: "錄音可分析", fail: "需要重錄" },
  model: { done: "已判讀", skip: "線上版不含模型" },
  l3: { skip: "未啟用", done: "信心足夠", fail: "信心不足" },
  out: { done: "已提供結果", fail: "這次無法提供判讀結果" },
};
function setStep(k, cls) {
  const li = document.querySelector(`#steps [data-k="${k}"]`); li.className = cls;
  const w = (STEP_WORD[k] || {})[cls]; if (w) li.dataset.s = w; else delete li.dataset.s;
}
async function analyse(blob, name) {
  ["l1", "l2", "model", "l3", "out"].forEach((k) => setStep(k, "")); setStep("rec", "done"); setStep("l1", "busy");
  $("recStatus").textContent = "分析中…";
  const fd = new FormData(); fd.append("file", blob, name.endsWith(".wav") || name.includes(".") ? name : "recording.wav");
  try {
    let j;
    if (STATIC) j = await PEFLocal.analyse(blob);
    else {
      const r = await fetch("/api/analyze", { method: "POST", body: fd }); j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.statusText);
    }
    state.result = j;
    ["analysisEmpty", "verdictEmpty"].forEach((id) => $(id).classList.add("hidden"));
    ["analysisBody", "verdictBody"].forEach((id) => $(id).classList.remove("hidden"));
    $("recStatus").textContent = `分析完成（${name}，${j.waveform.duration.toFixed(1)} 秒）`;
    state.measuredAt = new Date();
    renderAll(); renderFeedback();
    if (savedPmPlace()) fetchPm(true);
  } catch (e) { $("recStatus").textContent = "分析失敗：" + e.message; setStep("l1", "fail"); say("分析時出了點問題，再試一次看看", "worry"); }
}
function renderAll() { renderL1(); renderL2(); renderInput(); renderVerdict(); }

function renderL1() {
  const { waveform: wf, layer1: l1 } = state.result, seg = l1.segment;
  const flagText = { ok: ["pass", "正常"], review: ["review", "可疑，仍保留"], no_blow: ["fail", "未偵測到吹氣"] }[l1.flag];
  $("l1Tag").className = "tag " + flagText[0]; $("l1Tag").textContent = flagText[1];
  setStep("l1", l1.flag === "no_blow" ? "fail" : l1.flag === "review" ? "warn" : "done");
  let g = fit($("l1Wave")), a = axes(g, wf.duration, -1, 1, "振幅");
  if (seg) span(g, a, seg.start, seg.end, "rgba(230,0,126,.12)");
  g.ctx.fillStyle = GRAPHITE; const n = wf.max.length;
  for (let i = 0; i < n; i++) { const x = a.X((i / n) * wf.duration); g.ctx.fillRect(x, a.Y(wf.max[i]), Math.max(1, a.W / n), Math.max(1, a.Y(wf.min[i]) - a.Y(wf.max[i]))); }
  g = fit($("l1Score")); const ymax = Math.max(0.05, ...l1.blow_score) * 1.1; a = axes(g, wf.duration, 0, ymax, "吹氣分數");
  if (seg) span(g, a, seg.start, seg.end, "rgba(230,0,126,.12)");
  l1.frame_time.forEach((t, i) => { if (l1.voiced[i]) { g.ctx.fillStyle = "#a61b1b"; g.ctx.fillRect(a.X(t), a.Y(0) - 4, 1.5, 4); } });
  line(g, a, l1.frame_time, l1.blow_score, ACCENT);
  $("l1Info").innerHTML = seg
    ? `<span>吹氣片段 <b class="num">${seg.start.toFixed(2)}–${seg.end.toFixed(2)} 秒</b></span><span>長度 <b class="num">${seg.duration.toFixed(2)} 秒</b></span><span>人聲音框 <b class="num">${(seg.voiced_frac * 100).toFixed(0)}%</b></span><span class="muted">桃紅區域：選到的吹氣　深紅刻度：有音高（人聲）</span>`
    : `<span>未找到符合條件的吹氣片段</span>`;
}
function renderL2() {
  const { layer2: l2, waveform: wf } = state.result, ch = l2.checks;
  $("l2Tag").className = "tag " + (ch.all_pass ? "pass" : "fail"); $("l2Tag").textContent = ch.all_pass ? "通過" : "未通過";
  setStep("l2", ch.all_pass ? "done" : "fail");
  if (l2.rms_db.length) {
    const g = fit($("l2Energy")), lo = Math.min(...l2.rms_db) - 3, hi = Math.max(...l2.rms_db) + 3, a = axes(g, wf.duration, lo, hi, "能量 dB");
    if (l2.event) span(g, a, l2.event.start, l2.event.end, "rgba(58,64,70,.10)");
    line(g, a, l2.times, l2.rms_db, GRAPHITE);
    const { ctx } = g; ctx.setLineDash([5, 4]); ctx.strokeStyle = ACCENT; ctx.beginPath(); ctx.moveTo(PAD.l, a.Y(l2.threshold_db)); ctx.lineTo(PAD.l + a.W, a.Y(l2.threshold_db)); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = MUTED; ctx.textAlign = "right"; ctx.fillText(`門檻 ${l2.threshold_db.toFixed(1)} dB`, PAD.l + a.W - 4, a.Y(l2.threshold_db) + 13); ctx.textAlign = "left";
  }
  const fmt = { long: (v) => v.toFixed(2) + " 秒", clear: (v) => v.toFixed(1) + " dB", full: (v) => v.toFixed(2) };
  $("l2Checks").innerHTML = ["long", "clear", "full"].map((k) =>
    `<div class="check lift ${ch[k].pass ? "pass" : "fail"}"><div class="t">${ch[k].label}<span class="tag ${ch[k].pass ? "pass" : "fail"}">${ch[k].pass ? "通過" : "未通過"}</span></div>
     <div class="v num">${fmt[k](ch[k].value)}</div><small>${ch[k].metric}　${ch[k].rule}</small></div>`).join("");
}
function renderInput() {
  const mi = state.result.model_input, c = $("melCanvas"), g = fit(c), mel = mi.mel, F = mel.length, Tn = mel[0].length;
  const off = document.createElement("canvas"); off.width = Tn; off.height = F;
  const img = off.getContext("2d").createImageData(Tn, F), flat = mel.flat(), lo = Math.min(...flat), hi = Math.max(...flat);
  for (let fq = 0; fq < F; fq++) for (let t = 0; t < Tn; t++) {
    const [r, gg, b] = t >= mi.frames ? [238, 240, 242] : cmap((mel[fq][t] - lo) / (hi - lo + 1e-9)), k = ((F - 1 - fq) * Tn + t) * 4;
    img.data[k] = r; img.data[k + 1] = gg; img.data[k + 2] = b; img.data[k + 3] = 255;
  }
  off.getContext("2d").putImageData(img, 0, 0);
  const { ctx, w, h } = g; ctx.imageSmoothingEnabled = false; ctx.drawImage(off, PAD.l, PAD.t, w - PAD.l - PAD.r, h - PAD.t - PAD.b);
  ctx.fillStyle = MUTED; ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
  ctx.fillText("時間框（10 ms／框，共 128 框）", w / 2 - 70, h - 6);
  ctx.save(); ctx.translate(11, h / 2 + 34); ctx.rotate(-Math.PI / 2); ctx.fillText("梅爾頻帶 1–64", 0, 0); ctx.restore();
  $("inputInfo").innerHTML = `<span>有效吹氣 <b class="num">${mi.effective_sec.toFixed(2)} 秒</b>（${Math.min(mi.frames, 128)}／128 框${mi.frames < 128 ? "，其餘補零" : ""}）</span>
    <span>1 kHz 以上高頻能量占比 <b class="num">${mi.hf_ratio.toFixed(3)}</b></span><span>z 分數 <b class="num">${mi.hf_z.toFixed(2)}</b></span>`;
  setStep("model", Object.keys(state.result.models).length ? "done" : STATIC ? "skip" : "");
}

// ---------- 判讀 ----------
const ZONE_MSG = [
  "目前控制良好，維持日常治療與定期追蹤。",
  "控制不完全，請依行動計畫處理並留意症狀變化。",
  "控制不佳，請依行動計畫用藥，必要時立即就醫。",
];
const SHORT = { densenet201: "DenseNet201", efficientnet_b0: "EfficientNet-B0" };
function decide(probs, w) {
  const p = probs.map((v, i) => v * (i === 2 ? w : 1)), s = p.reduce((a, b) => a + b, 0), q = p.map((v) => v / s);
  const k = q.indexOf(Math.max(...q)); return { q, k, conf: q[k] };
}
const abstain = (d) => state.l3 && d.conf < state.tau;
const zoneText = (k) => `<span class="ztxt z${k}"><i></i>${CLASSES[k]}</span>`;
const pct = (v) => (v * 100).toFixed(1) + "%";

function renderVerdict() {
  if (!state.result) return;
  const r = state.result, ms = r.models, keys = Object.keys(ms);
  if (!keys.length) { renderNoModel(r); return; }
  const sel = $("modelSel");
  if (sel.options.length !== keys.length) sel.innerHTML = keys.map((k) => `<option value="${k}">${SHORT[k] || k} 多模態</option>`).join("");
  if (!keys.includes(state.modelKey)) state.modelKey = keys[0];
  sel.value = state.modelKey;

  const main = decide(ms[state.modelKey].probs, state.w), l1ok = r.layer1.flag !== "no_blow", l2ok = r.layer2.checks.all_pass;
  const gate = !l1ok ? "第一層未偵測到吹氣" : !l2ok ? "第二層錄音品質未通過" : abstain(main) ? "第三層信心不足" : null;
  setStep("l3", !state.l3 ? "skip" : abstain(main) ? "fail" : "done");
  setStep("out", gate ? "fail" : "done");

  // hero
  $("heroMeta").textContent = `${SHORT[state.modelKey] || ""} 多模態　設定 ${state.w === 1 ? "A" : "B"}　第三層${state.l3 ? `啟用（τ ${state.tau.toFixed(2)}）` : "未啟用"}`;
  const g = $("gauge"); g.classList.toggle("off", !!gate);
  g.querySelectorAll(".arc").forEach((a) => a.classList.toggle("on", !gate && a.classList.contains("a" + main.k)));
  $("needle").style.transform = `rotate(${[60, 0, -60][main.k]}deg)`;
  if (gate) {
    $("heroZone").className = "zx"; $("heroZone").textContent = "不輸出判定";
    $("heroConf").textContent = ""; $("heroMsg").textContent = `${gate}，建議重新吹氣。`;
  } else {
    $("heroZone").className = "z" + main.k; $("heroZone").textContent = CLASSES[main.k];
    $("heroConf").textContent = `信心 ${pct(main.conf)}`; $("heroMsg").textContent = ZONE_MSG[main.k];
  }
  renderMetrics(gate ? null : main.k);
  renderScale(gate ? null : main.k);
  renderActions(gate ? null : main.k);
  renderDev(keys, ms);

  $("summaryBar").classList.remove("hidden");
  $("summaryBar").innerHTML = `<span>最近一次結果</span>${gate ? tag("x", "不輸出判定") : tag(main.k)}<span class="muted">${gate || `信心 ${pct(main.conf)}`}</span>
    <a class="btn" href="#verdict" onclick="event.preventDefault();showView('verdict')">查看判讀</a>`;
}
function renderNoModel(r) {                            // 沒有模型（線上試用版或未放權重）：只呈現錄音品質
  const l1ok = r.layer1.flag !== "no_blow", l2ok = r.layer2.checks.all_pass;
  const gate = !l1ok ? "第一層未偵測到吹氣" : !l2ok ? "第二層錄音品質未通過" : null;
  setStep("l3", "skip"); setStep("out", gate ? "fail" : "");
  const g = $("gauge"); g.classList.add("off"); g.querySelectorAll(".arc").forEach((a) => a.classList.remove("on"));
  $("heroMeta").textContent = STATIC ? "線上試用版　錄音品質檢查" : "模型尚未載入";
  $("heroZone").className = "zx"; $("heroConf").textContent = "";
  if (gate) { $("heroZone").textContent = "請再錄一次"; $("heroMsg").textContent = `${gate}，建議重新吹氣。`; }
  else {
    $("heroZone").textContent = "錄音合格";
    $("heroMsg").textContent = STATIC ? "這段錄音可以判讀。線上試用版不含模型，PEF 控制區間請下載專案在本機執行。"
      : "請把權重檔放到 models 資料夾後重新啟動。";
  }
  renderMetrics(null); renderScale(null); renderActions(gate ? null : "ok");
  $("devLegend").innerHTML = `<span class="muted">${STATIC ? "線上試用版不含模型，沒有推論細節" : "模型尚未載入"}</span>`;
  $("devChart").innerHTML = ""; $("devRows").innerHTML = ""; $("devDetails").classList.add("hidden");
  const src = document.querySelector("#v-verdict .src-tag:not(.inst)"); if (src) src.textContent = "來源：吹氣錄音・品質檢查";
  $("summaryBar").classList.remove("hidden");
  $("summaryBar").innerHTML = `<span>最近一次結果</span>${gate ? tag("x", "請再錄一次") : tag(0, "錄音合格")}<span class="muted">${gate || (STATIC ? "線上試用版不含模型" : "模型尚未載入")}</span>
    <a class="btn" href="#verdict" onclick="event.preventDefault();showView('verdict')">查看判讀</a>`;
}
function renderMetrics(k) {
  const p = predictedPef(), t = +$("truePef").value;
  $("mPred").textContent = p ? p.toFixed(0) : "—";
  $("mPredSub").textContent = p ? (k === null ? "依年齡、身高、體重、性別" : `本次判讀約對應 ${zoneRange(p, k)} L/min`) : "請在「量測」填寫基本資料";
  if (p && t > 0) {
    const pc = (t / p) * 100;
    $("mTrue").innerHTML = `<span class="num big">${t}</span><span class="u">L/min</span>`;
    $("mTrueSub").innerHTML = `預估值的 ${pc.toFixed(1)}%　${zoneText(zoneOfPct(pc))}`;
  } else { $("mTrue").innerHTML = `<span class="muted">未填寫</span>`; $("mTrueSub").textContent = "在「量測」填入流速計實測值即可對照"; }
}
function zoneRange(p, k) { const g = Math.round(p * 0.8), y = Math.round(p * 0.5); return k === 0 ? "≥ " + g : k === 1 ? `${y}–${g}` : "< " + y; }
function renderScale(k) {
  const p = predictedPef(), t = +$("truePef").value, MAX = 130, X = (v) => Math.min(100, (v / MAX) * 100);
  if (!p) { $("pefScale").innerHTML = `<p class="muted">請先在「量測」填寫年齡、身高、體重與性別。</p>`; return; }
  const segs = [[2, 0, 50], [1, 50, 80], [0, 80, MAX]];
  let marks = `<span class="mk pred" style="left:${X(100)}%"><em>預估 ${p.toFixed(0)}</em></span>`;
  let gap = "";
  if (t > 0) {
    const pc = (t / p) * 100, d = Math.round(p * 0.8 - t);
    marks += `<span class="mk true" style="left:${X(pc)}%"><em>實測 ${t}</em></span>`;
    gap = d > 0 ? `距控制良好下限 <b class="num">${Math.round(p * 0.8)}</b> L/min 還差 <b class="num">${d}</b> L/min` : `高於控制良好下限 <b class="num">${-d}</b> L/min`;
  }
  $("pefScale").innerHTML = `<div class="scale">${segs.map(([z, a, b]) => `<i class="sg s${z} ${k === z ? "cur" : ""}" style="left:${X(a)}%;width:${X(b) - X(a)}%"></i>`).join("")}${marks}</div>
    <div class="scale-t"><span style="left:0">0</span><span style="left:${X(50)}%">${Math.round(p * 0.5)}</span><span style="left:${X(80)}%">${Math.round(p * 0.8)}</span><span style="left:${X(100)}%">${p.toFixed(0)}</span></div>
    <div class="scale-legend"><span>${zoneText(2)} &lt; 50%</span><span>${zoneText(1)} 50–80%</span><span>${zoneText(0)} ≥ 80%</span></div>
    ${gap ? `<p class="gapline">${gap}</p>` : k !== null ? `<p class="gapline">本次判讀 ${zoneText(k)} 對應 ${zoneRange(p, k)} L/min；模型判讀區間，不直接估計 PEF 數值</p>` : ""}`;
}
const ACTIONS = {
  0: [["i-pill", "維持日常用藥與定期回診"], ["i-chart", "持續記錄症狀與 PEF，作為比較基準"]],
  1: [["i-pill", "依行動計畫使用緩解藥物"], ["i-eye", "留意咳嗽、喘鳴與夜間症狀"], ["i-call", "24–48 小時未改善，請聯絡醫師"]],
  2: [["i-pill", "立即依行動計畫使用緩解藥物"], ["i-alert", "呼吸困難或用藥無效，立即就醫或撥打 119"], ["i-bag", "就醫時攜帶目前使用的藥物"]],
  x: [["i-mic", "到安靜處，嘴巴靠近麥克風"], ["i-wave", "深吸一口氣，用力吹長一點"], ["i-clock", "按下錄音後停 1 秒再吹"]],
  ok: [["i-check", "這段錄音通過吹氣偵測與品質篩選"], ["i-cpu", "PEF 控制區間由模型判讀，請在本機版查看"], ["i-chart", "可多吹幾次，練習吹得又長又穩"]],
};
function renderActions(k) {
  $("actionList").innerHTML = ACTIONS[k === null ? "x" : k].map(([ic, t]) => `<li><svg class="ic"><use href="#${ic}"/></svg><span>${t}</span></li>`).join("");
}
function renderDev(keys, ms) {
  const label = state.w === 1 ? "設定 A" : "設定 B";
  $("devLegend").innerHTML = keys.map((k, i) => `<span><i class="m${i}"></i>${SHORT[k] || k}</span>`).join("") + `<span class="muted">${label}之三類分數</span>`;
  const ds = keys.map((k) => decide(ms[k].probs, state.w));
  $("devChart").innerHTML = CLASSES.map((c, ci) => `<div class="hb"><span class="hb-l">${c}</span><div class="hb-bars">${ds.map((d, i) =>
    `<div class="hb-row"><div class="hb-t"><div class="hb-f m${i}" style="width:${(d.q[ci] * 100).toFixed(1)}%"></div></div><span class="num">${pct(d.q[ci])}</span></div>`).join("")}</div></div>`).join("");
  $("devRows").innerHTML = keys.map((k) => {
    const A = decide(ms[k].probs, 1), B = decide(ms[k].probs, 3);
    const cell = (d) => `${zoneText(d.k)}<span class="num muted">${pct(d.conf)}</span>${abstain(d) ? `<span class="muted">不輸出</span>` : ""}`;
    return `<div class="dev-row"><b>${ms[k].name}</b><span>設定 A ${cell(A)}</span><span>設定 B ${cell(B)}</span><span class="muted">${(ms[k].probs.map((v) => v.toFixed(3)).join(" / "))}</span></div>`;
  }).join("");
}

// 進階判定設定
$("advBtn").addEventListener("click", (e) => {
  e.stopPropagation(); const open = $("advPanel").classList.toggle("hidden") === false;
  $("advBtn").setAttribute("aria-expanded", open);
});
document.addEventListener("click", (e) => { if (!e.target.closest(".adv-wrap")) { $("advPanel").classList.add("hidden"); $("advBtn").setAttribute("aria-expanded", false); } });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $("advPanel").classList.add("hidden"); $("advBtn").setAttribute("aria-expanded", false); } });
$("modelSel").addEventListener("change", (e) => { state.modelKey = e.target.value; renderVerdict(); });

// ---------- 本次錄音回饋 ----------
function renderFeedback() {
  const r = state.result, l1 = r.layer1, ch = r.layer2.checks, items = [];
  if (l1.flag === "no_blow") items.push(["fail", "沒有偵測到吹氣", "嘴巴靠近麥克風，深吸一口氣後用力、快速地吹出。"]);
  else if (l1.flag === "review") items.push(["review", `錄到較多人聲（片段中 ${(l1.segment.voiced_frac * 100).toFixed(0)}% 的音框有音高）`, "吹氣時請周圍保持安靜，也不要邊吹邊出聲。"]);
  else items.push(["pass", `偵測到吹氣片段（${l1.segment.duration.toFixed(2)} 秒）`, ""]);
  items.push(ch.long.pass ? ["pass", `主要聲響持續 ${ch.long.value.toFixed(2)} 秒，夠長`, ""]
    : ["fail", `吹氣太短（${ch.long.value.toFixed(2)} 秒，需 ≥ 0.7 秒）`, "請一口氣吹長一點，持續到吹不出來為止。"]);
  items.push(ch.clear.pass ? ["pass", `訊噪比 ${ch.clear.value.toFixed(1)} dB，夠清楚`, ""]
    : ["fail", `環境太吵或吹氣太小聲（訊噪比 ${ch.clear.value.toFixed(1)} dB，需 ≥ 28 dB）`, "請到安靜的地方，嘴巴靠近麥克風再吹一次。"]);
  items.push(ch.full.pass ? ["pass", `補零比例 ${ch.full.value.toFixed(2)}，夠完整`, ""]
    : ["fail", `吹氣太接近錄音開頭或結尾（補零比例 ${ch.full.value.toFixed(2)}，需 ≤ 0.4）`, "按下開始後先停 1 秒再吹，吹完停 1 秒再按停止。"]);
  if (live.fromMic && live.clipped) items.push(["review", "錄音有爆音", "音量超過麥克風上限，請稍微遠離麥克風。"]);
  const ok = l1.flag !== "no_blow" && ch.all_pass;
  items.unshift(ok ? ["pass", "錄音品質合格，可以判讀", STATIC ? "線上試用版只檢查錄音品質；PEF 控制區間請在本機版查看。" : "結果請到「判讀」頁查看。"] : ["fail", "這次錄音未達判讀條件", "請依下列建議重新吹氣。"]);
  say(ok ? (STATIC ? "錄音合格！吹得很棒，這段錄音可以拿來判讀喔" : "錄音合格！到「判讀」看看結果吧") : "差一點點，照下面的建議再吹一次！", ok ? "happy" : "worry");
  const mark = { pass: "通過", review: "注意", fail: "未通過" };
  $("feedbackList").innerHTML = items.map(([lv, t, tip]) => `<li><span class="tag ${lv}">${mark[lv]}</span><div><b>${t}</b>${tip ? `<p>${tip}</p>` : ""}</div></li>`).join("");
  $("feedbackPanel").classList.remove("hidden");
}

// ---------- PM2.5（Open-Meteo 空氣品質，模式估計值） ----------
function savedPmPlace() { try { return localStorage.getItem("pmPlace"); } catch { return null; } }
function aqiInfo(a) {
  if (a <= 50) return [0, "良好"];
  if (a <= 100) return [1, "普通"];
  return [2, a <= 150 ? "對敏感族群不健康" : a <= 200 ? "不健康" : a <= 300 ? "非常不健康" : "危害"];
}
async function getPlace() {
  const sel = $("pmPlace"), v = sel.value;
  if (v === "geo") {
    const pos = await new Promise((res, rej) => navigator.geolocation.getCurrentPosition(res, rej, { timeout: 10000, maximumAge: 600000 }));
    return { v, lat: pos.coords.latitude, lon: pos.coords.longitude, place: "目前位置" };
  }
  const [lat, lon] = v.split(",").map(Number); return { v, lat, lon, place: sel.options[sel.selectedIndex].text };
}
const AQ_TIP = [
  ["今天空氣良好", "很適合到戶外活動！不過緩解藥物還是要隨身帶著喔。", "happy"],
  ["今天空氣普通", "對空氣比較敏感的孩子，戶外劇烈運動時留意咳嗽或喘。", "normal"],
  ["今天空氣品質不佳", "減少戶外劇烈運動，外出可以配戴口罩；有不舒服請依氣喘行動計畫處理。", "worry"],
];
async function fetchPm() {
  $("mPm").innerHTML = `<span class="muted">查詢中…</span>`; $("mPmSub").textContent = "";
  $("aTag").className = "tag zx"; $("aTag").textContent = "查詢中…";
  try {
    const { v, lat, lon, place } = await getPlace();
    const url = `https://air-quality-api.open-meteo.com/v1/air-quality?latitude=${lat.toFixed(2)}&longitude=${lon.toFixed(2)}&current=pm2_5,pm10,us_aqi&timezone=auto`;
    const c = (await (await fetch(url)).json()).current;
    if (!c || c.pm2_5 == null) throw new Error("沒有取得資料");
    try { localStorage.setItem("pmPlace", v); } catch {}
    const [z, name] = aqiInfo(c.us_aqi), hhmm = c.time.slice(11, 16);
    tickNum($("aPm25"), c.pm2_5, (x) => x.toFixed(1));
    $("aPm10").textContent = c.pm10 != null ? c.pm10.toFixed(0) : "--";
    $("aAqi").textContent = c.us_aqi; $("aTime").textContent = hhmm;
    $("aTag").className = "tag z" + z; $("aTag").textContent = name;
    const mk = $("aMark"); mk.style.left = Math.min(100, c.us_aqi / 300 * 100) + "%"; mk.classList.add("on");
    $("aMsg").textContent = `${place}：${AQ_TIP[z][0]}。${AQ_TIP[z][1]}`;
    $("mPm").innerHTML = `<span class="num big">${c.pm2_5.toFixed(1)}</span><span class="u">µg/m³</span>`;
    $("mPmSub").innerHTML = `<span class="tag z${z}">AQI ${c.us_aqi} ${name}</span>　${place} ${hhmm}`;
    $("pmBtn").title = "資料來源：Open-Meteo（CAMS 模式估計值，非測站實測）";
    setCtx("air", { title: AQ_TIP[z][0], text: `${place}的 PM2.5 約 ${c.pm2_5.toFixed(0)} µg/m³。${AQ_TIP[z][1]}`, mood: AQ_TIP[z][2] });
  } catch (e) {
    $("mPm").innerHTML = `<span class="muted">無法取得</span>`;
    const msg = e && e.message ? e.message : "定位被拒絕或網路未連線，可改選縣市";
    $("mPmSub").textContent = msg; $("aTag").className = "tag zx"; $("aTag").textContent = "無法取得"; $("aMsg").textContent = msg + "。";
  }
}
function refreshEnv() { fetchPm(); fetchWeather(); }
$("pmBtn").addEventListener("click", () => fetchPm());
$("airBtn").addEventListener("click", refreshEnv);
$("pmPlace").addEventListener("change", refreshEnv);
try { const sp = savedPmPlace(); if (sp) $("pmPlace").value = sp; } catch {}


// ---------- 天氣（Open-Meteo 預報） ----------
function wmo(c) {
  if (c === 0) return ["晴", "i-sun"]; if (c <= 2) return ["晴時多雲", "i-cloud-sun"]; if (c === 3) return ["陰", "i-cloud"];
  if (c <= 48) return ["霧", "i-fog"]; if (c <= 57) return ["毛毛雨", "i-rain"]; if (c <= 67) return ["雨", "i-rain"];
  if (c <= 77) return ["雪", "i-snow"]; if (c <= 82) return ["陣雨", "i-rain"]; return ["雷雨", "i-storm"];
}
function tickNum(el, to, fmt = (v) => Math.round(v)) {   // 數字滾動
  const from = parseFloat(el.dataset.v ?? to), t0 = performance.now(), dur = 700;
  el.dataset.v = to;
  const step = (now) => { const f = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - f, 3); el.textContent = fmt(from + (to - from) * e); if (f < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
async function fetchWeather() {
  const card = $("weather"); card.classList.add("loading"); $("wBtn").querySelector("span").textContent = "更新中";
  try {
    const { v, lat, lon, place } = await getPlace();
    const url = `https://api.open-meteo.com/v1/forecast?latitude=${lat.toFixed(2)}&longitude=${lon.toFixed(2)}`
      + `&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code`
      + `&hourly=precipitation_probability,temperature_2m,apparent_temperature,weather_code`
      + `&daily=temperature_2m_max,temperature_2m_min,uv_index_max&timezone=auto&forecast_days=2`;
    const d = await (await fetch(url)).json(), c = d.current, h = d.hourly;
    if (!c) throw new Error("沒有取得資料");
    try { localStorage.setItem("pmPlace", v); } catch {}
    const i0 = Math.max(0, h.time.findIndex((t) => t.slice(0, 13) === c.time.slice(0, 13)));
    const next = (n) => h.time.slice(i0, i0 + n).map((t, j) => ({ t, p: h.precipitation_probability[i0 + j] ?? 0, temp: h.temperature_2m[i0 + j], app: h.apparent_temperature[i0 + j], code: h.weather_code[i0 + j] }));
    const n12 = next(12), [cond, icon] = wmo(c.weather_code);
    $("wPlace").textContent = `${place}　${c.time.slice(11, 16)}`;
    tickNum($("wTemp"), c.temperature_2m);
    $("wFeel").textContent = `體感 ${Math.round(c.apparent_temperature)}°`;
    $("wCond").textContent = cond; $("wIcon").querySelector("use").setAttribute("href", "#" + icon);
    tickNum($("wMax"), d.daily.temperature_2m_max[0], (x) => Math.round(x) + "°");
    tickNum($("wMin"), d.daily.temperature_2m_min[0], (x) => Math.round(x) + "°");
    tickNum($("wUv"), d.daily.uv_index_max[0], (x) => x.toFixed(0));
    tickNum($("wHum"), c.relative_humidity_2m, (x) => Math.round(x) + "%");
    const maxP = Math.max(...n12.map((x) => x.p)), apps = n12.map((x) => x.app), aLo = Math.round(Math.min(...apps)), aHi = Math.round(Math.max(...apps));
    const wear = aHi >= 27 ? "短袖" : aHi >= 21 ? "薄長袖" : aHi >= 15 ? "外套" : "保暖外套";
    const range = d.daily.temperature_2m_max[0] - d.daily.temperature_2m_min[0];
    const asthma = range >= 8 ? ["溫差大", `日夜溫差 ${Math.round(range)}°，冷熱交替可能誘發症狀`]
      : d.daily.temperature_2m_min[0] < 15 ? ["注意保暖", "冷空氣可能誘發症狀，外出可戴口罩"]
      : c.relative_humidity_2m >= 85 ? ["濕度偏高", "留意塵蟎與黴菌等過敏原"] : ["天氣穩定", "維持日常保養與用藥"];
    const tips = [[maxP >= 50 ? "帶傘" : "不用帶傘", `未來 12 小時降雨機率最高 ${maxP}%`], [wear, aLo === aHi ? `體感約 ${aHi}°` : `體感 ${aLo}° 到 ${aHi}°`], asthma];
    setCtx("weather", { title: "今日天氣提醒：" + asthma[0], text: `${place}今天 ${Math.round(d.daily.temperature_2m_min[0])}–${Math.round(d.daily.temperature_2m_max[0])}°。${asthma[1]}。`, mood: asthma[0] === "天氣穩定" ? "happy" : "normal" });
    $("wTips").querySelectorAll(".tip").forEach((el, k) => { el.querySelector("b").textContent = tips[k][0]; el.querySelector("small").textContent = tips[k][1]; });
    $("wHours").innerHTML = next(8).map((x, j) => `<div class="hr"><span>${j ? +x.t.slice(11, 13) + " 時" : "現在"}</span><svg class="ic"><use href="#${wmo(x.code)[1]}"/></svg><b class="num">${x.p}<small>%</small></b><span class="num">${Math.round(x.temp)}°</span></div>`).join("");
    card.classList.toggle("raining", [51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99].includes(c.weather_code) || (n12[0] && n12[0].p >= 60));
    card.classList.remove("loading"); card.classList.remove("sweep"); void card.offsetWidth; card.classList.add("sweep");
    $("wBtn").querySelector("span").textContent = "更新";
  } catch (e) {
    card.classList.remove("loading"); $("wPlace").textContent = `無法取得天氣（${e.message || "定位被拒絕或網路未連線"}），可在上方改選縣市`;
    $("wBtn").querySelector("span").textContent = "重試";
  }
}
$("wBtn").addEventListener("click", refreshEnv);
// 游標光暈與手機捲動反光
$("weather").addEventListener("pointermove", (e) => { const r = e.currentTarget.getBoundingClientRect(); e.currentTarget.style.setProperty("--mx", `${e.clientX - r.left}px`); e.currentTarget.style.setProperty("--my", `${e.clientY - r.top}px`); });
let sheenRaf = 0;
window.addEventListener("scroll", () => { if (sheenRaf || matchMedia("(hover:hover)").matches) return; sheenRaf = requestAnimationFrame(() => { sheenRaf = 0; const w = $("weather"); w.style.setProperty("--mx", `${30 + (scrollY % 500) / 5}%`); w.style.setProperty("--my", "0%"); }); }, { passive: true });

// ---------- 首頁：漂亮Amber氣喘助理的衛教輪播 ----------
let EDU = [], EDU_SRC = "", eduIdx = 0, eduTick = 0, eduPaused = false;
const eduCtx = {};                        // 依今日天氣與空氣品質產生的提醒，排在最前面
function eduList() { return [...["air", "weather"].filter((k) => eduCtx[k]).map((k) => ({ ...eduCtx[k], ctx: true })), ...EDU]; }
function setCtx(key, item) { const first = !eduCtx[key]; eduCtx[key] = item; if (first) eduIdx = 0; renderEdu(eduIdx); }
function renderEdu(i) {
  const list = eduList(); if (!list.length) return;
  eduIdx = (i + list.length) % list.length; const it = list[eduIdx];
  $("eduTitle").textContent = it.title; $("eduText").textContent = it.text;
  $("eduTag").textContent = it.ctx ? "今日提醒" : `衛教小知識 ${eduIdx - (list.length - EDU.length) + 1} / ${EDU.length}`;
  $("eduSrc").textContent = it.ctx ? "依目前地點之天氣與空氣品質產生，屬一般生活提醒" : `${EDU_SRC}；一般衛教，請以醫師指示為準`;
  const b = $("eduSay"); b.classList.toggle("ctx", !!it.ctx); b.classList.remove("pop"); void b.offsetWidth; b.classList.add("pop");
  if ($("homeMascot").firstChild) moodOn($("homeMascot"), it.mood || "normal");
  $("eduDots").innerHTML = list.map((x, k) => `<button role="tab" aria-label="第 ${k + 1} 則" aria-selected="${k === eduIdx}" class="${k === eduIdx ? "on" : ""}${x.ctx ? " ctx" : ""}" data-k="${k}"></button>`).join("");
}
function eduTimer(on) {
  clearInterval(eduTick); eduTick = 0;
  if (on && !matchMedia("(prefers-reduced-motion: reduce)").matches) eduTick = setInterval(() => { if (!eduPaused && !document.hidden) renderEdu(eduIdx + 1); }, 9000);
}
$("eduPrev").addEventListener("click", () => { renderEdu(eduIdx - 1); eduTimer(true); });
$("eduNext").addEventListener("click", () => { renderEdu(eduIdx + 1); eduTimer(true); });
$("eduDots").addEventListener("click", (e) => { const k = e.target.dataset && e.target.dataset.k; if (k != null) { renderEdu(+k); eduTimer(true); } });
["pointerenter", "focusin"].forEach((t) => $("eduCard").addEventListener(t, () => { eduPaused = true; }));
["pointerleave", "focusout"].forEach((t) => $("eduCard").addEventListener(t, () => { eduPaused = false; }));
fetch("/static/edu.json").then((r) => r.json()).then((d) => { EDU = d.items || []; EDU_SRC = d.source || ""; renderEdu(0); }).catch(() => {});
if (savedPmPlace()) refreshEnv();         // 選過地點就自動更新

// ---------- 說明頁：吹氣示範（示意） ----------
const DEMO_SAY = [
  "嗨！按下「看吹氣示範」，我帶你走一次。",
  "深吸一口氣，嘴巴對準吹嘴，用力吹到底！",
  "手機先檢查這次錄音：有沒有吹氣、夠不夠長、夠不夠清楚。",
  "錄音可以用，才會顯示結果；把握不夠時，我會請你再吹一次。",
];
const DEMO_MOOD = ["normal", "happy", "normal", "happy"];
let demoTimers = [];
function demoStep(n) {
  $("demo").dataset.step = n;
  document.querySelectorAll("#steps3 li").forEach((li) => { const k = +li.dataset.k; li.classList.toggle("on", k === n); li.classList.toggle("done", k < n); });
  const b = $("demoSay"); b.textContent = DEMO_SAY[n]; b.classList.remove("pop"); void b.offsetWidth; b.classList.add("pop");
  if ($("demoMascot").firstChild) moodOn($("demoMascot"), DEMO_MOOD[n]);
}
function playDemo() {
  demoTimers.forEach(clearTimeout); demoStep(1);
  demoTimers = [setTimeout(() => demoStep(2), 3400), setTimeout(() => { demoStep(3); $("demoPlay").querySelector("span").textContent = "重新播放"; }, 6800)];
}
$("demoPlay").addEventListener("click", playDemo);
document.querySelectorAll("#steps3 .s3-head").forEach((b) => b.addEventListener("click", () => { demoTimers.forEach(clearTimeout); demoStep(+b.closest("li").dataset.k); }));
$("learnResult").addEventListener("click", () => {
  const p = $("parentGuide"); p.scrollIntoView({ behavior: "smooth", block: "start" });
  p.classList.remove("flash"); void p.offsetWidth; p.classList.add("flash");
});
$("techDetails").addEventListener("toggle", () => { if ($("techDetails").open) requestAnimationFrame(runCountUp); });

// ---------- 說明頁：架構流程與成果數字 ----------
const NODES = [
  ["手機吹氣音訊", "以手機搭配輔助吹嘴，於門診錄製兒童之吹氣聲。", [["取樣", "16 kHz 單聲道"], ["標籤", "實測 PEF ÷ 預估 PEF 之控制區間"], ["分析單位", "每段錄音"]]],
  ["第一層　吹氣事件偵測", "依聲音質地找出吹氣，排除旁人的語音提示。", [["音框", "25 毫秒，每 10 毫秒移動"], ["吹氣分數", "頻譜平坦度 × 無音高"], ["音量", "只排除靜音，不參與選段"], ["無吹氣", "人聲音框比例 > 60%"]]],
  ["第二層　錄音品質篩選", "判斷錄音是否足以判讀：夠長、夠清楚、夠完整。", [["門檻線", "背景能量 + 12 dB"], ["主要聲響時長", "≥ 0.7 秒"], ["訊噪比", "≥ 28 dB"], ["補零比例", "≤ 0.4"]]],
  ["多模態深度學習", "時頻圖與聲學特徵兩路輸入，輸出三個 PEF 控制區間之分數。", [["時頻圖", "64 頻帶對數梅爾，128 框，逐錄音標準化"], ["卷積模型", "DenseNet201／EfficientNet-B0（ImageNet 預訓練）"], ["聲學特徵", "1 kHz 以上高頻能量占比"], ["融合", "1920 + 64 維串接後分類"]]],
  ["第三層　信心門檻把關", "模型信心不足時不輸出判定，建議重新量測。", [["信心分數", "三類分數之最大值"], ["門檻", "低於 τ 不輸出"], ["設定 B", "控制不佳分數 × 3 後重新正規化"]]],
];
function selectNode(n) {
  document.querySelectorAll("#pipe .node").forEach((b) => b.classList.toggle("on", +b.dataset.n === n));
  const [t, d, kv] = NODES[n];
  $("nodeDetail").innerHTML = `<div class="nd-h"><b>${t}</b><span>${d}</span></div><dl class="nd-kv">${kv.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>`;
}
document.querySelectorAll("#pipe .node").forEach((b) => {
  b.addEventListener("click", () => selectNode(+b.dataset.n));
  b.addEventListener("mouseenter", () => { if (matchMedia("(hover:hover)").matches) selectNode(+b.dataset.n); });
});
selectNode(3);
function runCountUp() {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  document.querySelectorAll("#v-about [data-count]").forEach((el) => {
    const end = +el.dataset.count, dec = +(el.dataset.dec || 0), t0 = performance.now(), dur = 900;
    const tick = (now) => { const f = reduce ? 1 : Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - f, 3); el.textContent = (end * e).toFixed(dec); if (f < 1) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
  });
  const v = $("v-about"); v.classList.remove("animate"); void v.offsetWidth; v.classList.add("animate");
}

// ---------- PWA ----------
let installEvt;
window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installEvt = e; $("installBtn").classList.remove("hidden"); });
$("installBtn").addEventListener("click", async () => { if (!installEvt) return; installEvt.prompt(); await installEvt.userChoice; installEvt = null; $("installBtn").classList.add("hidden"); });
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

let resizeTimer;
window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { moveGlow(); if (state.result) renderAll(); }, 150); });
updateProfile(); loadStatus(); showView(location.hash.slice(1) || "home");
// 例：/?demo=/samples/xxx.wav 直接分析一段範例音檔（不需麥克風）
const demo = new URLSearchParams(location.search).get("demo");
if (demo && demo.startsWith("/samples/")) fetch(demo).then((r) => r.blob()).then((b) => analyse(b, "範例音檔"));
