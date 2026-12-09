// 線上試用版（GitHub Pages）用：在瀏覽器裡跑第一層、第二層與模型輸入圖。
// 參數與步驟逐一對照論文程式 backend/vendor/resegment_blow_aware.py、step0_audio_preprocess.py
// 與 backend/pipeline.py；不含模型（權重不公開），回傳格式與 /api/analyze 相同、models 為空。
(function (root) {
  "use strict";
  const SR = 16000;

  // ---------- 共用 ----------
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const r = (v, d) => { const p = 10 ** d; return Math.round(v * p) / p; };
  function cumsum(arr) { const c = new Float64Array(arr.length + 1); for (let i = 0; i < arr.length; i++) c[i + 1] = c[i] + arr[i]; return c; }
  function rollingSum(arr, width) {
    if (arr.length < width) return new Float64Array(0);
    const c = cumsum(arr), out = new Float64Array(arr.length - width + 1);
    for (let i = 0; i < out.length; i++) out[i] = c[i + width] - c[i];
    return out;
  }
  function argmax(arr) { let k = -1, m = -Infinity; for (let i = 0; i < arr.length; i++) if (arr[i] > m) { m = arr[i]; k = i; } return k; }
  function mean(arr, a = 0, b = arr.length) { let s = 0; for (let i = a; i < b; i++) s += arr[i]; return s / (b - a); }

  // ---------- 第一層：吹氣偵測（resegment_blow_aware._detect_blow） ----------
  const FRAME = 400, HOP = 160, HOP_SEC = 0.010, EPS = 1e-12;
  const MIN_LAG = Math.floor(SR / 400), MAX_LAG = Math.ceil(SR / 75), VOICED_TH = 0.45;
  const L1 = { gate: 0.05, core: 0.6, max: 1.5, minGate: 0.35, extend: 0.5 };
  const SEL = { maxVoiced: 0.25, minFlat: 0.002, minSupport: 0.20, minContig: 0.05, minWin: 0.25, maxWin: 2.0,
    durCap: 1.25, minVoicedImp: 0.0, minDurGain: 0.50 };
  const REVIEW_VOICED = 0.35, NO_BLOW_VOICED = 0.60, REVIEW_MIN_SEC = 0.50;
  const NB = FRAME / 2 + 1;
  const HANN_SYM = Float64Array.from({ length: FRAME }, (_, n) => 0.5 - 0.5 * Math.cos((2 * Math.PI * n) / (FRAME - 1)));
  const COS = Float64Array.from({ length: FRAME }, (_, m) => Math.cos((2 * Math.PI * m) / FRAME));
  const SIN = Float64Array.from({ length: FRAME }, (_, m) => Math.sin((2 * Math.PI * m) / FRAME));

  function frameFeatures(audio) {
    let a = audio;
    if (a.length < FRAME) { const b = new Float64Array(FRAME); b.set(a); a = b; }
    const F = Math.floor((a.length - FRAME) / HOP) + 1;
    const rms = new Float64Array(F), flat = new Float64Array(F), voiced = new Uint8Array(F), pitch = new Float64Array(F);
    const w = new Float64Array(FRAME), d = new Float64Array(FRAME);
    for (let f = 0; f < F; f++) {
      const off = f * HOP; let sq = 0, sm = 0;
      for (let n = 0; n < FRAME; n++) { const x = a[off + n]; sq += x * x; sm += x; w[n] = x * HANN_SYM[n]; }
      rms[f] = Math.sqrt(sq / FRAME);
      let logSum = 0, pSum = 0;                                  // 頻譜平坦度（400 點實數 DFT）
      for (let k = 0; k < NB; k++) {
        let re = 0, im = 0, idx = 0;
        for (let n = 0; n < FRAME; n++) { re += w[n] * COS[idx]; im -= w[n] * SIN[idx]; idx += k; if (idx >= FRAME) idx -= FRAME; }
        const p = re * re + im * im; logSum += Math.log(p + EPS); pSum += p;
      }
      flat[f] = clamp(Math.exp(logSum / NB) / (pSum / NB + EPS), 0, 1);
      const mu = sm / FRAME; let r0 = 0;                         // 自相關找音高（人聲）
      for (let n = 0; n < FRAME; n++) { d[n] = a[off + n] - mu; r0 += d[n] * d[n]; }
      const den = Math.max(r0, EPS); let peak = -Infinity;
      for (let lag = MIN_LAG; lag <= MAX_LAG; lag++) {
        let s = 0; for (let n = 0; n + lag < FRAME; n++) s += d[n] * d[n + lag];
        if (s / den > peak) peak = s / den;
      }
      pitch[f] = peak; voiced[f] = peak > VOICED_TH ? 1 : 0;
    }
    let maxRms = 0; for (let i = 0; i < F; i++) if (rms[i] > maxRms) maxRms = rms[i];
    const gate = new Uint8Array(F), blow = new Float64Array(F);
    for (let i = 0; i < F; i++) {
      gate[i] = maxRms > EPS && rms[i] > L1.gate * maxRms ? 1 : 0;
      blow[i] = gate[i] ? flat[i] * (voiced[i] ? 0 : 1) : 0;    // 能量只當門檻，不乘進分數
    }
    return { rms, flat, voiced, pitch, gate, blow, F };
  }

  function makeCandidate(ft, left, right, len, maxWinSec) {
    const startSample = left * HOP;
    const endSample = Math.min(len, (right - 1) * HOP + FRAME, startSample + Math.round(maxWinSec * SR));
    if (endSample <= startSample) return null;
    let maxRms = 0; for (let i = 0; i < ft.F; i++) if (ft.rms[i] > maxRms) maxRms = ft.rms[i];
    let peak = -Infinity; for (let i = left; i < right; i++) if (ft.blow[i] > peak) peak = ft.blow[i];
    return { start_sample: startSample, end_sample: endSample, start_frame: left, end_frame: right,
      score_mean: mean(ft.blow, left, right), score_peak: peak,
      energy_ratio: mean(ft.rms, left, right) / Math.max(maxRms, 1e-12),
      voiced_frac: mean(ft.voiced, left, right), gate_frac: mean(ft.gate, left, right),
      duration_sec: (endSample - startSample) / SR };
  }

  function detectLegacy(ft, len) {
    let core = Math.max(1, Math.round(L1.core / HOP_SEC)); core = Math.min(core, ft.F);
    const scoreSum = rollingSum(ft.blow, core), gateCount = rollingSum(ft.gate, core);
    if (!scoreSum.length) return null;
    const need = Math.ceil(L1.minGate * core), means = new Float64Array(scoreSum.length);
    for (let i = 0; i < means.length; i++) means[i] = gateCount[i] >= need ? scoreSum[i] / core : -Infinity;
    const cs = argmax(means); if (cs < 0 || !(means[cs] > 0)) return null;
    const threshold = L1.extend * means[cs], maxFrames = Math.max(core, Math.round(L1.max / HOP_SEC));
    let left = cs, right = cs + core;
    while (left > 0 && right - left < maxFrames) { const e = left - 1; if (!ft.gate[e] || ft.blow[e] < threshold) break; left--; }
    while (right < ft.F && right - left < maxFrames) { const e = right; if (!ft.gate[e] || ft.blow[e] < threshold) break; right++; }
    return makeCandidate(ft, left, right, len, L1.max);
  }

  function detectBlow(audio) {
    const ft = frameFeatures(audio), legacy = detectLegacy(ft, audio.length), F = ft.F;
    const keep = (why) => [legacy, ft, legacy ? "legacy_retained" : "no_candidate", why];
    const minF = Math.max(1, Math.round(SEL.minWin / HOP_SEC)), maxF = Math.min(F, Math.max(minF, Math.round(SEL.maxWin / HOP_SEC)));
    if (F < minF) return keep("recording_shorter_than_selection_min_window");
    const support = new Uint8Array(F);
    for (let i = 0; i < F; i++) support[i] = ft.gate[i] && !ft.voiced[i] && ft.flat[i] >= SEL.minFlat ? 1 : 0;
    const cS = cumsum(ft.blow), cV = cumsum(ft.voiced), cG = cumsum(ft.gate), cP = cumsum(support);
    const cf = Math.max(1, Math.round(SEL.minContig / HOP_SEC));
    const hitsRaw = rollingSum(support, cf), hits = new Float64Array(hitsRaw.length);
    for (let i = 0; i < hits.length; i++) hits[i] = hitsRaw[i] >= cf ? 1 : 0;
    let bestRank = -Infinity, bestStart = -1, bestEnd = -1;
    const widths = []; for (let wd = minF; wd <= maxF; wd += 5) widths.push(wd);
    if (widths[widths.length - 1] !== maxF) widths.push(maxF);
    for (const wd of widths) {
      const n = F - wd + 1, contained = rollingSum(hits, wd - cf + 1), dur = Math.min(wd * HOP_SEC, SEL.durCap);
      let k = -1, m = -Infinity;
      for (let i = 0; i < n; i++) {
        const sm = (cS[i + wd] - cS[i]) / wd, vf = (cV[i + wd] - cV[i]) / wd, gf = (cG[i + wd] - cG[i]) / wd, pf = (cP[i + wd] - cP[i]) / wd;
        const valid = vf <= SEL.maxVoiced && gf >= L1.minGate && pf >= SEL.minSupport && contained[i] > 0;
        if (!valid) continue;
        const rank = sm * dur * (1 - vf);
        if (rank > m) { m = rank; k = i; }
      }
      if (k >= 0 && m > bestRank) { bestRank = m; bestStart = k; bestEnd = k + wd; }
    }
    if (bestStart < 0) return keep("no_sustained_window");
    const sustained = makeCandidate(ft, bestStart, bestEnd, audio.length, SEL.maxWin);
    if (!sustained) return keep("invalid_sustained_bounds");
    if (!legacy) return [sustained, ft, "sustained_selected", "legacy_no_candidate"];
    const vImp = legacy.voiced_frac - sustained.voiced_frac, dGain = sustained.duration_sec - legacy.duration_sec;
    if (vImp >= SEL.minVoicedImp && dGain >= SEL.minDurGain) return [sustained, ft, "sustained_selected", "replacement_thresholds_met"];
    const failed = [];
    if (vImp < SEL.minVoicedImp) failed.push("insufficient_voiced_improvement");
    if (dGain < SEL.minDurGain) failed.push("insufficient_duration_gain");
    return [legacy, ft, "legacy_retained", failed.join("+")];
  }

  function classify(c) {
    if (!c || c.voiced_frac > NO_BLOW_VOICED) return "no_blow";
    if (c.voiced_frac >= REVIEW_VOICED || c.duration_sec < REVIEW_MIN_SEC) return "review";
    return "ok";
  }

  function runLayer1(audio) {
    const [c, ft, source, fallback] = detectBlow(audio);
    const out = {
      flag: classify(c), selection: source, fallback,
      frame_time: Array.from({ length: ft.F }, (_, i) => r((i * HOP) / SR, 3)),
      blow_score: Array.from(ft.blow, (v) => r(v, 4)), voiced: Array.from(ft.voiced), gate: Array.from(ft.gate), segment: null,
    };
    if (c) out.segment = { start: r(c.start_sample / SR, 3), end: r(c.end_sample / SR, 3), duration: r(c.duration_sec, 3),
      voiced_frac: r(c.voiced_frac, 3), score_mean: r(c.score_mean, 4), start_sample: c.start_sample, end_sample: c.end_sample };
    return out;
  }

  // ---------- 第二層：錄音品質篩選（step0_audio_preprocess） ----------
  const RMS_FRAME = 1024, RMS_HOP = 512, MIN_EVENT_SEC = 0.20, MERGE_GAP_SEC = 0.10;
  const L2_MIN_DURATION = 0.7, L2_MIN_SNR = 28.0, L2_MAX_ZERO_PAD = 0.4;

  function rmsEnvelope(y) {                                      // librosa.feature.rms(center=True, pad_mode="constant")
    const n = 1 + Math.floor(y.length / RMS_HOP), half = RMS_FRAME / 2, rms = new Float64Array(n), times = new Float64Array(n);
    for (let t = 0; t < n; t++) {
      let s = 0; const st = t * RMS_HOP - half;
      for (let i = st; i < st + RMS_FRAME; i++) if (i >= 0 && i < y.length) s += y[i] * y[i];
      rms[t] = Math.sqrt(s / RMS_FRAME); times[t] = (t * RMS_HOP) / SR;
    }
    let ref = 0; for (const v of rms) if (v > ref) ref = v;      // amplitude_to_db(ref=max, amin=1e-10, top_db=80)
    const refDb = 10 * Math.log10(Math.max(1e-20, ref * ref)), db = new Float64Array(n); let top = -Infinity;
    for (let t = 0; t < n; t++) { db[t] = 10 * Math.log10(Math.max(1e-20, rms[t] * rms[t])) - refDb; if (db[t] > top) top = db[t]; }
    for (let t = 0; t < n; t++) db[t] = Math.max(db[t], top - 80);
    return { rms, db, times };
  }
  function percentile(arr, p) {
    const s = Float64Array.from(arr).sort(), x = (p / 100) * (s.length - 1), lo = Math.floor(x), hi = Math.ceil(x);
    return s[lo] + (s[hi] - s[lo]) * (x - lo);
  }
  function detectEvents(db, times, thr) {
    const ev = []; let inEv = false, sf = 0;
    const push = (st, en, ef) => { const dur = en - st; if (dur >= MIN_EVENT_SEC) ev.push({ start_sec: st, end_sec: en, duration_sec: dur, start_frame: sf, end_frame: ef }); };
    for (let i = 0; i < db.length; i++) {
      const act = db[i] > thr;
      if (act && !inEv) { inEv = true; sf = i; } else if (!act && inEv) { inEv = false; push(times[sf], times[i], i); }
    }
    if (inEv) push(times[sf], times.length > 1 ? times[times.length - 1] + (times[1] - times[0]) : times[times.length - 1], db.length);
    return ev;
  }
  function mergeEvents(ev) {
    if (ev.length <= 1) return ev;
    const m = [{ ...ev[0] }];
    for (const e of ev.slice(1)) {
      const p = m[m.length - 1];
      if (e.start_sec - p.end_sec <= MERGE_GAP_SEC) { p.end_sec = e.end_sec; p.end_frame = e.end_frame; p.duration_sec = p.end_sec - p.start_sec; }
      else m.push({ ...e });
    }
    return m;
  }
  function selectBest(ev, rms) {
    let best = null, bp = -1;
    for (const e of ev) {
      const a = clamp(e.start_frame, 0, rms.length), b = clamp(e.end_frame, 0, rms.length); if (a >= b) continue;
      let s = 0; for (let i = a; i < b; i++) s += rms[i] * rms[i]; const p = s / (b - a);
      if (p > bp) { bp = p; best = e; }
    }
    return best;
  }
  function zeroPadRatio(len, e) {                                 // extract_event_audio(center, 1.5 s) 的補零比例
    const outN = Math.trunc(1.5 * SR);
    const a = clamp(Math.trunc((e.start_sec - 0.10) * SR), 0, len), b = clamp(Math.trunc((e.end_sec + 0.20) * SR), 0, len);
    const copied = b > a ? Math.min(b - a, outN) : 0;
    return Math.max(0, 1 - copied / outN);
  }
  function l2Checks(duration, snr, pad) {
    const c = {
      long: { label: "夠長", metric: "主要聲響時長", value: duration, rule: "≥ 0.7 秒", pass: duration >= L2_MIN_DURATION },
      clear: { label: "夠清楚", metric: "訊噪比", value: snr, rule: "≥ 28 dB", pass: snr >= L2_MIN_SNR },
      full: { label: "夠完整", metric: "補零比例", value: pad, rule: "≤ 0.4", pass: pad <= L2_MAX_ZERO_PAD },
    };
    c.all_pass = c.long.pass && c.clear.pass && c.full.pass;
    return c;
  }
  function runLayer2(audio) {
    const { rms, db, times } = rmsEnvelope(audio);
    const thr = percentile(db, 25) + 12.0;
    const best = selectBest(mergeEvents(detectEvents(db, times, thr)), rms);
    let sig = 0, ns = 0, noi = 0, nn = 0;
    for (const v of db) { if (v > thr) { sig += v; ns++; } else { noi += v; nn++; } }
    const snr = ns && nn ? sig / ns - noi / nn : 0;
    let duration = 0, pad = 1, event = null;
    if (best) { duration = best.duration_sec; pad = zeroPadRatio(audio.length, best); event = { start: r(best.start_sec, 3), end: r(best.end_sec, 3) }; }
    return { times: Array.from(times, (v) => r(v, 3)), rms_db: Array.from(db, (v) => r(v, 2)), threshold_db: r(thr, 2), event,
      duration: r(duration, 3), snr: r(snr, 2), zero_padding_ratio: r(pad, 3), checks: l2Checks(duration, snr, pad) };
  }

  // ---------- 模型輸入圖（pipeline.model_input_from_wav；只畫圖，不跑模型） ----------
  const N_FFT = 512, WIN = 400, STFT_HOP = 160, N_MELS = 64, TARGET = 128;
  const HF = { mean: 0.5514621080162766, std: 0.3179064464372381 };   // models/hf_ratio_stats.json（518 段）
  const WIN_PAD = (() => { const w = new Float64Array(N_FFT), o = (N_FFT - WIN) / 2;     // torch.hann_window(400) 置中補到 512
    for (let n = 0; n < WIN; n++) w[o + n] = 0.5 - 0.5 * Math.cos((2 * Math.PI * n) / WIN); return w; })();
  const MEL_FB = (() => {                                          // torchaudio.functional.melscale_fbanks(htk, norm=None)
    const nF = N_FFT / 2 + 1, hz2mel = (f) => 2595 * Math.log10(1 + f / 700), mel2hz = (m) => 700 * (10 ** (m / 2595) - 1);
    const mMin = hz2mel(50), mMax = hz2mel(SR / 2), fPts = [];
    for (let i = 0; i < N_MELS + 2; i++) fPts.push(mel2hz(mMin + ((mMax - mMin) * i) / (N_MELS + 1)));
    const fb = Array.from({ length: N_MELS }, () => new Float64Array(nF));
    for (let k = 0; k < nF; k++) {
      const f = ((SR / 2) * k) / (nF - 1);
      for (let m = 0; m < N_MELS; m++) {
        const down = -(fPts[m] - f) / (fPts[m + 1] - fPts[m]), up = (fPts[m + 2] - f) / (fPts[m + 2] - fPts[m + 1]);
        fb[m][k] = Math.max(0, Math.min(down, up));
      }
    }
    return fb;
  })();
  function fft(re, im) {                                           // 原地 radix-2 FFT
    const n = re.length;
    for (let i = 1, j = 0; i < n; i++) {
      let bit = n >> 1; for (; j & bit; bit >>= 1) j ^= bit; j ^= bit;
      if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; }
    }
    for (let len = 2; len <= n; len <<= 1) {
      const ang = (-2 * Math.PI) / len, wr = Math.cos(ang), wi = Math.sin(ang);
      for (let i = 0; i < n; i += len) {
        let cr = 1, ci = 0;
        for (let j = 0; j < len / 2; j++) {
          const a = i + j, b = a + len / 2, tr = re[b] * cr - im[b] * ci, ti = re[b] * ci + im[b] * cr;
          re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
          const nr = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = nr;
        }
      }
    }
  }
  function trimToEvent(y) {                                        // train_b9_stft._trim_to_event
    const fl = 400, hl = 160, L = y.length; if (L < fl * 2) return y;
    const n = Math.floor((L - fl) / hl) + 1, e = new Float64Array(n);
    for (let i = 0; i < n; i++) { let s = 0; for (let j = i * hl; j < i * hl + fl; j++) s += y[j] * y[j]; e[i] = s / fl; }
    const pk = argmax(e), pe = e[pk]; if (10 * Math.log10(pe + 1e-10) < -40) return y;
    const absThr = 10 ** (-40 / 10), onThr = Math.max(absThr, pe * 10 ** (-10 / 10));
    let on = 0; for (let i = pk; i >= 0; i--) if (e[i] < onThr) { on = i + 1; break; }
    let offF = n - 1; for (let i = pk; i < n; i++) if (e[i] < absThr) { offF = i - 1; break; }
    on = Math.max(0, on); offF = Math.min(n - 1, offF);
    const st = Math.max(0, on * hl - 800), en = Math.min(L, offF * hl + fl + 800), t = y.subarray(st, en);
    return t.length < 0.1 * SR ? y : t;
  }
  function modelInput(audio, l1) {
    const seg = l1.segment, clip = seg ? audio.subarray(seg.start_sample, seg.end_sample) : audio;
    const q = Float64Array.from(clip, (v) => Math.round(clamp(v, -1, 1) * 32767) / 32768);   // 事件檔是 16-bit WAV
    const y = trimToEvent(q), L = y.length, pad = N_FFT / 2, T = 1 + Math.floor(L / STFT_HOP), nF = N_FFT / 2 + 1;
    const at = (i) => { while (i < 0 || i >= L) i = i < 0 ? -i : 2 * (L - 1) - i; return y[i]; };   // reflect 補邊
    const power = Array.from({ length: T }, () => new Float64Array(nF)), re = new Float64Array(N_FFT), im = new Float64Array(N_FFT);
    for (let t = 0; t < T; t++) {
      for (let n = 0; n < N_FFT; n++) { re[n] = at(t * STFT_HOP + n - pad) * WIN_PAD[n]; im[n] = 0; }
      fft(re, im); for (let k = 0; k < nF; k++) power[t][k] = re[k] * re[k] + im[k] * im[k];
    }
    let hfS = 0, allS = 0;
    for (let k = 0; k < nF; k++) { let s = 0; for (let t = 0; t < T; t++) s += power[t][k]; const p = s / T + 1e-10; allS += p; if ((8000 * k) / (nF - 1) >= 1000) hfS += p; }
    const hf = hfS / allS, logm = new Float64Array(N_MELS * T); let sm = 0;
    for (let m = 0; m < N_MELS; m++) for (let t = 0; t < T; t++) {
      let s = 0; const fb = MEL_FB[m], pw = power[t]; for (let k = 0; k < nF; k++) s += fb[k] * pw[k];
      const v = Math.log(s + 1e-6); logm[m * T + t] = v; sm += v;
    }
    const mu = sm / logm.length; let vs = 0; for (const v of logm) vs += (v - mu) ** 2;
    const sd = Math.sqrt(vs / (logm.length - 1)) + 1e-8;            // torch.std 為不偏估計
    const mel = Array.from({ length: N_MELS }, (_, m) => Array.from({ length: TARGET }, (_, t) => (t < T ? r((logm[m * T + t] - mu) / sd, 3) : 0)));
    return { mel, frames: T, effective_sec: r(L / SR, 3), hf_ratio: r(hf, 4), hf_z: r((hf - HF.mean) / HF.std, 3) };
  }

  function envelope(a, points = 1200) {                            // np.array_split 的最小／最大值
    const n = Math.min(points, a.length), base = Math.floor(a.length / n), extra = a.length % n, mn = [], mx = [];
    let o = 0;
    for (let i = 0; i < n; i++) {
      const sz = base + (i < extra ? 1 : 0); let lo = Infinity, hi = -Infinity;
      for (let j = o; j < o + sz; j++) { if (a[j] < lo) lo = a[j]; if (a[j] > hi) hi = a[j]; }
      mn.push(r(lo, 4)); mx.push(r(hi, 4)); o += sz;
    }
    return { min: mn, max: mx, duration: a.length / SR };
  }

  function analyseSamples(audio) {
    if (audio.length < SR * 0.3) throw new Error("錄音太短，請至少錄 1 秒以上");
    const l1 = runLayer1(audio), l2 = runLayer2(audio);
    return { waveform: envelope(audio), layer1: l1, layer2: l2, model_input: modelInput(audio, l1), models: {} };
  }

  async function decode(blob) {                                    // 任意格式 → 16 kHz 單聲道
    const AC = root.AudioContext || root.webkitAudioContext, ctx = new AC();
    let buf;
    try { buf = await ctx.decodeAudioData(await blob.arrayBuffer()); } finally { if (ctx.close) ctx.close(); }
    const off = new OfflineAudioContext(1, Math.max(1, Math.ceil(buf.duration * SR)), SR);
    const src = off.createBufferSource(); src.buffer = buf; src.connect(off.destination); src.start();
    const out = (await off.startRendering()).getChannelData(0), a = new Float64Array(out.length);
    for (let i = 0; i < out.length; i++) a[i] = Number.isFinite(out[i]) ? clamp(out[i], -1, 1) : 0;
    return a;
  }

  async function analyse(blob) {
    const audio = await decode(blob);
    await new Promise((res) => setTimeout(res, 20));               // 讓「分析中…」先畫出來
    return analyseSamples(audio);
  }

  const api = { analyse, analyseSamples, runLayer1, runLayer2, modelInput };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.PEFLocal = api;
})(typeof window !== "undefined" ? window : globalThis);
