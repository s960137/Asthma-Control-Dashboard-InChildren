# -*- coding: utf-8 -*-
"""Three-layer pipeline used by the dashboard.

Layer 1 and Layer 2 call the thesis scripts (copied unchanged into ``vendor/``);
the model-input steps reproduce ``train_b9_stft.py`` (mel, instance norm, 128 frames,
1 kHz energy ratio) and are checked against the trainer in ``test_pipeline.py``.
"""
from __future__ import annotations

import glob
import io
import shutil
import subprocess
import tempfile
import json
import sys
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf
import torch
import torchaudio
import torchaudio.transforms as T

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "vendor"))
import resegment_blow_aware as layer1  # noqa: E402
import step0_audio_preprocess as layer2  # noqa: E402

SR = 16000
N_FFT, WIN_LEN, HOP_LEN = 512, 400, 160
N_MELS, TARGET_FRAMES = 64, 128

# Layer 1 settings = resegment_blow_aware.py defaults used for the 944 events
L1_ARGS = dict(energy_gate_ratio=0.05, core_window_sec=0.6, max_window_sec=1.5,
               min_gate_frac=0.35, extend_score_frac=0.5)
L1_REVIEW_VOICED, L1_NO_BLOW_VOICED, L1_REVIEW_MIN_SEC = 0.35, 0.60, 0.50

# Layer 2 thresholds (tier 3)
L2_MIN_DURATION, L2_MIN_SNR, L2_MAX_ZERO_PAD = 0.7, 28.0, 0.4

_SPEC = T.Spectrogram(n_fft=N_FFT, hop_length=HOP_LEN, win_length=WIN_LEN,
                      window_fn=torch.hann_window, power=2.0, normalized=False, center=True)
_MEL_FB = torchaudio.functional.melscale_fbanks(
    n_freqs=N_FFT // 2 + 1, f_min=50.0, f_max=SR / 2.0, n_mels=N_MELS, sample_rate=SR
).transpose(0, 1).contiguous().float()
_FREQS = np.linspace(0, SR / 2, N_FFT // 2 + 1)
HF_STATS = json.loads((HERE.parent / "models" / "hf_ratio_stats.json").read_text(encoding="utf-8"))


def _find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for pattern in ("C:/ffmpeg*/bin/ffmpeg.exe", "C:/Program Files/ffmpeg*/bin/ffmpeg.exe"):
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]
    return None


def _decode_with_ffmpeg(data: bytes) -> tuple[np.ndarray, int]:
    """Phone recordings (.mp3 names, MP4/M4A inside) need ffmpeg, as in the thesis cache step."""
    ffmpeg = _find_ffmpeg()
    if ffmpeg is None:
        raise ValueError("此音檔格式需要 ffmpeg 才能讀取；請改用 WAV 或安裝 ffmpeg")
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in.bin", Path(tmp) / "out.wav"
        src.write_bytes(data)
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
                        "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(dst)], check=True)
        audio, sr = sf.read(dst, dtype="float32", always_2d=True)
    return audio, sr


def load_audio(data: bytes) -> np.ndarray:
    """Decode any supported file to 16 kHz mono float32."""
    try:
        with io.BytesIO(data) as buffer:
            audio, sr = sf.read(buffer, dtype="float32", always_2d=True)
    except sf.LibsndfileError:
        audio, sr = _decode_with_ffmpeg(data)
    audio = audio.mean(axis=1)
    if sr != SR:
        audio = librosa.resample(audio, orig_sr=sr, target_sr=SR)
    audio = np.nan_to_num(audio.astype(np.float32))
    return np.clip(audio, -1.0, 1.0)


def _envelope(audio: np.ndarray, points: int = 1200) -> dict:
    """Min/max envelope for drawing the waveform."""
    if len(audio) == 0:
        return {"min": [], "max": [], "duration": 0.0}
    chunks = np.array_split(audio, min(points, len(audio)))
    return {"min": [round(float(c.min()), 4) for c in chunks],
            "max": [round(float(c.max()), 4) for c in chunks],
            "duration": len(audio) / SR}


def run_layer1(audio: np.ndarray) -> dict:
    candidate, feats, source, fallback = layer1._detect_blow(audio, **L1_ARGS)
    flag = layer1._classify_candidate(candidate, L1_REVIEW_VOICED, L1_NO_BLOW_VOICED,
                                      minimum_ok_duration_sec=L1_REVIEW_MIN_SEC)
    frame_t = (np.arange(len(feats.blow_score)) * layer1.HOP_SAMPLES / SR).round(3)
    out = {
        "flag": flag, "selection": source, "fallback": fallback,
        "frame_time": frame_t.tolist(),
        "blow_score": np.round(feats.blow_score, 4).tolist(),
        "voiced": feats.voiced.astype(int).tolist(),
        "gate": feats.gate.astype(int).tolist(),
        "segment": None,
    }
    if candidate is not None:
        out["segment"] = {
            "start": round(candidate.start_sample / SR, 3),
            "end": round(candidate.end_sample / SR, 3),
            "duration": round(candidate.duration_sec, 3),
            "voiced_frac": round(candidate.voiced_frac, 3),
            "score_mean": round(candidate.score_mean, 4),
            "start_sample": candidate.start_sample, "end_sample": candidate.end_sample,
        }
    return out


def run_layer2(audio: np.ndarray) -> dict:
    rms_linear, rms_db, times = layer2.compute_rms_envelope(audio)
    out = {"times": [], "rms_db": [], "threshold_db": None, "event": None,
           "duration": 0.0, "snr": 0.0, "zero_padding_ratio": 1.0}
    if len(rms_db) == 0:
        out["checks"] = _l2_checks(0.0, 0.0, 1.0)
        return out
    threshold = layer2.compute_adaptive_threshold(rms_db)
    events = layer2.merge_close_events(layer2.detect_events(rms_db, times, threshold))
    best, power = layer2.select_best_event(events, rms_linear)
    snr = layer2.estimate_snr(rms_db, threshold)
    duration, zero_pad = 0.0, 1.0
    if best is not None:
        _, meta = layer2.extract_event_audio(audio, best, output_duration=1.5,
                                             alignment="center", return_metadata=True)
        duration, zero_pad = float(best["duration_sec"]), float(meta["zero_padding_ratio"])
        out["event"] = {"start": round(best["start_sec"], 3), "end": round(best["end_sec"], 3)}
    out.update(times=np.round(times, 3).tolist(), rms_db=np.round(rms_db, 2).tolist(),
               threshold_db=round(float(threshold), 2), duration=round(duration, 3),
               snr=round(float(snr), 2), zero_padding_ratio=round(zero_pad, 3))
    out["checks"] = _l2_checks(duration, snr, zero_pad)
    return out


def _l2_checks(duration: float, snr: float, zero_pad: float) -> dict:
    checks = {
        "long": {"label": "夠長", "metric": "主要聲響時長", "value": duration, "rule": "≥ 0.7 秒",
                 "pass": duration >= L2_MIN_DURATION},
        "clear": {"label": "夠清楚", "metric": "訊噪比", "value": snr, "rule": "≥ 28 dB",
                  "pass": snr >= L2_MIN_SNR},
        "full": {"label": "夠完整", "metric": "補零比例", "value": zero_pad, "rule": "≤ 0.4",
                 "pass": zero_pad <= L2_MAX_ZERO_PAD},
    }
    checks["all_pass"] = all(c["pass"] for c in checks.values())
    return checks


def _trim_to_event(waveform: torch.Tensor, sr: int, threshold_db: float = -40.0,
                   margin_sec: float = 0.05, rel_db: float = 10.0) -> torch.Tensor:
    """Peak-anchored event trimming, identical to train_b9_stft._trim_to_event."""
    signal = waveform.squeeze()
    frame_len = max(1, int(0.025 * sr))
    hop_len = max(1, int(0.010 * sr))
    orig_len = signal.shape[0]
    if orig_len < frame_len * 2:
        return waveform
    n_frames = (orig_len - frame_len) // hop_len + 1
    frame_energy = torch.stack([signal[i * hop_len: i * hop_len + frame_len].pow(2).mean()
                                for i in range(n_frames)])
    peak_frame = int(frame_energy.argmax())
    peak_energy = float(frame_energy[peak_frame])
    peak_db_val = 10.0 * float(torch.log10(frame_energy[peak_frame] + 1e-10))
    if peak_db_val < threshold_db:
        return waveform
    abs_thr = 10.0 ** (threshold_db / 10.0)
    onset_thr = max(abs_thr, peak_energy * (10.0 ** (-rel_db / 10.0)))
    onset_frame = 0
    for i in range(peak_frame, -1, -1):
        if float(frame_energy[i]) < onset_thr:
            onset_frame = i + 1
            break
    offset_frame = n_frames - 1
    for i in range(peak_frame, n_frames):
        if float(frame_energy[i]) < abs_thr:
            offset_frame = i - 1
            break
    onset_frame = max(0, onset_frame)
    offset_frame = min(n_frames - 1, offset_frame)
    margin = int(margin_sec * sr)
    start = max(0, onset_frame * hop_len - margin)
    end = min(orig_len, offset_frame * hop_len + frame_len + margin)
    trimmed = waveform[..., start:end]
    if trimmed.shape[-1] < int(0.1 * sr):
        return waveform
    return trimmed


def model_input_from_wav(waveform: torch.Tensor) -> dict:
    """waveform [1, N] at 16 kHz (the event WAV) -> mel input [128, 64] and hf ratio."""
    y = _trim_to_event(waveform, SR)
    power = _SPEC(y)                                       # [1, 257, T]
    psd = power.squeeze(0).numpy().mean(axis=1) + 1e-10
    hf_ratio = float(psd[_FREQS >= 1000].sum() / psd.sum())
    mel = torch.matmul(_MEL_FB, power.squeeze(0)).unsqueeze(0)
    log_spec = torch.log(mel + 1e-6)
    log_spec = (log_spec - log_spec.mean()) / (log_spec.std() + 1e-8)
    spec = log_spec.squeeze(0).transpose(0, 1)             # [T, 64]
    n = spec.shape[0]
    if n < TARGET_FRAMES:
        spec = torch.nn.functional.pad(spec, (0, 0, 0, TARGET_FRAMES - n), value=0.0)
    else:
        spec = spec[:TARGET_FRAMES]
    z = (hf_ratio - HF_STATS["hf_ratio_mean"]) / HF_STATS["hf_ratio_std"]
    return {"spec": spec, "frames": int(n), "hf_ratio": hf_ratio, "hf_z": float(z),
            "effective_sec": y.shape[-1] / SR}


def event_waveform(audio: np.ndarray, layer1_out: dict) -> torch.Tensor:
    """Cut the Layer 1 segment and pass it through a PCM-16 WAV, like the event files."""
    seg = layer1_out.get("segment")
    clip = audio[seg["start_sample"]:seg["end_sample"]] if seg else audio
    buffer = io.BytesIO()
    sf.write(buffer, clip.astype(np.float32), SR, subtype="PCM_16", format="WAV")
    buffer.seek(0)
    return read_wav(buffer)


def read_wav(source) -> torch.Tensor:
    """Read a WAV as [1, N] float32, scaled like torchaudio.load (int16 / 32768)."""
    data, sr = sf.read(source, dtype="float32", always_2d=True)
    assert sr == SR, f"expected {SR} Hz, got {sr}"
    return torch.from_numpy(data.mean(axis=1, keepdims=True).T.copy())


def analyse(data: bytes, models: dict) -> dict:
    audio = load_audio(data)
    if len(audio) < SR * 0.3:
        raise ValueError("錄音太短，請至少錄 1 秒以上")
    l1 = run_layer1(audio)
    l2 = run_layer2(audio)
    inp = model_input_from_wav(event_waveform(audio, l1))
    outputs = {}
    for key, model in models.items():
        outputs[key] = model.predict(inp["spec"], inp["hf_z"])
    return {
        "waveform": _envelope(audio),
        "layer1": l1,
        "layer2": l2,
        "model_input": {
            "mel": np.round(inp["spec"].numpy().T, 3).tolist(),   # [64, 128]
            "frames": inp["frames"], "effective_sec": round(inp["effective_sec"], 3),
            "hf_ratio": round(inp["hf_ratio"], 4), "hf_z": round(inp["hf_z"], 3),
        },
        "models": outputs,
    }
