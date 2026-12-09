#!/usr/bin/env python3
"""Blow-aware re-segmentation for the internal pediatric audio dataset.

The detector deliberately uses energy only as a silence gate. Candidate
ranking is spectral_flatness * (1 - voiced); energy magnitude is never a
score multiplier because the forced-expiration blow can be quieter than
bystander speech.

Examples:
    python resegment_blow_aware.py
    python resegment_blow_aware.py --orig-dirs audios,_staging_clean_mp3
    python resegment_blow_aware.py --include-basenames RECORDING_A,RECORDING_B
"""

from __future__ import annotations

import argparse
import hashlib
import html
import math
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import librosa
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import soundfile as sf
from scipy.signal import spectrogram


SAMPLE_RATE = 16000
FRAME_SEC = 0.025
HOP_SEC = 0.010
FRAME_SAMPLES = int(round(SAMPLE_RATE * FRAME_SEC))
HOP_SAMPLES = int(round(SAMPLE_RATE * HOP_SEC))
PITCH_MIN_HZ = 75.0
PITCH_MAX_HZ = 400.0
VOICED_PEAK_THRESHOLD = 0.45
CONTROL_LEVELS = {0: "well", 1: "partly", 2: "uncontrolled"}
AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".flac", ".ogg"}


@dataclass(frozen=True)
class FrameFeatures:
    rms: np.ndarray
    flatness: np.ndarray
    voiced: np.ndarray
    pitch_peak: np.ndarray
    gate: np.ndarray
    blow_score: np.ndarray


@dataclass(frozen=True)
class BlowCandidate:
    start_sample: int
    end_sample: int
    start_frame: int
    end_frame: int
    score_mean: float
    score_peak: float
    energy_ratio: float
    voiced_frac: float
    gate_frac: float

    @property
    def start_sec(self) -> float:
        return self.start_sample / SAMPLE_RATE

    @property
    def duration_sec(self) -> float:
        return (self.end_sample - self.start_sample) / SAMPLE_RATE


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Re-segment PEF-control recordings with an energy-gated, "
            "flatness/voicing blow detector and emit human-review artifacts."
        )
    )
    parser.add_argument(
        "--csv-path",
        default="dataset_multimodal_merged.csv",
        help="labeled CSV; uses qc_passed=True and labels 0/1/2",
    )
    parser.add_argument(
        "--orig-dirs",
        default="audios,_staging_clean_mp3",
        help=(
            "comma-separated original-audio directories, in priority order; "
            "both audios and _staging_clean_mp3 are required for the full set"
        ),
    )
    parser.add_argument(
        "--old-event-dir",
        default="audios_event_only",
        help="read-only old event cuts used to compute old_voiced_frac",
    )
    parser.add_argument(
        "--report-path",
        default="audio_preprocess_report.csv",
        help="read-only old-cut report containing source_start/end_sec",
    )
    parser.add_argument(
        "--out-dir",
        default="audios_event_blowaware",
        help="new output directory for corrected WAVs and review plots",
    )
    parser.add_argument(
        "--report-out",
        default="",
        help="QC CSV path; default is <out-dir>/seg_qc_report.csv",
    )
    parser.add_argument(
        "--decision-out",
        default="",
        help=(
            "human decision manifest path; default is "
            "<out-dir>/seg_decision_manifest.csv"
        ),
    )
    parser.add_argument(
        "--energy-gate-ratio",
        type=float,
        default=0.05,
        help="gate frames where RMS > ratio * max RMS; never weights blow_score",
    )
    parser.add_argument(
        "--core-window-sec",
        type=float,
        default=0.6,
        help="rolling max-mean blow-score core window",
    )
    parser.add_argument(
        "--max-window-sec",
        type=float,
        default=1.5,
        help="maximum duration after score-based extension",
    )
    parser.add_argument(
        "--min-gate-frac",
        type=float,
        default=0.35,
        help="minimum gated-frame fraction for a candidate core",
    )
    parser.add_argument(
        "--extend-score-frac",
        type=float,
        default=0.5,
        help="extend while gated edge score stays above this fraction of core mean",
    )
    parser.add_argument(
        "--review-voiced-threshold",
        type=float,
        default=0.35,
        help="new voiced fraction at or above this is auto_flag=review",
    )
    parser.add_argument(
        "--no-blow-voiced-threshold",
        type=float,
        default=0.60,
        help="new voiced fraction above this is auto_flag=no_blow",
    )
    parser.add_argument(
        "--ok-plot-sample",
        type=int,
        default=30,
        help="random ok rows plotted in addition to every review/no_blow row",
    )
    parser.add_argument(
        "--plot-seed",
        type=int,
        default=42,
        help="seed for the random sample of ok review plots",
    )
    parser.add_argument(
        "--include-basenames",
        default="",
        help="optional comma-separated exact basenames for smoke testing only",
    )
    parser.add_argument(
        "--expected-count",
        type=int,
        default=0,
        help="assert the labeled audio count when positive; 0 skips the count assert",
    )
    parser.add_argument(
        "--legacy-detector",
        action="store_true",
        help="use the Task-38 rolling-core detector and its existing knobs",
    )
    parser.add_argument(
        "--selection-max-voiced-frac",
        type=float,
        default=0.25,
        help="maximum voiced-frame fraction admitted by the new window selector",
    )
    parser.add_argument(
        "--selection-min-flatness",
        type=float,
        default=0.002,
        help="minimum flatness for a frame to support a sustained blow window",
    )
    parser.add_argument(
        "--selection-min-support-frac",
        type=float,
        default=0.20,
        help="minimum gated, unvoiced, flat-frame fraction in a new candidate",
    )
    parser.add_argument(
        "--selection-min-contiguous-sec",
        type=float,
        default=0.05,
        help="minimum contiguous gated, unvoiced, flat support inside a window",
    )
    parser.add_argument(
        "--selection-min-window-sec",
        type=float,
        default=0.25,
        help="minimum sustained-window duration considered by the new detector",
    )
    parser.add_argument(
        "--selection-max-window-sec",
        type=float,
        default=2.0,
        help="maximum sustained-window duration considered by the new detector",
    )
    parser.add_argument(
        "--selection-duration-cap-sec",
        type=float,
        default=1.25,
        help="duration reward cap in mean_blow_score * min(duration, cap)",
    )
    parser.add_argument(
        "--selection-review-min-duration-sec",
        type=float,
        default=0.50,
        help="new candidates shorter than this remain review rather than ok",
    )
    parser.add_argument(
        "--selection-min-voiced-improvement",
        type=float,
        default=0.0,
        help="replace a legacy cut only when voiced fraction improves by this much",
    )
    parser.add_argument(
        "--selection-min-duration-gain-sec",
        type=float,
        default=0.50,
        help="replace a legacy cut only when the sustained cut is this much longer",
    )
    parser.add_argument(
        "--validation-human-csv",
        default="",
        help="run Task-39 validation-only mode on the 116-row human review CSV",
    )
    parser.add_argument(
        "--validation-task38-report",
        default="",
        help="Task-38 seg_qc_report.csv used for legacy-reproduction assertions",
    )
    parser.add_argument(
        "--validation-out-dir",
        default="detector_validation_task39",
        help="validation table, summary, and old/new/human overlay plot directory",
    )
    args = parser.parse_args()
    assert 0.0 < args.energy_gate_ratio < 1.0
    assert 0.0 < args.core_window_sec <= args.max_window_sec
    assert args.max_window_sec <= 3.0
    assert 0.0 < args.min_gate_frac <= 1.0
    assert 0.0 <= args.extend_score_frac <= 1.0
    assert 0.0 <= args.review_voiced_threshold < args.no_blow_voiced_threshold <= 1.0
    assert args.ok_plot_sample >= 0
    assert args.expected_count >= 0
    assert 0.0 <= args.selection_max_voiced_frac < 1.0
    assert 0.0 <= args.selection_min_flatness <= 1.0
    assert 0.0 < args.selection_min_support_frac <= 1.0
    assert 0.0 < args.selection_min_contiguous_sec <= args.selection_min_window_sec
    assert 0.0 < args.selection_min_window_sec <= args.selection_max_window_sec
    assert args.selection_max_window_sec <= 3.0
    assert 0.0 < args.selection_duration_cap_sec <= args.selection_max_window_sec
    assert 0.0 <= args.selection_review_min_duration_sec <= args.selection_max_window_sec
    assert 0.0 <= args.selection_min_voiced_improvement < 1.0
    assert 0.0 <= args.selection_min_duration_gain_sec <= args.selection_max_window_sec
    assert bool(args.validation_human_csv) == bool(args.validation_task38_report), (
        "validation mode requires both --validation-human-csv and "
        "--validation-task38-report"
    )
    return args


def _truthy(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip().str.casefold().isin(
        {"true", "1", "yes", "y"}
    )


def _load_labeled_rows(
    csv_path: Path,
    include_basenames: set[str] | None,
    expected_count: int,
) -> pd.DataFrame:
    frame = pd.read_csv(csv_path)
    required = {"file_name", "label", "qc_passed"}
    assert required.issubset(frame.columns), (
        f"{csv_path} missing columns {sorted(required - set(frame.columns))}"
    )
    frame = frame.copy()
    frame["label"] = pd.to_numeric(frame["label"], errors="coerce")
    frame = frame[_truthy(frame["qc_passed"]) & frame["label"].isin([0, 1, 2])]
    has_audio = (
        frame["file_name"].notna()
        & frame["file_name"].astype(str).str.strip().ne("")
    )
    frame = frame[has_audio]
    frame["label"] = frame["label"].astype(int)
    frame["basename"] = frame["file_name"].astype(str).map(
        lambda value: Path(value).stem
    )
    assert not frame["basename"].duplicated().any(), (
        "Each labeled basename must appear exactly once"
    )
    print(f"Labeled rows with audio filename: {len(frame)}")
    if include_basenames is None:
        if expected_count > 0:
            assert len(frame) == expected_count, (
                f"Expected {expected_count} labeled recordings, got {len(frame)}"
            )
    else:
        missing = include_basenames - set(frame["basename"])
        assert not missing, f"Smoke basenames absent from labeled CSV: {sorted(missing)}"
        frame = frame[frame["basename"].isin(include_basenames)].copy()
        assert len(frame) == len(include_basenames)
    return frame[["basename", "label"]].sort_values("basename").reset_index(drop=True)


def _parse_orig_dirs(value: str) -> list[Path]:
    directories = [Path(item.strip()).resolve() for item in value.split(",") if item.strip()]
    assert len(directories) >= 1, "--orig-dirs must include at least one audio directory"
    return directories


def _index_audio(
    directories: Sequence[Path],
) -> tuple[dict[str, Path], dict[str, list[Path]]]:
    selected: dict[str, Path] = {}
    alternatives: dict[str, list[Path]] = {}
    for directory in directories:
        if not directory.is_dir():
            print(f"[Index] missing directory: {directory}")
            continue
        directory_count = 0
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or path.suffix.casefold() not in AUDIO_SUFFIXES:
                continue
            directory_count += 1
            key = path.stem.casefold()
            alternatives.setdefault(key, []).append(path)
            selected.setdefault(key, path)
        print(f"[Index] {directory}: {directory_count:,} audio files")
    return selected, alternatives


def _has_ftyp_header(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(8)[4:8] == b"ftyp"
    except OSError:
        return False


def _valid_cached_wav(path: Path) -> bool:
    try:
        info = sf.info(path)
        return info.samplerate == SAMPLE_RATE and info.channels == 1 and info.frames > 0
    except (OSError, RuntimeError):
        return False


def _prepare_m4a_sources(
    selected: dict[str, Path],
    cache_dir: Path,
) -> set[str]:
    disguised = {
        key: path for key, path in selected.items() if _has_ftyp_header(path)
    }
    if not disguised:
        print("[M4A] detected=0 transcoded=0 flagged=0")
        return set()

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        print(
            f"[M4A] detected={len(disguised)} transcoded=0 "
            f"flagged={len(disguised)} (ffmpeg unavailable)"
        )
        return set(disguised)

    cache_dir.mkdir(parents=True, exist_ok=True)
    failed: set[str] = set()
    transcoded = 0
    for key, source in disguised.items():
        target = cache_dir / f"{source.stem}.wav"
        if not (
            _valid_cached_wav(target)
            and target.stat().st_mtime_ns >= source.stat().st_mtime_ns
        ):
            temporary = target.with_suffix(".tmp.wav")
            temporary.unlink(missing_ok=True)
            completed = subprocess.run(
                [
                    ffmpeg,
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(source),
                    "-ac",
                    "1",
                    "-ar",
                    str(SAMPLE_RATE),
                    "-c:a",
                    "pcm_s16le",
                    str(temporary),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            if completed.returncode != 0 or not _valid_cached_wav(temporary):
                temporary.unlink(missing_ok=True)
                failed.add(key)
                continue
            temporary.replace(target)
        selected[key] = target
        transcoded += 1
    print(
        f"[M4A] detected={len(disguised)} transcoded={transcoded} "
        f"flagged={len(failed)}"
    )
    return failed


def _index_single_dir(directory: Path) -> dict[str, Path]:
    if not directory.is_dir():
        return {}
    return {
        path.stem.casefold(): path
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.suffix.casefold() in AUDIO_SUFFIXES
    }


def _load_old_bounds(report_path: Path) -> dict[str, tuple[float, float]]:
    if not report_path.is_file():
        print(f"[Old report] missing: {report_path}")
        return {}
    frame = pd.read_csv(report_path)
    required = {"filename", "source_start_sec", "source_end_sec"}
    if not required.issubset(frame.columns):
        print(
            f"[Old report] required columns absent; old bounds unavailable: "
            f"{sorted(required - set(frame.columns))}"
        )
        return {}
    bounds: dict[str, tuple[float, float]] = {}
    for row in frame.itertuples(index=False):
        basename = Path(str(row.filename)).stem.casefold()
        start = pd.to_numeric(pd.Series([row.source_start_sec]), errors="coerce").iloc[0]
        end = pd.to_numeric(pd.Series([row.source_end_sec]), errors="coerce").iloc[0]
        if np.isfinite(start) and np.isfinite(end) and end > start:
            bounds.setdefault(basename, (float(start), float(end)))
    return bounds


def _load_audio(path: Path) -> np.ndarray:
    audio, sample_rate = librosa.load(
        path, sr=SAMPLE_RATE, mono=True, dtype=np.float32
    )
    assert sample_rate == SAMPLE_RATE
    assert audio.ndim == 1
    audio = np.nan_to_num(audio, copy=False)
    return np.clip(audio, -1.0, 1.0)


def _frame_audio(audio: np.ndarray) -> np.ndarray:
    if len(audio) < FRAME_SAMPLES:
        audio = np.pad(audio, (0, FRAME_SAMPLES - len(audio)))
    frames = np.lib.stride_tricks.sliding_window_view(
        audio, FRAME_SAMPLES
    )[::HOP_SAMPLES]
    assert frames.ndim == 2 and frames.shape[1] == FRAME_SAMPLES
    return np.asarray(frames, dtype=np.float64)


def _frame_features(
    audio: np.ndarray,
    energy_gate_ratio: float,
) -> FrameFeatures:
    frames = _frame_audio(audio)
    epsilon = 1e-12
    rms = np.sqrt(np.mean(frames * frames, axis=1))

    windowed = frames * np.hanning(FRAME_SAMPLES)[None, :]
    power = np.abs(np.fft.rfft(windowed, axis=1)) ** 2
    flatness = np.exp(np.mean(np.log(power + epsilon), axis=1)) / (
        np.mean(power, axis=1) + epsilon
    )
    flatness = np.clip(flatness, 0.0, 1.0)

    demeaned = frames - frames.mean(axis=1, keepdims=True)
    fft_size = 1 << math.ceil(math.log2(2 * FRAME_SAMPLES - 1))
    spectrum = np.fft.rfft(demeaned, n=fft_size, axis=1)
    autocorrelation = np.fft.irfft(
        spectrum * np.conj(spectrum), n=fft_size, axis=1
    )[:, :FRAME_SAMPLES]
    normalized = autocorrelation / (
        np.maximum(autocorrelation[:, :1], epsilon)
    )
    min_lag = int(math.floor(SAMPLE_RATE / PITCH_MAX_HZ))
    max_lag = int(math.ceil(SAMPLE_RATE / PITCH_MIN_HZ))
    pitch_peak = normalized[:, min_lag : max_lag + 1].max(axis=1)
    voiced = pitch_peak > VOICED_PEAK_THRESHOLD

    maximum_rms = float(rms.max(initial=0.0))
    gate = (
        rms > energy_gate_ratio * maximum_rms
        if maximum_rms > epsilon
        else np.zeros_like(rms, dtype=bool)
    )

    # Critical invariant: energy is a gate, never a score multiplier.
    blow_score = np.zeros_like(flatness)
    blow_score[gate] = flatness[gate] * (~voiced[gate]).astype(np.float64)
    assert np.allclose(
        blow_score[gate],
        flatness[gate] * (1.0 - voiced[gate].astype(np.float64)),
    )
    assert np.all(blow_score[~gate] == 0.0)
    return FrameFeatures(
        rms=rms,
        flatness=flatness,
        voiced=voiced,
        pitch_peak=pitch_peak,
        gate=gate,
        blow_score=blow_score,
    )


def _rolling_sum(values: np.ndarray, width: int) -> np.ndarray:
    if len(values) < width:
        return np.asarray([], dtype=np.float64)
    cumulative = np.concatenate([[0.0], np.cumsum(values, dtype=np.float64)])
    return cumulative[width:] - cumulative[:-width]


def _detect_blow_legacy(
    audio: np.ndarray,
    energy_gate_ratio: float,
    core_window_sec: float,
    max_window_sec: float,
    min_gate_frac: float,
    extend_score_frac: float,
) -> tuple[BlowCandidate | None, FrameFeatures]:
    features = _frame_features(audio, energy_gate_ratio)
    core_frames = max(1, int(round(core_window_sec / HOP_SEC)))
    core_frames = min(core_frames, len(features.rms))
    score_sum = _rolling_sum(features.blow_score, core_frames)
    gate_count = _rolling_sum(features.gate.astype(np.float64), core_frames)
    if not len(score_sum):
        return None, features

    valid = gate_count >= math.ceil(min_gate_frac * core_frames)
    means = score_sum / core_frames
    means[~valid] = -np.inf
    if not np.isfinite(means).any() or float(np.max(means)) <= 0.0:
        return None, features

    core_start = int(np.argmax(means))
    core_end = core_start + core_frames
    threshold = extend_score_frac * float(means[core_start])
    max_frames = max(core_frames, int(round(max_window_sec / HOP_SEC)))
    left = core_start
    right = core_end
    while left > 0 and right - left < max_frames:
        edge = left - 1
        if not features.gate[edge] or features.blow_score[edge] < threshold:
            break
        left -= 1
    while right < len(features.rms) and right - left < max_frames:
        edge = right
        if not features.gate[edge] or features.blow_score[edge] < threshold:
            break
        right += 1

    start_sample = left * HOP_SAMPLES
    end_sample = min(
        len(audio),
        (right - 1) * HOP_SAMPLES + FRAME_SAMPLES,
        start_sample + int(round(max_window_sec * SAMPLE_RATE)),
    )
    if end_sample <= start_sample:
        return None, features
    segment_slice = slice(left, right)
    maximum_rms = max(float(features.rms.max(initial=0.0)), 1e-12)
    candidate = BlowCandidate(
        start_sample=start_sample,
        end_sample=end_sample,
        start_frame=left,
        end_frame=right,
        score_mean=float(np.mean(features.blow_score[segment_slice])),
        score_peak=float(np.max(features.blow_score[segment_slice])),
        energy_ratio=float(
            np.mean(features.rms[segment_slice]) / maximum_rms
        ),
        voiced_frac=float(np.mean(features.voiced[segment_slice])),
        gate_frac=float(np.mean(features.gate[segment_slice])),
    )
    return candidate, features


def _detect_blow(
    audio: np.ndarray,
    energy_gate_ratio: float,
    core_window_sec: float,
    max_window_sec: float,
    min_gate_frac: float,
    extend_score_frac: float,
    *,
    legacy_detector: bool = False,
    selection_max_voiced_frac: float = 0.25,
    selection_min_flatness: float = 0.002,
    selection_min_support_frac: float = 0.20,
    selection_min_contiguous_sec: float = 0.05,
    selection_min_window_sec: float = 0.25,
    selection_max_window_sec: float = 2.0,
    selection_duration_cap_sec: float = 1.25,
    selection_min_voiced_improvement: float = 0.0,
    selection_min_duration_gain_sec: float = 0.50,
) -> tuple[BlowCandidate | None, FrameFeatures, str, str]:
    if legacy_detector:
        candidate, features = _detect_blow_legacy(
            audio,
            energy_gate_ratio=energy_gate_ratio,
            core_window_sec=core_window_sec,
            max_window_sec=max_window_sec,
            min_gate_frac=min_gate_frac,
            extend_score_frac=extend_score_frac,
        )
        return (
            candidate,
            features,
            "legacy_detector" if candidate is not None else "no_candidate",
            "explicit_legacy_detector",
        )

    legacy_candidate, features = _detect_blow_legacy(
        audio,
        energy_gate_ratio=energy_gate_ratio,
        core_window_sec=core_window_sec,
        max_window_sec=max_window_sec,
        min_gate_frac=min_gate_frac,
        extend_score_frac=extend_score_frac,
    )
    frame_count = len(features.rms)
    min_frames = max(1, int(round(selection_min_window_sec / HOP_SEC)))
    max_frames = min(
        frame_count,
        max(min_frames, int(round(selection_max_window_sec / HOP_SEC))),
    )
    if frame_count < min_frames:
        return (
            legacy_candidate,
            features,
            "legacy_retained" if legacy_candidate is not None else "no_candidate",
            "recording_shorter_than_selection_min_window",
        )

    # A support frame must pass the energy gate, be unvoiced, and have enough
    # spectral flatness. Energy never enters the ranking magnitude.
    support = (
        features.gate
        & (~features.voiced)
        & (features.flatness >= selection_min_flatness)
    )
    score_cumulative = np.concatenate(
        [[0.0], np.cumsum(features.blow_score, dtype=np.float64)]
    )
    voiced_cumulative = np.concatenate(
        [[0.0], np.cumsum(features.voiced, dtype=np.float64)]
    )
    gate_cumulative = np.concatenate(
        [[0.0], np.cumsum(features.gate, dtype=np.float64)]
    )
    support_cumulative = np.concatenate(
        [[0.0], np.cumsum(support, dtype=np.float64)]
    )
    contiguous_frames = max(
        1,
        int(round(selection_min_contiguous_sec / HOP_SEC)),
    )
    contiguous_hits = (
        _rolling_sum(support.astype(np.float64), contiguous_frames)
        >= contiguous_frames
    )

    best_rank = -np.inf
    best_start = -1
    best_end = -1
    # Five hops = 50 ms. Searching several sustained durations prevents the
    # old fixed 0.6 s preference while keeping the pass deterministic.
    widths = list(range(min_frames, max_frames + 1, 5))
    if widths[-1] != max_frames:
        widths.append(max_frames)
    for width in widths:
        score_mean = (
            score_cumulative[width:] - score_cumulative[:-width]
        ) / width
        voiced_frac = (
            voiced_cumulative[width:] - voiced_cumulative[:-width]
        ) / width
        gate_frac = (
            gate_cumulative[width:] - gate_cumulative[:-width]
        ) / width
        support_frac = (
            support_cumulative[width:] - support_cumulative[:-width]
        ) / width
        contained_hit_count = _rolling_sum(
            contiguous_hits.astype(np.float64),
            width - contiguous_frames + 1,
        )
        contains_contiguous_support = contained_hit_count > 0.0
        assert len(contains_contiguous_support) == len(score_mean)
        duration_sec = width * HOP_SEC
        rank = (
            score_mean
            * min(duration_sec, selection_duration_cap_sec)
            * (1.0 - voiced_frac)
        )
        valid = (
            (voiced_frac <= selection_max_voiced_frac)
            & (gate_frac >= min_gate_frac)
            & (support_frac >= selection_min_support_frac)
            & contains_contiguous_support
        )
        rank[~valid] = -np.inf
        if not np.isfinite(rank).any():
            continue
        start = int(np.argmax(rank))
        if float(rank[start]) > best_rank:
            best_rank = float(rank[start])
            best_start = start
            best_end = start + width

    if best_start < 0:
        return (
            legacy_candidate,
            features,
            "legacy_retained" if legacy_candidate is not None else "no_candidate",
            "no_sustained_window",
        )
    start_sample = best_start * HOP_SAMPLES
    end_sample = min(
        len(audio),
        (best_end - 1) * HOP_SAMPLES + FRAME_SAMPLES,
        start_sample + int(round(selection_max_window_sec * SAMPLE_RATE)),
    )
    if end_sample <= start_sample:
        return (
            legacy_candidate,
            features,
            "legacy_retained" if legacy_candidate is not None else "no_candidate",
            "invalid_sustained_bounds",
        )
    segment_slice = slice(best_start, best_end)
    maximum_rms = max(float(features.rms.max(initial=0.0)), 1e-12)
    sustained_candidate = BlowCandidate(
        start_sample=start_sample,
        end_sample=end_sample,
        start_frame=best_start,
        end_frame=best_end,
        score_mean=float(np.mean(features.blow_score[segment_slice])),
        score_peak=float(np.max(features.blow_score[segment_slice])),
        energy_ratio=float(np.mean(features.rms[segment_slice]) / maximum_rms),
        voiced_frac=float(np.mean(features.voiced[segment_slice])),
        gate_frac=float(np.mean(features.gate[segment_slice])),
    )
    assert sustained_candidate.voiced_frac <= selection_max_voiced_frac + 1e-12
    assert sustained_candidate.duration_sec <= selection_max_window_sec + 1e-12
    if legacy_candidate is None:
        return sustained_candidate, features, "sustained_selected", "legacy_no_candidate"
    voiced_improvement = (
        legacy_candidate.voiced_frac - sustained_candidate.voiced_frac
    )
    duration_gain = (
        sustained_candidate.duration_sec - legacy_candidate.duration_sec
    )
    if (
        voiced_improvement >= selection_min_voiced_improvement
        and duration_gain >= selection_min_duration_gain_sec
    ):
        return (
            sustained_candidate,
            features,
            "sustained_selected",
            "replacement_thresholds_met",
        )
    failed_thresholds: list[str] = []
    if voiced_improvement < selection_min_voiced_improvement:
        failed_thresholds.append("insufficient_voiced_improvement")
    if duration_gain < selection_min_duration_gain_sec:
        failed_thresholds.append("insufficient_duration_gain")
    assert failed_thresholds
    return legacy_candidate, features, "legacy_retained", "+".join(failed_thresholds)


def _voiced_fraction(audio: np.ndarray, energy_gate_ratio: float) -> float:
    if not len(audio):
        return float("nan")
    features = _frame_features(audio, energy_gate_ratio)
    return float(np.mean(features.voiced))

def _classify_candidate(
    candidate: BlowCandidate | None,
    review_threshold: float,
    no_blow_threshold: float,
    minimum_ok_duration_sec: float = 0.0,
) -> str:
    if candidate is None or candidate.voiced_frac > no_blow_threshold:
        return "no_blow"
    if (
        candidate.voiced_frac >= review_threshold
        or candidate.duration_sec < minimum_ok_duration_sec
    ):
        return "review"
    return "ok"


def _candidate_bounds(candidate: BlowCandidate | None) -> tuple[float, float]:
    if candidate is None:
        return float("nan"), float("nan")
    return candidate.start_sec, candidate.start_sec + candidate.duration_sec


def _write_event_wav(
    out_dir: Path,
    basename: str,
    audio: np.ndarray,
    candidate: BlowCandidate,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    output_path = out_dir / f"{basename}.wav"
    segment = audio[candidate.start_sample : candidate.end_sample]
    assert len(segment) > 0
    sf.write(output_path, segment.astype(np.float32), SAMPLE_RATE, subtype="PCM_16")
    return output_path


def _plot_review(
    row: pd.Series,
    original_audio: np.ndarray | None,
    old_audio: np.ndarray | None,
    plot_dir: Path,
) -> None:
    basename = str(row["basename"])
    plot_dir.mkdir(parents=True, exist_ok=True)

    plot_audio = original_audio
    old_start = float(row["old_start_sec"])
    old_end = float(row["old_end_sec"])
    if plot_audio is None and old_audio is not None:
        plot_audio = old_audio
        old_start = 0.0
        old_end = len(old_audio) / SAMPLE_RATE

    fig, axes = plt.subplots(
        2, 1, figsize=(12, 6.5), sharex=True, constrained_layout=True
    )
    if plot_audio is None or not len(plot_audio):
        for axis in axes:
            axis.text(
                0.5,
                0.5,
                "Original audio not found",
                transform=axis.transAxes,
                ha="center",
                va="center",
            )
            axis.set_xlim(0.0, 1.0)
    else:
        times = np.arange(len(plot_audio), dtype=np.float64) / SAMPLE_RATE
        axes[0].plot(times, plot_audio, color="#30475e", linewidth=0.5)
        axes[0].set_ylabel("Amplitude")

        frequencies, spec_times, spec_power = spectrogram(
            plot_audio,
            fs=SAMPLE_RATE,
            window="hann",
            nperseg=FRAME_SAMPLES,
            noverlap=FRAME_SAMPLES - HOP_SAMPLES,
            nfft=512,
            mode="psd",
        )
        spec_db = 10.0 * np.log10(np.maximum(spec_power, 1e-12))
        axes[1].pcolormesh(
            spec_times,
            frequencies,
            spec_db,
            shading="auto",
            cmap="magma",
        )
        axes[1].set_ylim(0, SAMPLE_RATE / 2)
        axes[1].set_ylabel("Frequency (Hz)")
        axes[1].set_xlabel("Time (s)")

    if np.isfinite(old_start) and np.isfinite(old_end) and old_end > old_start:
        for axis in axes:
            axis.axvspan(
                old_start,
                old_end,
                color="#d62728",
                alpha=0.22,
                label="old cut",
            )
    new_start = float(row["blow_start_sec"])
    new_duration = float(row["blow_dur_sec"])
    if np.isfinite(new_start) and np.isfinite(new_duration) and new_duration > 0.0:
        for axis in axes:
            axis.axvspan(
                new_start,
                new_start + new_duration,
                color="#2ca02c",
                alpha=0.24,
                label="new cut",
            )

    handles, labels = axes[0].get_legend_handles_labels()
    if handles:
        by_label = dict(zip(labels, handles))
        axes[0].legend(by_label.values(), by_label.keys(), loc="upper right")
    old_voiced = row["old_voiced_frac"]
    new_voiced = row["new_voiced_frac"]
    old_text = f"{old_voiced:.3f}" if np.isfinite(old_voiced) else "NA"
    new_text = f"{new_voiced:.3f}" if np.isfinite(new_voiced) else "NA"
    axes[0].set_title(
        f"{basename} | label={row['label']} | auto_flag={row['auto_flag']} | "
        f"old voiced={old_text} | new voiced={new_text}"
    )
    fig.savefig(plot_dir / f"{row['auto_flag']}_{basename}.png", dpi=130)
    plt.close(fig)


def _process_recordings(
    labeled: pd.DataFrame,
    original_index: dict[str, Path],
    alternatives: dict[str, list[Path]],
    m4a_needs_ffmpeg: set[str],
    old_event_index: dict[str, Path],
    old_bounds: dict[str, tuple[float, float]],
    args: argparse.Namespace,
) -> tuple[pd.DataFrame, dict[str, np.ndarray | None], dict[str, np.ndarray | None]]:
    out_dir = Path(args.out_dir).resolve()
    audio_cache: dict[str, np.ndarray | None] = {}
    old_audio_cache: dict[str, np.ndarray | None] = {}
    records: list[dict[str, object]] = []

    for item in labeled.itertuples(index=False):
        basename = str(item.basename)
        key = basename.casefold()
        label = int(item.label)
        source = original_index.get(key)
        old_path = old_event_index.get(key)
        original_audio: np.ndarray | None = None
        old_audio: np.ndarray | None = None
        candidate: BlowCandidate | None = None
        selection_source = "no_candidate"
        fallback_reason = "not_processed"
        error = ""

        if old_path is not None:
            try:
                old_audio = _load_audio(old_path)
            except Exception as exc:
                error = f"old_event_load_error: {exc}"
        old_audio_cache[basename] = old_audio
        old_voiced = (
            _voiced_fraction(old_audio, args.energy_gate_ratio)
            if old_audio is not None
            else float("nan")
        )

        if key in m4a_needs_ffmpeg:
            error = "m4a_needs_ffmpeg"
        elif source is not None:
            try:
                original_audio = _load_audio(source)
                candidate, _, selection_source, fallback_reason = _detect_blow(
                    original_audio,
                    energy_gate_ratio=args.energy_gate_ratio,
                    core_window_sec=args.core_window_sec,
                    max_window_sec=args.max_window_sec,
                    min_gate_frac=args.min_gate_frac,
                    extend_score_frac=args.extend_score_frac,
                    legacy_detector=args.legacy_detector,
                    selection_max_voiced_frac=args.selection_max_voiced_frac,
                    selection_min_flatness=args.selection_min_flatness,
                    selection_min_support_frac=args.selection_min_support_frac,
                    selection_min_contiguous_sec=(
                        args.selection_min_contiguous_sec
                    ),
                    selection_min_window_sec=args.selection_min_window_sec,
                    selection_max_window_sec=args.selection_max_window_sec,
                    selection_duration_cap_sec=args.selection_duration_cap_sec,
                    selection_min_voiced_improvement=(
                        args.selection_min_voiced_improvement
                    ),
                    selection_min_duration_gain_sec=(
                        args.selection_min_duration_gain_sec
                    ),
                )
            except Exception as exc:
                error = f"{error}; " if error else ""
                error += f"original_load_or_detect_error: {exc}"
        else:
            error = f"{error}; " if error else ""
            error += "original_not_found"
        audio_cache[basename] = original_audio

        auto_flag = _classify_candidate(
            candidate,
            args.review_voiced_threshold,
            args.no_blow_voiced_threshold,
            minimum_ok_duration_sec=(
                0.0
                if args.legacy_detector
                else args.selection_review_min_duration_sec
            ),
        )
        output_path = ""
        stale_path = out_dir / f"{basename}.wav"
        if auto_flag == "no_blow":
            if stale_path.exists():
                stale_path.unlink()
        else:
            assert original_audio is not None and candidate is not None
            output_path = str(
                _write_event_wav(out_dir, basename, original_audio, candidate)
            )

        old_start, old_end = old_bounds.get(
            key,
            (
                0.0 if old_audio is not None else float("nan"),
                len(old_audio) / SAMPLE_RATE
                if old_audio is not None
                else float("nan"),
            ),
        )
        new_start, new_end = _candidate_bounds(candidate)
        records.append(
            {
                "basename": basename,
                "label": label,
                "control_level": CONTROL_LEVELS[label],
                "old_voiced_frac": old_voiced,
                "new_voiced_frac": (
                    candidate.voiced_frac
                    if candidate is not None
                    else float("nan")
                ),
                "blow_start_sec": new_start,
                "blow_dur_sec": (
                    candidate.duration_sec
                    if candidate is not None
                    else float("nan")
                ),
                "blow_end_sec": new_end,
                "blow_score_mean": (
                    candidate.score_mean if candidate is not None else float("nan")
                ),
                "blow_score_peak": (
                    candidate.score_peak if candidate is not None else float("nan")
                ),
                "energy_ratio": (
                    candidate.energy_ratio if candidate is not None else float("nan")
                ),
                "gate_frac": (
                    candidate.gate_frac if candidate is not None else float("nan")
                ),
                "orig_found": source is not None,
                "orig_path": str(source) if source is not None else "",
                "orig_alternative_count": len(alternatives.get(key, [])),
                "old_event_found": old_path is not None,
                "old_start_sec": old_start,
                "old_end_sec": old_end,
                "selection_source": selection_source,
                "fallback_reason": fallback_reason,
                "output_wav": output_path,
                "auto_flag": auto_flag,
                "flag": auto_flag,
                "error": error,
            }
        )

    return pd.DataFrame.from_records(records), audio_cache, old_audio_cache


def _write_reports(
    results: pd.DataFrame,
    report_out: Path,
    decision_out: Path,
) -> None:
    report_out.parent.mkdir(parents=True, exist_ok=True)
    decision_out.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(report_out, index=False, encoding="utf-8", na_rep="")

    required_auto = [
        "basename",
        "label",
        "old_voiced_frac",
        "new_voiced_frac",
        "blow_start_sec",
        "blow_dur_sec",
        "orig_found",
        "auto_flag",
    ]
    human_columns = ["decision", "reason", "reviewer", "reviewed_date"]
    decision = results[required_auto].copy()
    for column in human_columns:
        decision[column] = ""
    assert decision[human_columns].eq("").all(axis=None)
    decision.to_csv(decision_out, index=False, encoding="utf-8", na_rep="")


def _select_plot_rows(
    results: pd.DataFrame,
    ok_plot_sample: int,
    plot_seed: int,
) -> pd.DataFrame:
    mandatory = results[results["auto_flag"].isin(["review", "no_blow"])]
    ok_rows = results[results["auto_flag"].eq("ok")]
    sample_size = min(ok_plot_sample, len(ok_rows))
    sampled = (
        ok_rows.sample(n=sample_size, random_state=plot_seed)
        if sample_size
        else ok_rows.iloc[0:0]
    )
    selected = pd.concat([mandatory, sampled], ignore_index=True)
    assert len(selected) == len(mandatory) + sample_size
    return selected


def _print_summary(results: pd.DataFrame, report_out: Path, decision_out: Path) -> None:
    print(f"Processed recordings: {len(results)}")
    print(f"Original found: {int(results['orig_found'].sum())}/{len(results)}")
    print("Auto-flag counts:")
    print(results["auto_flag"].value_counts(dropna=False).to_string())
    print("Auto-flag counts by class:")
    print(
        pd.crosstab(
            results["control_level"],
            results["auto_flag"],
            dropna=False,
        ).to_string()
    )
    print(f"QC report: {report_out}")
    print(f"Decision manifest: {decision_out}")


def _interval_iou(
    first_start: float,
    first_end: float,
    second_start: float,
    second_end: float,
) -> float:
    values = [first_start, first_end, second_start, second_end]
    if not all(np.isfinite(value) for value in values):
        return float("nan")
    intersection = max(
        0.0,
        min(first_end, second_end) - max(first_start, second_start),
    )
    union = max(first_end, second_end) - min(first_start, second_start)
    return intersection / union if union > 0.0 else 0.0


def _plot_detector_validation(
    row: pd.Series,
    audio: np.ndarray,
    plot_dir: Path,
) -> None:
    plot_dir.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(
        2, 1, figsize=(12, 6.5), sharex=True, constrained_layout=True
    )
    times = np.arange(len(audio), dtype=np.float64) / SAMPLE_RATE
    axes[0].plot(times, audio, color="#30475e", linewidth=0.5)
    axes[0].set_ylabel("Amplitude")
    frequencies, spec_times, spec_power = spectrogram(
        audio,
        fs=SAMPLE_RATE,
        window="hann",
        nperseg=FRAME_SAMPLES,
        noverlap=FRAME_SAMPLES - HOP_SAMPLES,
        nfft=512,
        mode="psd",
    )
    axes[1].pcolormesh(
        spec_times,
        frequencies,
        10.0 * np.log10(np.maximum(spec_power, 1e-12)),
        shading="auto",
        cmap="magma",
    )
    axes[1].set_ylim(0, SAMPLE_RATE / 2)
    axes[1].set_ylabel("Frequency (Hz)")
    axes[1].set_xlabel("Time (s)")

    spans = [
        ("old Task-38", row["old_start_sec"], row["old_end_sec"], "#d62728", 0.22),
        ("new Task-39", row["new_start_sec"], row["new_end_sec"], "#2ca02c", 0.24),
        ("human bounds", row["human_start_sec"], row["human_end_sec"], "#1f77b4", 0.18),
    ]
    for label, start, end, color, alpha in spans:
        if np.isfinite(start) and np.isfinite(end) and end > start:
            for axis in axes:
                axis.axvspan(start, end, color=color, alpha=alpha, label=label)
    handles, labels = axes[0].get_legend_handles_labels()
    if handles:
        unique = dict(zip(labels, handles))
        axes[0].legend(unique.values(), unique.keys(), loc="upper right")
    axes[0].set_title(
        f"{row['basename']} | human={row['human_decision']} | "
        f"old={row['old_auto_flag']} | new={row['new_auto_flag']}"
    )
    fig.savefig(
        plot_dir / f"{row['human_decision']}_{row['basename']}.png",
        dpi=130,
    )
    plt.close(fig)


def _write_validation_review_html(validation: pd.DataFrame, out_dir: Path) -> Path:
    cards: list[str] = []
    for row in validation.itertuples(index=False):
        basename = str(row.basename)
        decision = str(row.human_decision)
        image_name = f"{decision}_{basename}.png"
        metrics = (
            f"old/new flag: {row.old_auto_flag}/{row.new_auto_flag}; "
            f"source: {row.new_selection_source}; reason: {row.new_fallback_reason}; "
            f"old/new bounds: {row.old_start_sec!s}-{row.old_end_sec!s} / "
            f"{row.new_start_sec!s}-{row.new_end_sec!s}"
        )
        cards.append(
            "<article class=\"card\">"
            f"<h2>{html.escape(basename)} "
            f"<span>{html.escape(decision)}</span></h2>"
            f"<p>{html.escape(metrics)}</p>"
            f"<img loading=\"lazy\" src=\"plots/{html.escape(image_name)}\" "
            f"alt=\"overlay for {html.escape(basename)}\">"
            "</article>"
        )
    document = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>TASK-039 detector validation review</title>
<style>
body{font-family:system-ui,sans-serif;margin:1rem;background:#f4f6f8;color:#17202a}
.card{background:white;padding:1rem;margin:1rem 0;border-radius:.5rem;box-shadow:0 1px 4px #0002}
h2{font-size:1rem} h2 span{font-weight:400;color:#566573} p{overflow-wrap:anywhere}
img{display:block;width:100%;height:auto;border:1px solid #d5d8dc}
</style></head><body>
<h1>TASK-039 detector validation (116 cases)</h1>
<p>Local PHI-bearing review artifact. Do not commit or publish.</p>
""" + "\n".join(cards) + "\n</body></html>\n"
    output = out_dir / "validation_review.html"
    output.write_text(document, encoding="utf-8", newline="\n")
    return output


def _preserve_task38_report_snapshot(task38_path: Path, out_dir: Path) -> Path:
    snapshot = out_dir / "task38_report_snapshot.csv"
    source_hash = _sha256_path(task38_path)
    if snapshot.exists():
        assert _sha256_path(snapshot) == source_hash, (
            f"Refusing to overwrite a different Task-38 snapshot: {snapshot}"
        )
    elif snapshot.resolve() != task38_path.resolve():
        shutil.copyfile(task38_path, snapshot)
    return snapshot


def _write_artifact_sha256_manifest(out_dir: Path) -> Path:
    output = out_dir / "artifact_sha256.csv"
    rows: list[dict[str, object]] = []
    for path in sorted(out_dir.rglob("*")):
        if not path.is_file() or path == output:
            continue
        rows.append(
            {
                "relative_path": path.relative_to(out_dir).as_posix(),
                "size_bytes": path.stat().st_size,
                "sha256": _sha256_path(path),
            }
        )
    pd.DataFrame.from_records(rows).to_csv(
        output, index=False, encoding="utf-8", lineterminator="\n"
    )
    return output


def _run_detector_validation_impl(
    args: argparse.Namespace,
    byte_check_dir: Path,
) -> None:
    human_path = Path(args.validation_human_csv).resolve()
    task38_path = Path(args.validation_task38_report).resolve()
    out_dir = Path(args.validation_out_dir).resolve()
    plot_dir = out_dir / "plots"
    out_dir.mkdir(parents=True, exist_ok=True)
    assert human_path.is_file(), f"human validation CSV missing: {human_path}"
    assert task38_path.is_file(), f"Task-38 report missing: {task38_path}"
    task38_snapshot = _preserve_task38_report_snapshot(task38_path, out_dir)

    human = pd.read_csv(human_path)
    required_human = {
        "basename",
        "decision",
        "recut_start",
        "recut_end",
    }
    assert required_human.issubset(human.columns), (
        f"human CSV missing {sorted(required_human - set(human.columns))}"
    )
    human = human.copy()
    human["human_decision"] = (
        human["decision"].fillna("").astype(str).str.strip().str.casefold()
    )
    human.loc[human["human_decision"].eq(""), "human_decision"] = "accept"
    assert len(human) == 116
    assert human["basename"].is_unique
    assert human["human_decision"].value_counts().to_dict() == {
        "recut": 52,
        "accept": 43,
        "exclude": 21,
    }
    recut_mask = human["human_decision"].eq("recut")
    assert human.loc[recut_mask, ["recut_start", "recut_end"]].notna().all(axis=None)
    assert (
        human.loc[recut_mask, "recut_end"]
        > human.loc[recut_mask, "recut_start"]
    ).all()

    task38 = pd.read_csv(task38_path)
    required_task38 = {
        "basename",
        "blow_start_sec",
        "blow_end_sec",
        "auto_flag",
        "orig_path",
        "output_wav",
    }
    assert required_task38.issubset(task38.columns), (
        f"Task-38 report missing {sorted(required_task38 - set(task38.columns))}"
    )
    assert task38["basename"].is_unique
    task38 = task38.set_index("basename", drop=False)
    assert set(human["basename"]).issubset(set(task38.index))
    source_index, _ = _index_audio(_parse_orig_dirs(args.orig_dirs))

    records: list[dict[str, object]] = []
    audio_cache: dict[str, np.ndarray] = {}
    input_hash_records: list[dict[str, object]] = []
    legacy_hash_records: list[dict[str, object]] = []
    legacy_wav_checked = 0
    legacy_wav_matches = 0
    for row in human.itertuples(index=False):
        basename = str(row.basename)
        old = task38.loc[basename]
        reported_source = Path(str(old["orig_path"]))
        source = (
            reported_source
            if reported_source.is_file()
            else source_index.get(basename.casefold())
        )
        assert source is not None and source.is_file(), f"source missing: {basename}"
        input_hash_records.append(
            {
                "basename": basename,
                "source_path": str(source.resolve()),
                "source_sha256": _sha256_path(source),
            }
        )
        audio = _load_audio(source)
        audio_cache[basename] = audio

        legacy, _ = _detect_blow_legacy(
            audio,
            energy_gate_ratio=args.energy_gate_ratio,
            core_window_sec=args.core_window_sec,
            max_window_sec=args.max_window_sec,
            min_gate_frac=args.min_gate_frac,
            extend_score_frac=args.extend_score_frac,
        )
        if legacy is None:
            assert pd.isna(old["blow_start_sec"]) and pd.isna(old["blow_end_sec"]), (
                f"legacy candidate disappeared for {basename}"
            )
        else:
            expected_start = int(round(float(old["blow_start_sec"]) * SAMPLE_RATE))
            expected_end = int(round(float(old["blow_end_sec"]) * SAMPLE_RATE))
            assert legacy.start_sample == expected_start, (
                f"legacy start changed for {basename}: "
                f"{legacy.start_sample} != {expected_start}"
            )
            assert legacy.end_sample == expected_end, (
                f"legacy end changed for {basename}: "
                f"{legacy.end_sample} != {expected_end}"
            )
        legacy_flag = _classify_candidate(
            legacy,
            args.review_voiced_threshold,
            args.no_blow_voiced_threshold,
        )
        assert legacy_flag == str(old["auto_flag"])

        expected_wav = Path(str(old["output_wav"]))
        legacy_wav_match = float("nan")
        regenerated_sha256 = ""
        if legacy is not None:
            check_wav = _write_event_wav(byte_check_dir, basename, audio, legacy)
            regenerated_sha256 = _sha256_path(check_wav)
        expected_sha256 = ""
        expected_hash_source = "none"
        legacy_wav_status = "legacy_no_candidate"
        if expected_wav.is_file():
            assert legacy is not None
            expected_sha256 = _sha256_path(expected_wav)
            expected_hash_source = "historical_wav"
        elif "legacy_wav_sha256" in task38.columns:
            manifest_hash = str(old["legacy_wav_sha256"]).strip().casefold()
            if manifest_hash and manifest_hash != "nan":
                expected_sha256 = manifest_hash
                expected_hash_source = "task38_snapshot_hash"
        if expected_sha256:
            assert legacy is not None
            legacy_wav_match = regenerated_sha256 == expected_sha256
            legacy_wav_checked += 1
            legacy_wav_matches += int(legacy_wav_match)
            assert legacy_wav_match, f"legacy WAV bytes changed for {basename}"
            legacy_wav_status = "matched" if legacy_wav_match else "mismatch"
        elif legacy is not None:
            legacy_wav_status = "historical_wav_unavailable"
        legacy_hash_records.append(
            {
                "basename": basename,
                "historical_wav_path": str(expected_wav),
                "historical_wav_available": expected_wav.is_file(),
                "expected_legacy_wav_sha256": expected_sha256,
                "expected_hash_source": expected_hash_source,
                "regenerated_legacy_wav_sha256": regenerated_sha256,
                "sha256_match": legacy_wav_match,
                "status": legacy_wav_status,
            }
        )

        new, _, selection_source, fallback_reason = _detect_blow(
            audio,
            energy_gate_ratio=args.energy_gate_ratio,
            core_window_sec=args.core_window_sec,
            max_window_sec=args.max_window_sec,
            min_gate_frac=args.min_gate_frac,
            extend_score_frac=args.extend_score_frac,
            legacy_detector=False,
            selection_max_voiced_frac=args.selection_max_voiced_frac,
            selection_min_flatness=args.selection_min_flatness,
            selection_min_support_frac=args.selection_min_support_frac,
            selection_min_contiguous_sec=args.selection_min_contiguous_sec,
            selection_min_window_sec=args.selection_min_window_sec,
            selection_max_window_sec=args.selection_max_window_sec,
            selection_duration_cap_sec=args.selection_duration_cap_sec,
            selection_min_voiced_improvement=(
                args.selection_min_voiced_improvement
            ),
            selection_min_duration_gain_sec=args.selection_min_duration_gain_sec,
        )
        new_flag = _classify_candidate(
            new,
            args.review_voiced_threshold,
            args.no_blow_voiced_threshold,
            minimum_ok_duration_sec=args.selection_review_min_duration_sec,
        )
        old_start, old_end = _candidate_bounds(legacy)
        new_start, new_end = _candidate_bounds(new)
        human_start = (
            float(row.recut_start)
            if str(row.human_decision) == "recut"
            else float("nan")
        )
        human_end = (
            float(row.recut_end)
            if str(row.human_decision) == "recut"
            else float("nan")
        )
        old_midpoint = (old_start + old_end) / 2.0
        new_midpoint = (new_start + new_end) / 2.0
        records.append(
            {
                "basename": basename,
                "human_decision": str(row.human_decision),
                "old_auto_flag": legacy_flag,
                "new_auto_flag": new_flag,
                "new_selection_source": selection_source,
                "new_fallback_reason": fallback_reason,
                "old_start_sec": old_start,
                "old_end_sec": old_end,
                "new_start_sec": new_start,
                "new_end_sec": new_end,
                "human_start_sec": human_start,
                "human_end_sec": human_end,
                "old_human_iou": _interval_iou(
                    old_start, old_end, human_start, human_end
                ),
                "new_human_iou": _interval_iou(
                    new_start, new_end, human_start, human_end
                ),
                "old_midpoint_in_human": (
                    human_start <= old_midpoint <= human_end
                    if np.isfinite(human_start)
                    else float("nan")
                ),
                "new_midpoint_in_human": (
                    human_start <= new_midpoint <= human_end
                    if np.isfinite(human_start) and np.isfinite(new_midpoint)
                    else False if np.isfinite(human_start) else float("nan")
                ),
                "accept_old_new_iou": (
                    _interval_iou(old_start, old_end, new_start, new_end)
                    if str(row.human_decision) == "accept"
                    else float("nan")
                ),
                "accept_midpoint_shift_sec": (
                    abs(new_midpoint - old_midpoint)
                    if str(row.human_decision) == "accept"
                    and np.isfinite(new_midpoint)
                    else float("nan")
                ),
                "exclude_old_not_ok": (
                    legacy_flag != "ok"
                    if str(row.human_decision) == "exclude"
                    else float("nan")
                ),
                "exclude_new_not_ok": (
                    new_flag != "ok"
                    if str(row.human_decision) == "exclude"
                    else float("nan")
                ),
                "old_voiced_frac": (
                    legacy.voiced_frac if legacy is not None else float("nan")
                ),
                "new_voiced_frac": new.voiced_frac if new is not None else float("nan"),
                "old_duration_sec": (
                    legacy.duration_sec if legacy is not None else float("nan")
                ),
                "new_duration_sec": new.duration_sec if new is not None else float("nan"),
                "legacy_bounds_exact": True,
                "legacy_wav_sha_match": legacy_wav_match,
            }
        )

    input_manifest_path = out_dir / "validation_input_sha256.csv"
    pd.DataFrame.from_records(input_hash_records).to_csv(
        input_manifest_path, index=False, encoding="utf-8", lineterminator="\n"
    )
    legacy_manifest_path = out_dir / "legacy_wav_sha256_manifest.csv"
    pd.DataFrame.from_records(legacy_hash_records).to_csv(
        legacy_manifest_path,
        index=False,
        encoding="utf-8",
        na_rep="",
        lineterminator="\n",
    )
    assert byte_check_dir.parent == out_dir
    assert byte_check_dir.name.startswith("_legacy_byte_check_")
    validation = pd.DataFrame.from_records(records)
    assert len(validation) == 116
    assert validation["basename"].is_unique
    assert validation["legacy_bounds_exact"].all()
    assert legacy_wav_matches == legacy_wav_checked

    recut_rows = validation["human_decision"].eq("recut")
    accept_rows = validation["human_decision"].eq("accept")
    validation["old_human_agreement_score"] = np.select(
        [recut_rows, accept_rows],
        [validation["old_human_iou"].fillna(0.0), 1.0],
        default=validation["exclude_old_not_ok"].eq(True).astype(float),
    )
    validation["new_human_agreement_score"] = np.select(
        [recut_rows, accept_rows],
        [
            validation["new_human_iou"].fillna(0.0),
            validation["accept_old_new_iou"].fillna(0.0),
        ],
        default=validation["exclude_new_not_ok"].eq(True).astype(float),
    )

    recut = validation[validation["human_decision"].eq("recut")]
    accept = validation[validation["human_decision"].eq("accept")]
    exclude = validation[validation["human_decision"].eq("exclude")]
    old_iou = float(recut["old_human_iou"].fillna(0.0).mean())
    new_iou = float(recut["new_human_iou"].fillna(0.0).mean())
    old_midpoint_rate = float(recut["old_midpoint_in_human"].mean())
    new_midpoint_rate = float(recut["new_midpoint_in_human"].mean())
    old_overall_agreement = float(validation["old_human_agreement_score"].mean())
    new_overall_agreement = float(validation["new_human_agreement_score"].mean())
    assert new_iou >= old_iou + 0.05, (
        f"recut IoU improvement is not material: {old_iou:.3f} -> {new_iou:.3f}"
    )
    assert new_midpoint_rate > old_midpoint_rate, (
        "recut midpoint-inside rate did not improve"
    )
    assert new_overall_agreement > old_overall_agreement, (
        "116-case stratified human-agreement score did not improve"
    )

    table_path = out_dir / "detector_validation_116.csv"
    validation.to_csv(table_path, index=False, encoding="utf-8", na_rep="")
    for row in validation.itertuples(index=False):
        _plot_detector_validation(
            pd.Series(row._asdict()),
            audio_cache[str(row.basename)],
            plot_dir,
        )
    assert len(list(plot_dir.glob("*.png"))) == 116

    accept_iou = float(accept["accept_old_new_iou"].fillna(0.0).mean())
    accept_near = float(
        (accept["accept_midpoint_shift_sec"].fillna(np.inf) <= 0.25).mean()
    )
    old_exclude_not_ok = float(exclude["exclude_old_not_ok"].mean())
    new_exclude_not_ok = float(exclude["exclude_new_not_ok"].mean())
    source_counts = pd.crosstab(
        validation["human_decision"],
        validation["new_selection_source"],
    )
    source_counts_text = source_counts.to_string().replace("\n", "\n    ")
    reason_counts = validation["new_fallback_reason"].value_counts().sort_index()
    reason_counts_text = reason_counts.to_string().replace("\n", "\n    ")
    summary_lines = [
        "# Task-39 detector validation (116 human-reviewed recordings)",
        "",
        "This is segmentation validation only; no labels were changed and no "
        "full 960-recording re-run was performed.",
        "",
        f"New sustained-window parameters: max voiced="
        f"{args.selection_max_voiced_frac:.3f}, min flatness="
        f"{args.selection_min_flatness:.4f}, min support="
        f"{args.selection_min_support_frac:.3f}, min contiguous support="
        f"{args.selection_min_contiguous_sec:.3f} s, duration="
        f"{args.selection_min_window_sec:.2f}-"
        f"{args.selection_max_window_sec:.2f} s, duration reward cap="
        f"{args.selection_duration_cap_sec:.2f} s. A legacy cut is replaced "
        f"only when voiced fraction improves by at least "
        f"{args.selection_min_voiced_improvement:.3f} and duration increases "
        f"by at least {args.selection_min_duration_gain_sec:.2f} s.",
        "",
        "| Human group | Metric | Task-38 old | Task-39 new |",
        "|---|---|---:|---:|",
        f"| recut (n=52) | mean IoU with human bounds | {old_iou:.3f} | {new_iou:.3f} |",
        f"| recut (n=52) | midpoint inside human bounds | {old_midpoint_rate:.3f} | {new_midpoint_rate:.3f} |",
        f"| accept (n=43) | mean old/new cut IoU | 1.000 | {accept_iou:.3f} |",
        f"| accept (n=43) | midpoint shift <=0.25 s | 1.000 | {accept_near:.3f} |",
        f"| exclude (n=21) | no_blow or review | {old_exclude_not_ok:.3f} | {new_exclude_not_ok:.3f} |",
        f"| all 116 | stratified human-agreement score | {old_overall_agreement:.3f} | {new_overall_agreement:.3f} |",
        "",
        f"Legacy bounds exact: 116/116; canonical Task-38 WAV SHA reference matches: "
        f"{legacy_wav_matches}/{legacy_wav_checked}.",
        "",
        "Selection source by human group:",
        "",
        "```text",
        f"    {source_counts_text}",
        "```",
        "",
        "Selection/fallback reason counts:",
        "",
        "```text",
        f"    {reason_counts_text}",
        "```",
        "",
        "The all-case score is transparent and casewise: recut=IoU with human "
        "bounds, accept=IoU with the accepted Task-38 cut, exclude=1 for "
        "no_blow/review and 0 for ok. Recut-bound metrics remain the primary "
        "gate; accept/exclude trade-offs must not be hidden.",
    ]
    summary_path = out_dir / "detector_validation_summary.md"
    summary_path.write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
    html_path = _write_validation_review_html(validation, out_dir)
    command = subprocess.list2cmdline(
        [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]]
    )
    provenance_path = out_dir / "validation_provenance.md"
    provenance_lines = [
        "# TASK-039 validation provenance",
        "",
        f"- Working directory: `{Path.cwd().resolve()}`",
        f"- Exact command: `{command}`",
        f"- Human CSV: `{human_path}`",
        f"- Human CSV SHA-256: `{_sha256_path(human_path)}`",
        f"- Task-38 report input: `{task38_path}`",
        f"- Task-38 report input SHA-256: `{_sha256_path(task38_path)}`",
        f"- Preserved Task-38 snapshot: `{task38_snapshot}`",
        f"- Preserved snapshot SHA-256: `{_sha256_path(task38_snapshot)}`",
        f"- NUMBA_CACHE_DIR: `{os.environ.get('NUMBA_CACHE_DIR', '')}`",
        f"- MPLCONFIGDIR: `{os.environ.get('MPLCONFIGDIR', '')}`",
        f"- Legacy WAV reference hashes checked/matched: `{legacy_wav_checked}/{legacy_wav_matches}`",
        "- Full 960-recording rerun: `not executed`",
        "",
        "The input, legacy-WAV, and artifact manifests are local PHI-bearing "
        "evidence and must not be committed or published.",
    ]
    provenance_path.write_text(
        "\n".join(provenance_lines) + "\n", encoding="utf-8", newline="\n"
    )
    print("\n".join(summary_lines))
    print(f"Validation table: {table_path}")
    print(f"Overlay plots: {plot_dir} (116)")
    print(f"Validation review HTML: {html_path}")
    print(f"Input manifest: {input_manifest_path}")
    print(f"Legacy WAV manifest: {legacy_manifest_path}")
    print(f"Provenance: {provenance_path}")


def _run_detector_validation(args: argparse.Namespace) -> None:
    out_dir = Path(args.validation_out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="_legacy_byte_check_", dir=out_dir
    ) as byte_check_name:
        byte_check_dir = Path(byte_check_name)
        assert byte_check_dir.parent == out_dir
        assert byte_check_dir.name.startswith("_legacy_byte_check_")
        _run_detector_validation_impl(args, byte_check_dir)
    assert not byte_check_dir.exists()
    artifact_manifest_path = _write_artifact_sha256_manifest(out_dir)
    print(f"Artifact manifest: {artifact_manifest_path}")


def main() -> None:
    args = _parse_args()
    if args.validation_human_csv:
        _run_detector_validation(args)
        return
    include_basenames = {
        item.strip()
        for item in args.include_basenames.split(",")
        if item.strip()
    } or None
    csv_path = Path(args.csv_path).resolve()
    old_event_dir = Path(args.old_event_dir).resolve()
    report_path = Path(args.report_path).resolve()
    out_dir = Path(args.out_dir).resolve()
    report_out = (
        Path(args.report_out).resolve()
        if args.report_out
        else out_dir / "seg_qc_report.csv"
    )
    decision_out = (
        Path(args.decision_out).resolve()
        if args.decision_out
        else out_dir / "seg_decision_manifest.csv"
    )

    labeled = _load_labeled_rows(
        csv_path,
        include_basenames,
        expected_count=args.expected_count,
    )
    original_index, alternatives = _index_audio(_parse_orig_dirs(args.orig_dirs))
    m4a_needs_ffmpeg = _prepare_m4a_sources(
        original_index,
        out_dir / "_source_cache_m4a",
    )
    old_event_index = _index_single_dir(old_event_dir)
    old_bounds = _load_old_bounds(report_path)
    results, audio_cache, old_audio_cache = _process_recordings(
        labeled,
        original_index,
        alternatives,
        m4a_needs_ffmpeg,
        old_event_index,
        old_bounds,
        args,
    )
    assert len(results) == len(labeled)
    assert set(results["auto_flag"]).issubset({"ok", "review", "no_blow"})

    no_blow_rows = results[results["auto_flag"].eq("no_blow")]
    assert no_blow_rows["output_wav"].eq("").all(), (
        "no_blow rows must never silently receive a speech segment WAV"
    )
    assert all(
        not (out_dir / f"{basename}.wav").exists()
        for basename in no_blow_rows["basename"]
    )

    _write_reports(results, report_out, decision_out)
    plot_rows = _select_plot_rows(
        results,
        ok_plot_sample=args.ok_plot_sample,
        plot_seed=args.plot_seed,
    )
    for row in plot_rows.itertuples(index=False):
        _plot_review(
            pd.Series(row._asdict()),
            audio_cache.get(str(row.basename)),
            old_audio_cache.get(str(row.basename)),
            out_dir / "plots",
        )
    expected_plot_count = len(plot_rows)
    actual_plot_count = len(list((out_dir / "plots").glob("*.png")))
    assert actual_plot_count >= expected_plot_count

    _print_summary(results, report_out, decision_out)
    print(f"Review plots written: {expected_plot_count}")


if __name__ == "__main__":
    main()
