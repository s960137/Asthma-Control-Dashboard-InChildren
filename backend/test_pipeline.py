# -*- coding: utf-8 -*-
"""Check that the dashboard reproduces the thesis pipeline.

1. Model input (mel, 128 frames, hf ratio, z) vs values produced by train_b9_stft on the same event WAVs.
2. Layer 1 segment and Layer 2 metrics vs the thesis reports, on raw recordings.
Data come from the de-identified copies; nothing here is written back.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import pipeline

HERE = Path(__file__).resolve().parent
DATA = Path("C:/Asthma_Thesis_Handoff_20261030/03_程式與資料")


def check_model_input():
    ref = json.loads((HERE / "ref_preproc.json").read_text(encoding="utf-8"))
    worst = {"spec": 0.0, "hf": 0.0, "z": 0.0}
    for name, r in ref.items():
        wav = pipeline.read_wav(Path("C:/Asthma_Model_Tuning_20261030") / r["path"])
        out = pipeline.model_input_from_wav(wav)
        worst["spec"] = max(worst["spec"], float(np.abs(out["spec"].numpy() - np.array(r["spec"])).max()))
        worst["hf"] = max(worst["hf"], abs(out["hf_ratio"] - r["hf"]))
        worst["z"] = max(worst["z"], abs(out["hf_z"] - r["z"]))
    print("model input, max abs diff over", len(ref), "files:", {k: f"{v:.2e}" for k, v in worst.items()})
    assert worst["spec"] < 1e-3 and worst["hf"] < 1e-6 and worst["z"] < 1e-5


def check_layers(n=5):
    seg = pd.read_csv(DATA / "audios_event_new_0811/seg_qc_report.csv")
    rep = pd.read_csv(DATA / "audio_preprocess_report_new_full.csv")
    rep["b"] = rep.filename.str.replace(r"\.\w+$", "", regex=True)
    seg = seg[seg.flag == "ok"].merge(rep, left_on="basename", right_on="b").head(n)
    for _, row in seg.iterrows():
        data = (DATA / "audios_new_0811" / f"{row.basename}.mp3").read_bytes()
        audio = pipeline.load_audio(data)
        l1, l2 = pipeline.run_layer1(audio), pipeline.run_layer2(audio)
        d_start = abs(l1["segment"]["start"] - row.blow_start_sec)
        d_dur = abs(l1["segment"]["duration"] - row.blow_dur_sec)
        print(f"L1 start/dur diff {d_start:.3f}/{d_dur:.3f} s | L2 dur {l2['duration']:.3f} vs {row.best_event_duration_sec:.3f}, "
              f"SNR {l2['snr']:.2f} vs {row.snr_estimate_db:.2f}, pad {l2['zero_padding_ratio']:.3f} vs {row.zero_padding_ratio:.3f}")
        assert d_start < 0.02 and d_dur < 0.02
        assert abs(l2["snr"] - row.snr_estimate_db) < 0.05 and abs(l2["duration"] - row.best_event_duration_sec) < 0.01


if __name__ == "__main__":
    check_model_input()
    check_layers()
    print("all checks passed")
    sys.exit(0)
