# -*- coding: utf-8 -*-
"""Build the GitHub Pages trial site into _site/.

The trial runs entirely in the browser: recording, live feedback, Layer 1 / Layer 2
(frontend/local_analysis.js) and the mel picture. Model weights are not public, so the
PEF zone itself is only available in the local version.
Pages serves the site under /<repo>/, so absolute paths are rewritten to relative ones.
"""
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC, OUT = ROOT / "frontend", ROOT / "_site"


def sub(text: str, old: str, new: str, name: str) -> str:
    if old not in text:
        sys.exit(f"build_pages: '{old}' not found in {name}")
    return text.replace(old, new)


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(SRC, OUT)
    (OUT / ".nojekyll").write_text("", encoding="utf-8")

    p = OUT / "index.html"; t = p.read_text(encoding="utf-8")
    t = sub(t, '"/static/', '"./', p.name)
    t = sub(t, 'href="/manifest.webmanifest"', 'href="./manifest.webmanifest"', p.name)
    t = sub(t, '<title>PEF 吹氣判讀</title>', '<title>PEF 吹氣判讀｜線上試用版</title>', p.name)
    t = sub(t, '<script src="./app.js"></script>',
            '<script>window.PEF_STATIC = true;</script>\n<script src="./local_analysis.js"></script>\n<script src="./app.js"></script>', p.name)
    p.write_text(t, encoding="utf-8")

    p = OUT / "app.js"; t = p.read_text(encoding="utf-8")
    t = sub(t, '"/static/', '"./', p.name)
    t = sub(t, 'register("/sw.js")', 'register("./sw.js")', p.name)
    p.write_text(t, encoding="utf-8")

    p = OUT / "manifest.webmanifest"; t = p.read_text(encoding="utf-8")
    t = sub(t, '"/static/', '"./', p.name)
    t = sub(t, '"id": "/"', '"id": "./"', p.name)
    t = sub(t, '"start_url": "/#home"', '"start_url": "./#home"', p.name)
    t = sub(t, '"scope": "/"', '"scope": "./"', p.name)
    t = sub(t, '"url": "/#', '"url": "./#', p.name)
    p.write_text(t, encoding="utf-8")

    p = OUT / "sw.js"; t = p.read_text(encoding="utf-8")
    t = re.sub(r'const CACHE = "([^"]+)"', r'const CACHE = "\1-pages"', t)
    t = sub(t, '"/static/', '"./', p.name)
    t = sub(t, '["/", ', '["./", ', p.name)
    t = sub(t, '"/manifest.webmanifest"', '"./manifest.webmanifest"', p.name)
    t = sub(t, 'caches.match("/")', 'caches.match("./")', p.name)
    p.write_text(t, encoding="utf-8")

    left = [f.name for f in OUT.glob("*.*") if f.suffix in (".html", ".js", ".webmanifest")
            and re.search(r'["\'](/static/|/sw\.js|/manifest\.webmanifest)', f.read_text(encoding="utf-8"))]
    if left:
        sys.exit(f"build_pages: absolute paths left in {left}")
    print(f"built {OUT} ({sum(1 for _ in OUT.rglob('*') if _.is_file())} files)")


if __name__ == "__main__":
    main()
