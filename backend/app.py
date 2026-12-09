# -*- coding: utf-8 -*-
"""FastAPI backend: serves the dashboard and analyses one recording at a time."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import pipeline
from model import load_models

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
MODELS, STATUS = load_models()

app = FastAPI(title="兒童吹氣 PEF 控制區間辨識 Dashboard")


@app.middleware("http")
async def no_stale_shell(request, call_next):
    """Ask the browser to revalidate pages and static files, so edits show on a normal reload."""
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static/") or path in ("/sw.js", "/manifest.webmanifest"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/status")
def status():
    return {"models": STATUS, "hf_stats": pipeline.HF_STATS,
            "layer2_rules": {"duration": pipeline.L2_MIN_DURATION, "snr": pipeline.L2_MIN_SNR,
                             "zero_pad": pipeline.L2_MAX_ZERO_PAD}}


@app.post("/api/analyze")
async def analyze(file: UploadFile = File(...)):
    data = await file.read()
    if not data:
        raise HTTPException(400, "沒有收到音訊")
    try:
        return pipeline.analyse(data, MODELS)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:  # unreadable file etc.
        raise HTTPException(500, f"分析失敗：{exc}")


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(FRONTEND / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return FileResponse(FRONTEND / "sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
SAMPLES = FRONTEND.parent / "samples"
if SAMPLES.is_dir():
    app.mount("/samples", StaticFiles(directory=SAMPLES), name="samples")
