# -*- coding: utf-8 -*-
"""Multimodal model with the same layer names as train_b9_stft.B9STFTModel,
so the Colab ``best_model.pt`` state_dict loads with strict=True."""
from __future__ import annotations

import json
from pathlib import Path

import timm
import torch
import torch.nn as nn

CLASSES = ["控制良好", "部分控制", "控制不佳"]
MODELS_DIR = Path(__file__).resolve().parent.parent / "models"

# key -> (timm backbone, weight file, display name)
MODEL_SPECS = {
    "densenet201": ("densenet201", "mel_densenet201_hf.pt", "對數梅爾頻譜 × DenseNet201 多模態"),
    "efficientnet_b0": ("efficientnet_b0", "mel_efficientnet_b0_hf.pt", "對數梅爾頻譜 × EfficientNet-B0 多模態"),
}


class TabularMLP(nn.Module):
    def __init__(self, input_dim=1, hidden_dim=32, output_dim=64):
        super().__init__()
        self.mlp = nn.Sequential(
            nn.Linear(input_dim, hidden_dim), nn.LayerNorm(hidden_dim), nn.GELU(),
            nn.Dropout(0.2),
            nn.Linear(hidden_dim, output_dim), nn.LayerNorm(output_dim), nn.GELU())

    def forward(self, x):
        return self.mlp(x)


class MultimodalModel(nn.Module):
    def __init__(self, backbone: str, freq_bins: int = 64, tabular_dim: int = 1, num_classes: int = 3):
        super().__init__()
        self.cnn = timm.create_model(backbone, pretrained=False, in_chans=1, num_classes=0)
        self.cnn.eval()
        with torch.no_grad():
            cnn_dim = int(self.cnn(torch.zeros(2, 1, freq_bins, 128)).shape[1])
        self.cnn_dim = cnn_dim
        self.tabular_mlp = TabularMLP(input_dim=tabular_dim)
        fusion_dim = cnn_dim + 64
        self.classifier = nn.Sequential(
            nn.LayerNorm(fusion_dim), nn.Dropout(0.4),
            nn.Linear(fusion_dim, 256), nn.GELU(),
            nn.Dropout(0.2), nn.Linear(256, num_classes))

    def forward(self, spec, tabular):
        x = spec.transpose(1, 2).unsqueeze(1)          # [B, T, F] -> [B, 1, F, T]
        cnn_feat = self.cnn(x)
        tab_feat = self.tabular_mlp(tabular)
        return self.classifier(torch.cat([cnn_feat, tab_feat], dim=1))


class LoadedModel:
    def __init__(self, key: str):
        backbone, filename, name = MODEL_SPECS[key]
        self.key, self.name, self.path = key, name, MODELS_DIR / filename
        self.net = MultimodalModel(backbone)
        state = torch.load(self.path, map_location="cpu", weights_only=True)
        missing, unexpected = self.net.load_state_dict(state, strict=False)
        if missing or unexpected:
            raise RuntimeError(f"權重與模型結構不符：缺少 {len(missing)} 項、多出 {len(unexpected)} 項"
                               f"（例：{(missing or unexpected)[:3]}）")
        self.net.eval()
        self.params = sum(p.numel() for p in self.net.parameters())

    @torch.no_grad()
    def predict(self, spec: torch.Tensor, hf_z: float) -> dict:
        logits = self.net(spec.unsqueeze(0), torch.tensor([[hf_z]], dtype=torch.float32))
        probs = torch.softmax(logits, dim=1)[0].tolist()
        return {"name": self.name, "logits": [round(v, 4) for v in logits[0].tolist()],
                "probs": [round(v, 5) for v in probs]}


def load_models() -> tuple[dict, dict]:
    models, status = {}, {}
    for key, (_, filename, name) in MODEL_SPECS.items():
        path = MODELS_DIR / filename
        if not path.exists():
            status[key] = {"name": name, "loaded": False, "message": f"找不到權重檔 models/{filename}"}
            continue
        try:
            models[key] = LoadedModel(key)
            status[key] = {"name": name, "loaded": True, "params": models[key].params,
                           "message": f"已載入 {filename}"}
        except Exception as exc:  # report, keep the app usable
            status[key] = {"name": name, "loaded": False, "message": str(exc)}
    return models, status


if __name__ == "__main__":
    print(json.dumps(load_models()[1], ensure_ascii=False, indent=1))
