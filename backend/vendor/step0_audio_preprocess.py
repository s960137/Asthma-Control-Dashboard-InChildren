# step0_audio_preprocess.py —— 自動化呼吸音裁剪管線 (Strategy A: best_event)
# -*- coding: utf-8 -*-
"""
============================================================================
  音訊預處理管線：Strategy A — 擷取單一最強吹氣事件
============================================================================

【目的】
  針對兒童用力吹氣 (Forced Expiratory Blow) 錄音，自動偵測並擷取能量最高的
  單一吹氣事件，移除前後靜音與雜訊，產出固定長度的乾淨音訊。

【臨床對齊】
  臨床 PEF 測量標準：連續吹 3 次取最佳值。
  此腳本等效於：從錄音中自動挑選「最用力的那一口氣」。

【處理流程】
  1. 載入原始 MP3 → 重採樣至 16kHz 單聲道
  2. 計算短時 RMS 能量包絡 (frame-level)
  3. 自適應門檻 VAD：以該音訊自身的能量分佈計算動態門檻
  4. 偵測所有超過門檻的連續能量區段 (候選事件)
  5. 過濾掉過短的事件 (< MIN_EVENT_SEC)
  6. 合併間距過近的相鄰事件 (< MERGE_GAP_SEC)
  7. 從所有候選事件中，選出「平均 RMS 能量最高」的那一個
  8. 對該事件加上前後 Padding (保留吐氣起始/衰減過渡)
  9. 以事件中心為基準，擷取固定長度 OUTPUT_DURATION_SEC 的窗口
  10. 不足則兩端零填充，超出則對稱截斷
  11. 儲存為 16-bit PCM WAV

【輸出】
  - audios_cleaned/best_event/*.wav  — 裁剪後的乾淨音訊
  - audio_preprocess_report.csv      — 每筆音訊的偵測結果與品質指標

【使用方式】
  python step0_audio_preprocess.py
  python step0_audio_preprocess.py --output-duration 2.0  # 自訂輸出長度
  python step0_audio_preprocess.py --dry-run               # 僅分析不寫入

============================================================================
"""

import argparse
import csv
import os
import sys
import warnings

warnings.filterwarnings("ignore")

import librosa
import numpy as np
import soundfile as sf


# ============================================================================
# 全域參數（可透過命令列覆蓋）
# ============================================================================

# 音訊載入參數
SAMPLE_RATE = 16000           # 重採樣率 (Hz)

# RMS 能量計算參數
RMS_FRAME_LENGTH = 1024       # RMS 計算的視窗大小 (samples)
                              # = 1024 / 16000 = 64ms per frame
RMS_HOP_LENGTH = 512          # RMS 計算的跳躍步長 (samples)
                              # = 512 / 16000 = 32ms per hop
                              # 每個 frame 重疊 50%

# 自適應 VAD 門檻參數
NOISE_PERCENTILE = 25         # 底部 25% 的 RMS 幀視為「底噪」
THRESHOLD_OFFSET_DB = 12.0    # 門檻 = 底噪均值 + 此偏移量 (dB)
                              # 12dB ≈ 能量為底噪的 4 倍
                              # 太低 → 會誤觸發背景雜訊
                              # 太高 → 可能漏掉較弱的吹氣

# 事件偵測與過濾參數
MIN_EVENT_SEC = 0.20          # 最短有效事件長度 (秒)
                              # 用力吹氣通常 >= 0.3s
                              # 設 0.2s 留一些餘裕
                              # < 0.2s 的脈衝通常是嘴唇碰撞或雜訊
MERGE_GAP_SEC = 0.10          # 兩個相鄰事件間距 <= 此值則合併 (秒)
                              # 避免同一次吹氣被中間短暫的氣流斷裂拆成碎片

# 事件擷取 Padding
PAD_BEFORE_SEC = 0.10         # 事件起始前方加上的緩衝 (秒)
                              # 保留吹氣啟動的過渡音段
PAD_AFTER_SEC = 0.20          # 事件結束後方加上的緩衝 (秒)
                              # 保留氣流衰減的尾段（含肺功能資訊）
                              # 後方 padding 比前方大，因為衰減尾端更重要

# 輸出參數
OUTPUT_DURATION_SEC = 1.5     # 固定輸出長度 (秒)
                              # 強制吐氣通常在 0.5~1.5s 內完成
                              # 設 1.5s 確保完整覆蓋
OUTPUT_SUBTYPE = "PCM_16"     # WAV 位元深度 (16-bit PCM)
DEFAULT_ALIGNMENT = "center"  # center: 事件置中；onset: 優先保留事件起始


# ============================================================================
# 核心函式
# ============================================================================

def compute_rms_envelope(y, frame_length=RMS_FRAME_LENGTH, hop_length=RMS_HOP_LENGTH):
    """
    計算音訊的逐幀 RMS 能量包絡。

    參數:
      y            : np.ndarray, 音訊波形 (1D, float32, 幅度範圍 [-1, 1])
      frame_length : int, 每一幀的取樣點數
      hop_length   : int, 幀間跳躍的取樣點數

    回傳:
      rms_linear : np.ndarray, shape=(n_frames,), 線性尺度 RMS 值
      rms_db     : np.ndarray, shape=(n_frames,), dB 尺度 RMS 值
                   以該音訊的最大 RMS 為 0dB 參考
      times      : np.ndarray, shape=(n_frames,), 每一幀的時間戳 (秒)
    """
    # librosa.feature.rms 回傳 shape=(1, n_frames)，取 [0] 展平
    rms_linear = librosa.feature.rms(
        y=y, frame_length=frame_length, hop_length=hop_length
    )[0]

    # 轉為 dB，以該音訊自身最大 RMS 為 0dB 參考
    # 加入 amin=1e-10 避免 log(0)
    rms_db = librosa.amplitude_to_db(rms_linear, ref=np.max, amin=1e-10)

    # 計算每一幀對應的時間戳
    times = librosa.frames_to_time(
        np.arange(len(rms_linear)), sr=SAMPLE_RATE, hop_length=hop_length
    )

    return rms_linear, rms_db, times


def compute_adaptive_threshold(rms_db, noise_percentile=NOISE_PERCENTILE,
                               offset_db=THRESHOLD_OFFSET_DB):
    """
    計算自適應 VAD 門檻。

    邏輯:
      1. 取所有 RMS(dB) 中最低的 noise_percentile% 的幀
      2. 計算這些「底噪幀」的平均能量 (dB)
      3. 門檻 = 底噪均值 + offset_db

    為什麼用自適應而非固定門檻:
      不同病患、不同錄音環境的背景噪聲水平差異極大。
      固定 -30dB 門檻在安靜環境下會過度擷取，在嘈雜環境下會漏掉事件。
      自適應門檻能自動適應每段音訊的底噪水平。

    參數:
      rms_db           : np.ndarray, dB 尺度的 RMS 包絡
      noise_percentile : float, 底噪百分位 (0-100)
      offset_db        : float, 門檻偏移量 (dB)

    回傳:
      threshold_db : float, 計算出的門檻值 (dB)
    """
    noise_level = np.percentile(rms_db, noise_percentile)
    threshold_db = noise_level + offset_db
    return threshold_db


def detect_events(rms_db, times, threshold_db, min_event_sec=MIN_EVENT_SEC):
    """
    基於 RMS 能量門檻偵測連續的活動區段 (候選呼吸事件)。

    邏輯:
      1. 逐幀判斷 rms_db[i] > threshold_db → active
      2. 將連續 active 的幀群組成一個「候選事件」
      3. 過濾掉持續時間 < min_event_sec 的事件

    參數:
      rms_db        : np.ndarray, dB 尺度 RMS 包絡
      times         : np.ndarray, 每幀時間戳 (秒)
      threshold_db  : float, VAD 門檻 (dB)
      min_event_sec : float, 最短事件長度 (秒)

    回傳:
      events : list of dict, 每個事件包含:
        - 'start_sec'    : float, 事件起始時間 (秒)
        - 'end_sec'      : float, 事件結束時間 (秒)
        - 'duration_sec' : float, 事件持續時間 (秒)
        - 'start_frame'  : int,   起始幀索引
        - 'end_frame'    : int,   結束幀索引 (exclusive)
    """
    active = rms_db > threshold_db
    events = []
    in_event = False
    start_frame = 0

    for i in range(len(active)):
        if active[i] and not in_event:
            # 進入新事件
            in_event = True
            start_frame = i
        elif not active[i] and in_event:
            # 事件結束
            in_event = False
            start_sec = times[start_frame]
            end_sec = times[i]  # i 是第一個不活躍的幀
            duration = end_sec - start_sec
            if duration >= min_event_sec:
                events.append({
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                    "duration_sec": duration,
                    "start_frame": start_frame,
                    "end_frame": i,
                })

    # 處理音訊結尾仍在事件中的情況
    if in_event:
        start_sec = times[start_frame]
        end_sec = times[-1] + (times[1] - times[0]) if len(times) > 1 else times[-1]
        duration = end_sec - start_sec
        if duration >= min_event_sec:
            events.append({
                "start_sec": start_sec,
                "end_sec": end_sec,
                "duration_sec": duration,
                "start_frame": start_frame,
                "end_frame": len(active),
            })

    return events


def merge_close_events(events, merge_gap_sec=MERGE_GAP_SEC):
    """
    合併間距過近的相鄰事件。

    邏輯:
      遍歷已排序的事件列表，若前一事件的結束與下一事件的開始
      間距 <= merge_gap_sec，則將兩者合併為一個事件。

    為什麼需要合併:
      同一次吹氣過程中，氣流可能因為嘴唇微調或換氣動作產生
      短暫的能量低谷，導致一次完整的吹氣被拆成 2~3 個碎片。
      合併可以還原完整的吹氣事件。

    參數:
      events        : list of dict, 候選事件列表 (假設已按時間排序)
      merge_gap_sec : float, 最大合併間距 (秒)

    回傳:
      merged : list of dict, 合併後的事件列表
    """
    if len(events) <= 1:
        return events

    merged = [events[0].copy()]

    for evt in events[1:]:
        prev = merged[-1]
        gap = evt["start_sec"] - prev["end_sec"]

        if gap <= merge_gap_sec:
            # 合併：延展前一事件的結束時間
            prev["end_sec"] = evt["end_sec"]
            prev["end_frame"] = evt["end_frame"]
            prev["duration_sec"] = prev["end_sec"] - prev["start_sec"]
        else:
            merged.append(evt.copy())

    return merged


def select_best_event(events, rms_linear):
    """
    從候選事件中選出「平均功率 (Average Power)」最高的那一個。

    為什麼用「平均功率」:
      峰值能量容易被單一突發雜訊干擾。
      平均功率 (RMS**2 的均值) 反映整段吹氣的持續氣流總強度，更能代表 PEF。

    參數:
      events     : list of dict, 候選事件列表
      rms_linear : np.ndarray, 線性尺度 RMS 包絡

    回傳:
      best : dict or None, 功率最高的事件
      best_power : float, 該事件的平均功率 (線性)
    """
    if not events:
        return None, 0.0

    best = None
    best_power = -1.0

    for evt in events:
        # 防禦性 Clip
        start_f = int(np.clip(evt["start_frame"], 0, len(rms_linear)))
        end_f = int(np.clip(evt["end_frame"], 0, len(rms_linear)))
        
        if start_f >= end_f:
            continue
            
        # 計算該事件範圍內的平均功率 (平均 RMS^2)
        avg_power = np.mean(rms_linear[start_f:end_f] ** 2)
        if avg_power > best_power:
            best_power = avg_power
            best = evt

    return best, best_power


def extract_event_audio(y, event, sr=SAMPLE_RATE,
                        pad_before=PAD_BEFORE_SEC, pad_after=PAD_AFTER_SEC,
                        output_duration=OUTPUT_DURATION_SEC,
                        alignment=DEFAULT_ALIGNMENT, return_metadata=False):
    """
    從原始波形中擷取指定事件的音訊片段，並對齊至固定長度。

    處理流程與時間對齊設計 (Alignment Design):
      1. 計算事件的理論起止取樣點（含 Padding）。
      2. 使用 np.clip 限制在合法音訊長度內，避免越界或負索引。
      3. 若事件完全落在合法範圍外，回傳全靜音。
      4. 支援置中對齊或 onset 對齊，以便比較完整尾端與吹氣 attack 的資訊量。

    參數:
      y               : np.ndarray, 原始完整波形
      event           : dict, 事件資訊 (含 start_sec, end_sec)
      sr              : int, 取樣率
      pad_before      : float, 事件前方 padding (秒)
      pad_after       : float, 事件後方 padding (秒)
      output_duration : float, 固定輸出長度 (秒)
      alignment       : str, "center" 或 "onset"
      return_metadata : bool, 是否同時回傳來源窗口與裁剪品質

    回傳:
      segment : np.ndarray, 固定長度的音訊片段
      metadata: dict, return_metadata=True 時回傳
    """
    if alignment not in {"center", "onset"}:
        raise ValueError(f"Unsupported alignment: {alignment}")

    total_samples = len(y)
    output_samples = int(output_duration * sr)
    if output_samples <= 0:
        raise ValueError("output_duration must produce at least one sample")

    # Step 1: 計算含 Padding 的事件起止取樣點
    requested_start = int((event["start_sec"] - pad_before) * sr)
    requested_end = int((event["end_sec"] + pad_after) * sr)
    event_start = int(event["start_sec"] * sr)
    event_end = int(event["end_sec"] * sr)

    # Step 2: Clip 至合法範圍，防禦負索引與越界
    clipped_start = int(np.clip(requested_start, 0, total_samples))
    clipped_end = int(np.clip(requested_end, 0, total_samples))
    segment = np.zeros(output_samples, dtype=np.float32)
    source_start = clipped_start
    source_end = clipped_start

    if clipped_end > clipped_start and alignment == "onset":
        # 固定從事件 onset 前方開始；越過檔案開頭的區間維持為靜音。
        source_start = int(np.clip(requested_start, 0, total_samples))
        source_end = int(np.clip(requested_start + output_samples, 0, total_samples))
        paste_start = max(0, -requested_start)
        copied = min(source_end - source_start, output_samples - paste_start)
        if copied > 0:
            segment[paste_start: paste_start + copied] = y[
                source_start: source_start + copied]
            source_end = source_start + copied
    elif clipped_end > clipped_start:
        event_audio = y[clipped_start:clipped_end]
        event_len = len(event_audio)
        if event_len >= output_samples:
            start = (event_len - output_samples) // 2
            source_start = clipped_start + start
            source_end = source_start + output_samples
            segment = event_audio[start:start + output_samples].astype(
                np.float32, copy=False)
        else:
            paste_start = (output_samples - event_len) // 2
            source_start = clipped_start
            source_end = clipped_end
            segment[paste_start: paste_start + event_len] = event_audio

    copied_samples = max(0, source_end - source_start)
    metadata = {
        "alignment": alignment,
        "source_start_sec": source_start / sr,
        "source_end_sec": source_end / sr,
        "source_duration_sec": copied_samples / sr,
        "event_truncated": bool(source_start > event_start or source_end < event_end),
        "zero_padding_ratio": max(0.0, 1.0 - copied_samples / output_samples),
    }
    if return_metadata:
        return segment, metadata
    return segment


def estimate_snr(rms_db, threshold_db):
    """
    估計信噪比 (SNR)。

    計算方式:
      SNR = 超過門檻的幀的平均能量(dB) - 低於門檻的幀的平均能量(dB)

    參數:
      rms_db       : np.ndarray, dB 尺度 RMS 包絡
      threshold_db : float, VAD 門檻 (dB)

    回傳:
      snr : float, 估計的 SNR (dB)
    """
    signal_frames = rms_db[rms_db > threshold_db]
    noise_frames = rms_db[rms_db <= threshold_db]
    if len(signal_frames) == 0 or len(noise_frames) == 0:
        return 0.0
    return float(np.mean(signal_frames) - np.mean(noise_frames))


# ============================================================================
# 主程式
# ============================================================================

def process_single_file(filepath, output_dir, dry_run=False,
                        output_duration=OUTPUT_DURATION_SEC,
                        alignment=DEFAULT_ALIGNMENT):
    """
    處理單一音訊檔案的完整管線。

    參數:
      filepath        : str, 輸入音訊檔案的絕對路徑
      output_dir      : str, 輸出目錄路徑
      dry_run         : bool, 若 True 則僅分析不寫入
      output_duration : float, 固定輸出長度 (秒)
      alignment       : str, 裁剪對齊策略 ("center" 或 "onset")

    回傳:
      result : dict, 該檔案的處理結果與品質指標
    """
    filename = os.path.basename(filepath)
    base_name = os.path.splitext(filename)[0]

    result = {
        "filename": filename,
        "status": "error",
        "original_duration_sec": 0.0,
        "n_candidates_raw": 0,
        "n_candidates_merged": 0,
        "threshold_db": 0.0,
        "best_event_start_sec": 0.0,
        "best_event_end_sec": 0.0,
        "best_event_duration_sec": 0.0,
        "best_event_avg_power_db": 0.0,
        "snr_estimate_db": 0.0,
        "output_duration_sec": output_duration,
        "alignment": alignment,
        "source_start_sec": 0.0,
        "source_end_sec": 0.0,
        "source_duration_sec": 0.0,
        "event_truncated": False,
        "zero_padding_ratio": 1.0,
        "output_file": "",
    }

    try:
        # ---- Step 1: 載入音訊 ----
        y, _ = librosa.load(filepath, sr=SAMPLE_RATE, mono=True)
        original_duration = len(y) / SAMPLE_RATE
        result["original_duration_sec"] = round(original_duration, 4)

        if len(y) == 0:
            result["status"] = "empty_audio"
            return result

        # ---- Step 2: 計算 RMS 能量包絡 ----
        rms_linear, rms_db, times = compute_rms_envelope(y)

        if len(rms_db) == 0:
            result["status"] = "no_rms_frames"
            return result

        # ---- Step 3: 計算自適應門檻 ----
        threshold_db = compute_adaptive_threshold(rms_db)
        result["threshold_db"] = round(threshold_db, 2)

        # ---- Step 4: 偵測候選事件 ----
        events_raw = detect_events(rms_db, times, threshold_db)
        result["n_candidates_raw"] = len(events_raw)

        # ---- Step 5: 合併相鄰事件 ----
        events_merged = merge_close_events(events_raw)
        result["n_candidates_merged"] = len(events_merged)

        # ---- Step 6: 選出最強事件 ----
        best_event, best_power = select_best_event(events_merged, rms_linear)

        if best_event is None:
            # 未偵測到任何有效事件
            result["status"] = "no_event_detected"

            if not dry_run:
                # 回退策略：取整段音訊的中心 output_duration 秒
                # (仍然產出檔案，但在報告中標記為 no_event)
                output_samples = int(output_duration * SAMPLE_RATE)
                if len(y) >= output_samples:
                    center = len(y) // 2
                    half = output_samples // 2
                    segment = y[center - half: center - half + output_samples]
                else:
                    segment = np.zeros(output_samples, dtype=np.float32)
                    paste_start = (output_samples - len(y)) // 2
                    segment[paste_start: paste_start + len(y)] = y

                out_path = os.path.join(output_dir, f"{base_name}.wav")
                sf.write(out_path, segment, SAMPLE_RATE, subtype=OUTPUT_SUBTYPE)
                result["output_file"] = out_path

            return result

        # 記錄最佳事件資訊
        result["best_event_start_sec"] = round(best_event["start_sec"], 4)
        result["best_event_end_sec"] = round(best_event["end_sec"], 4)
        result["best_event_duration_sec"] = round(best_event["duration_sec"], 4)
        result["best_event_avg_power_db"] = round(
            float(librosa.power_to_db(np.array([best_power]), ref=1.0)[0]), 2
        )

        # ---- Step 7: SNR 估計 ----
        snr = estimate_snr(rms_db, threshold_db)
        result["snr_estimate_db"] = round(snr, 2)

        # ---- Step 8: 擷取事件音訊 ----
        segment, extraction = extract_event_audio(
            y, best_event, output_duration=output_duration,
            alignment=alignment, return_metadata=True)
        result["source_start_sec"] = round(extraction["source_start_sec"], 4)
        result["source_end_sec"] = round(extraction["source_end_sec"], 4)
        result["source_duration_sec"] = round(extraction["source_duration_sec"], 4)
        result["event_truncated"] = extraction["event_truncated"]
        result["zero_padding_ratio"] = round(extraction["zero_padding_ratio"], 4)

        # ---- Step 9: 寫入檔案 ----
        if not dry_run:
            out_path = os.path.join(output_dir, f"{base_name}.wav")
            sf.write(out_path, segment, SAMPLE_RATE, subtype=OUTPUT_SUBTYPE)
            result["output_file"] = out_path

        result["status"] = "success"

    except Exception as e:
        result["status"] = f"error: {str(e)}"

    return result


def main():
    # ---- 解析命令列參數 ----
    parser = argparse.ArgumentParser(
        description="Strategy A: Extract best (strongest) forced exhale event from each audio"
    )
    parser.add_argument("--audio-dir", default="audios",
                        help="Input audio directory (default: audios)")
    parser.add_argument("--output-dir", default="audios_cleaned/best_event",
                        help="Output directory for cleaned audio (default: audios_cleaned/best_event)")
    parser.add_argument("--report-path", default="audio_preprocess_report.csv",
                        help="Path for CSV quality report (default: audio_preprocess_report.csv)")
    parser.add_argument("--output-duration", type=float, default=OUTPUT_DURATION_SEC,
                        help=f"Fixed output duration in seconds (default: {OUTPUT_DURATION_SEC})")
    parser.add_argument("--alignment", choices=("center", "onset"),
                        default=DEFAULT_ALIGNMENT,
                        help="Fixed-window alignment strategy (default: center)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Analyze only, do not write output files")
    args = parser.parse_args()

    audio_dir = args.audio_dir
    output_dir = args.output_dir
    report_path = args.report_path
    output_duration = args.output_duration
    alignment = args.alignment
    dry_run = args.dry_run

    # ---- 檢查輸入目錄 ----
    if not os.path.isdir(audio_dir):
        print(f"ERROR: Audio directory not found: {audio_dir}")
        sys.exit(1)

    # ---- 收集音訊檔案 ----
    audio_files = sorted([
        f for f in os.listdir(audio_dir)
        if f.lower().endswith((".mp3", ".wav", ".flac", ".ogg"))
    ])

    if not audio_files:
        print(f"ERROR: No audio files found in {audio_dir}")
        sys.exit(1)

    print("=" * 70)
    print("  Strategy A: Best Event Extraction Pipeline")
    print("=" * 70)
    print(f"  Input directory  : {os.path.abspath(audio_dir)}")
    print(f"  Output directory : {os.path.abspath(output_dir)}")
    print(f"  Report path      : {os.path.abspath(report_path)}")
    print(f"  Total files      : {len(audio_files)}")
    print(f"  Output duration  : {output_duration}s")
    print(f"  Alignment        : {alignment}")
    print(f"  Dry run          : {dry_run}")
    print(f"  Sample rate      : {SAMPLE_RATE} Hz")
    print(f"  RMS frame/hop    : {RMS_FRAME_LENGTH}/{RMS_HOP_LENGTH} samples")
    print(f"  Noise percentile : {NOISE_PERCENTILE}%")
    print(f"  Threshold offset : {THRESHOLD_OFFSET_DB} dB")
    print(f"  Min event length : {MIN_EVENT_SEC}s")
    print(f"  Merge gap        : {MERGE_GAP_SEC}s")
    print(f"  Padding before   : {PAD_BEFORE_SEC}s")
    print(f"  Padding after    : {PAD_AFTER_SEC}s")
    print("=" * 70)

    # ---- 建立輸出目錄 ----
    if not dry_run:
        os.makedirs(output_dir, exist_ok=True)

    # ---- 逐檔處理 ----
    results = []
    status_counts = {}

    for i, fname in enumerate(audio_files):
        fpath = os.path.join(audio_dir, fname)
        result = process_single_file(
            fpath, output_dir, dry_run, output_duration, alignment)
        results.append(result)

        # 更新狀態統計
        status = result["status"]
        # 將 error: xxx 統一歸類為 error
        status_key = "error" if status.startswith("error") else status
        status_counts[status_key] = status_counts.get(status_key, 0) + 1

        # 進度輸出 (每 100 筆 或 最後一筆)
        if (i + 1) % 100 == 0 or (i + 1) == len(audio_files):
            print(f"  [{i+1:4d}/{len(audio_files)}] "
                  f"Success={status_counts.get('success', 0)} | "
                  f"NoEvent={status_counts.get('no_event_detected', 0)} | "
                  f"Error={status_counts.get('error', 0)}")

    # ---- 寫入品質報告 CSV ----
    csv_fields = [
        "filename", "status", "original_duration_sec",
        "n_candidates_raw", "n_candidates_merged",
        "threshold_db",
        "best_event_start_sec", "best_event_end_sec", "best_event_duration_sec",
        "best_event_avg_power_db", "snr_estimate_db",
        "output_duration_sec", "alignment",
        "source_start_sec", "source_end_sec", "source_duration_sec",
        "event_truncated", "zero_padding_ratio", "output_file",
    ]

    with open(report_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields)
        writer.writeheader()
        writer.writerows(results)

    # ---- 統計總結 ----
    print("\n" + "=" * 70)
    print("  Processing Summary")
    print("=" * 70)
    for status, count in sorted(status_counts.items()):
        pct = count / len(results) * 100
        print(f"  {status:25s}: {count:5d} ({pct:5.1f}%)")
    print(f"  {'TOTAL':25s}: {len(results):5d}")

    # 成功處理的統計
    success_results = [r for r in results if r["status"] == "success"]
    if success_results:
        durations = [r["best_event_duration_sec"] for r in success_results]
        snrs = [r["snr_estimate_db"] for r in success_results]
        powers = [r["best_event_avg_power_db"] for r in success_results]
        truncated = [r["event_truncated"] for r in success_results]
        zero_padding = [r["zero_padding_ratio"] for r in success_results]

        print(f"\n  --- Best Event Statistics (N={len(success_results)}) ---")
        print(f"  Event duration  : min={min(durations):.3f}s  "
              f"median={np.median(durations):.3f}s  max={max(durations):.3f}s")
        print(f"  SNR estimate    : min={min(snrs):.1f}dB  "
              f"median={np.median(snrs):.1f}dB  max={max(snrs):.1f}dB")
        print(f"  Avg power (dB)  : min={min(powers):.1f}  "
              f"median={np.median(powers):.1f}  max={max(powers):.1f}")
        print(f"  Truncated event : {sum(truncated):d}/{len(truncated):d} "
              f"({sum(truncated) / len(truncated) * 100:.1f}%)")
        print(f"  Zero padding    : median={np.median(zero_padding):.3f}")

    print(f"\n  Report saved to: {os.path.abspath(report_path)}")
    if not dry_run:
        print(f"  Audio saved to : {os.path.abspath(output_dir)}")
    print("=" * 70)


if __name__ == "__main__":
    main()
