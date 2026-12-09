<div align="center">

<img src="frontend/icons/icon-192.png" width="96" alt="PEF 吹氣判讀圖示">

# PEF 吹氣判讀 Dashboard

**兒童氣喘 × 手機吹氣音訊 × 多模態深度學習**

錄一口吹氣，經「吹氣偵測 → 品質篩選 → 信心把關」三層防護後，由多模態模型判讀兒童 PEF 控制區間。<br>
*Children's asthma control from a single phone-recorded blow — screened by a three-layer quality gate, classified by multimodal deep learning.*

<p>
<img alt="Python" src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white">
<img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white">
<img alt="PyTorch" src="https://img.shields.io/badge/PyTorch-timm-EE4C2C?logo=pytorch&logoColor=white">
<img alt="PWA" src="https://img.shields.io/badge/PWA-installable-5A0FC8?logo=pwa&logoColor=white">
<img alt="Vanilla JS" src="https://img.shields.io/badge/Frontend-Vanilla%20JS-F7DF1E?logo=javascript&logoColor=black">
<img alt="Research prototype" src="https://img.shields.io/badge/狀態-研究原型・非醫療器材-e6007e">
</p>

<a href="#-畫面展示">畫面展示</a> ·
<a href="#-適用情境">適用情境</a> ·
<a href="#-三層防護流程">三層防護流程</a> ·
<a href="#-快速開始">快速開始</a> ·
<a href="#-安裝成-app-pwa">安裝成 App</a>

<br><br>

<img src="frontend/screenshots/home-desktop.png" width="92%" alt="首頁：衛教輪播、空氣品質與天氣">

</div>

---

## ✨ 專案簡介

氣喘兒童的 PEF（尖峰呼氣流量）是判斷控制情形的重要參考，但流速計需要正確操作，紀錄也不容易持續。
本專案把碩士論文的研究流程做成一套**可直接操作的 Dashboard／PWA**：孩子對著手機（搭配輔助吹嘴）吹一口氣，系統會先確認錄音裡真的有吹氣、錄音品質足夠，再由多模態模型（吹氣時頻圖＋高頻能量特徵）判讀 **控制良好／部分控制／控制不佳** 三個 PEF 控制區間，並依結果給出一般衛教建議。

介面由原創角色 **「漂亮Amber氣喘助理」** 陪伴孩子完成每一步：首頁輪播氣喘衛教、提醒當地空氣品質與天氣；量測時即時告訴孩子「吹得夠不夠久、環境吵不吵」。

## 🏥 適用情境

| 情境 | 可以怎麼用 |
|---|---|
| **診所與門診** | 候診時讓孩子錄一口吹氣，螢幕上同步呈現波形、品質檢查與控制區間，作為醫病溝通與衛教的輔助畫面。 |
| **氣喘衛教與呼吸訓練** | 即時回饋「累計吹氣時間、環境噪音、音量是否爆音」，幫助孩子練習用力、持續地吹氣；說明頁有家長也看得懂的示範流程。 |
| **居家紀錄** | 醫師建議在家追蹤時，可安裝成手機 App，配合個人氣喘行動計畫記錄；可另外填入流速計實測值對照。 |
| **研究與教學** | 每一層的中間結果（吹氣片段、能量曲線、梅爾時頻圖、兩個模型的機率）都看得到，適合展示音訊前處理與多模態模型的完整流程。 |

> 本系統為研究原型，結果僅供參考，**不能取代醫師診斷與流速計量測**；用藥與就醫請依醫師指示與個人氣喘行動計畫。

## 📸 畫面展示

<table>
<tr>
<td width="50%"><img src="frontend/screenshots/measure-desktop.png" alt="量測頁"><p align="center"><b>量測</b>｜即時波形、頻譜與吹氣回饋</p></td>
<td width="50%"><img src="frontend/screenshots/analysis-desktop.png" alt="分析頁"><p align="center"><b>分析</b>｜第一層吹氣偵測、第二層品質篩選、模型輸入</p></td>
</tr>
<tr>
<td width="50%"><img src="frontend/screenshots/verdict-desktop.png" alt="判讀頁"><p align="center"><b>判讀</b>｜PEF 控制區間、個人 PEF 量尺與衛教建議</p></td>
<td width="50%"><img src="frontend/screenshots/about-desktop.png" alt="說明頁"><p align="center"><b>說明</b>｜吹氣示範動畫與給家長的結果說明</p></td>
</tr>
</table>

<table>
<tr>
<td align="center" width="33%"><img src="frontend/screenshots/home-mobile.png" width="240" alt="手機版首頁"><br><b>手機・首頁</b></td>
<td align="center" width="33%"><img src="frontend/screenshots/measure-mobile.png" width="240" alt="手機版量測"><br><b>手機・量測</b></td>
<td align="center" width="33%"><img src="frontend/screenshots/verdict-mobile.png" width="240" alt="手機版判讀"><br><b>手機・判讀</b></td>
</tr>
</table>

<sub>截圖中的判讀結果來自程式產生的合成測試音（`samples/synthetic_blow.wav`），不是真實病人錄音，僅示意介面。</sub>

## 🧩 核心功能

- **首頁衛教**：漂亮Amber氣喘助理輪播 12 則氣喘衛教（參考 GINA 衛教原則整理，內容在 `frontend/edu.json` 可直接修改），並依當地 PM2.5 與天氣產生「今日提醒」。
- **空氣品質與天氣**：PM2.5、PM10、AQI 色階、8 小時預報與生活提醒（Open-Meteo，免金鑰）。
- **錄音即時回饋**：關閉瀏覽器降噪與自動增益，保留吹氣原聲；即時顯示環境噪音、吹氣／說話判別、累計吹氣時間與爆音警示。
- **三層防護**：沒有吹氣或品質不足時，明確告訴使用者「請再錄一次」，不硬給結果。
- **兩個多模態模型**：DenseNet201 與 EfficientNet-B0 骨幹，可在「進階判定設定」切換；提供設定 A（重視整體準確）與設定 B（提高「控制不佳」權重）。
- **個人 PEF 參考**：依年齡、身高、體重、性別計算預估 PEF 與三區範圍；可填入流速計實測值對照（標示資料來源）。
- **PWA**：可安裝到桌面或手機主畫面，介面離線可開，支援 App 捷徑（量測／判讀）。
- **液態玻璃介面**：石墨＋桃紅品牌色，側邊選單可收合，桌機、平板、手機皆有對應版面。

## 🛡 三層防護流程

```mermaid
flowchart LR
    A["🎙 手機錄音<br>搭配輔助吹嘴"] --> B{"第一層<br>吹氣偵測"}
    B -- 沒有吹氣 --> R1["請再錄一次"]
    B -- 有吹氣 --> C{"第二層<br>錄音品質篩選<br>夠長・夠清楚・夠完整"}
    C -- 未通過 --> R1
    C -- 通過 --> D["模型輸入<br>64 頻帶對數梅爾時頻圖<br>＋ 1 kHz 以上高頻能量占比"]
    D --> E["多模態模型<br>DenseNet201 ／ EfficientNet-B0"]
    E --> F{"第三層<br>信心把關（可選）"}
    F -- 信心不足 --> R2["這次無法提供判讀結果"]
    F -- 足夠 / 未啟用 --> G["✅ PEF 控制區間<br>＋ 衛教建議"]
```

| 層級 | 做法 | 對應論文程式 |
|---|---|---|
| 第一層 吹氣偵測 | 依聲音質地（頻譜平坦度、無音高）找出吹氣片段，排除說話聲與空白 | `backend/vendor/resegment_blow_aware.py` |
| 第二層 品質篩選 | RMS 能量包絡計算主要聲響時長 ≥ 0.7 秒、訊噪比 ≥ 28 dB、補零比例 ≤ 0.4 | `backend/vendor/step0_audio_preprocess.py` |
| 模型判讀 | 對數梅爾時頻圖（逐錄音標準化、128 框）與高頻能量 z 分數融合 | `backend/pipeline.py`、`backend/model.py` |
| 第三層 信心把關 | 最高機率低於門檻 τ 時不輸出（預設不啟用，可在介面勾選） | `frontend/app.js` |

Dashboard 的前處理已與論文訓練程式逐值比對（模型輸入最大差異 < 1e-6）。論文資料中，模型在單次切分（80/20）的準確率為 76.9%，五折交叉驗證的 Macro F1 為 0.55。

## 🛠 技術架構

| 層 | 使用技術 |
|---|---|
| 前端 | HTML、CSS（glassmorphism）、Vanilla JavaScript、Web Audio API、Canvas、Service Worker |
| 後端 | Python 3.11、FastAPI、Uvicorn |
| 音訊處理 | librosa、SoundFile、SciPy、NumPy（手機 MP4／M4A 錄音可選用 ffmpeg 解碼） |
| 模型 | PyTorch、timm（DenseNet201、EfficientNet-B0）＋ 表格特徵 MLP 融合 |
| 外部資料 | Open-Meteo Air Quality／Forecast API（免金鑰） |

## 🚀 快速開始

> 以下以 Windows 為例；macOS／Linux 把 `.venv\Scripts\` 換成 `.venv/bin/` 即可。

```powershell
git clone https://github.com/s960137/Asthma-Control-Dashboard-InChildren.git
cd Asthma-Control-Dashboard-InChildren
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

啟動：雙擊 `start.bat`，或

```powershell
cd backend
..\.venv\Scripts\python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

再用 Edge 或 Chrome 開啟 <http://127.0.0.1:8000>，第一次錄音時允許麥克風權限。

**不用麥克風的示範**：開啟 <http://127.0.0.1:8000/?demo=/samples/synthetic_blow.wav> 會直接分析內附的合成測試音。

### 模型權重

模型以臨床收案資料訓練，**權重檔不隨倉庫公開**。將權重放到下列位置即可啟用判讀：

| 檔案 | 模型 |
|---|---|
| `models/mel_densenet201_hf.pt` | 對數梅爾時頻圖 × DenseNet201 多模態 |
| `models/mel_efficientnet_b0_hf.pt` | 對數梅爾時頻圖 × EfficientNet-B0 多模態 |

沒有權重時，錄音、第一層、第二層與模型輸入仍可完整展示，判讀處會顯示「尚未載入」。`models/hf_ratio_stats.json` 為高頻能量占比標準化所用的平均值與標準差。

## 📱 安裝成 App（PWA）

- **電腦**：用 Edge 或 Chrome 開啟後，按頁首「安裝 App」或網址列的安裝圖示。
- **手機**：瀏覽器只在 HTTPS 下允許使用麥克風。可用 Cloudflare 臨時通道替本機服務產生 HTTPS 網址：

  ```powershell
  cloudflared tunnel --url http://127.0.0.1:8000
  ```

  用手機開啟產生的 `https://…trycloudflare.com` 網址，再從瀏覽器選單「加到主畫面」。
- 介面可離線開啟；分析需要後端在執行。

## 🔒 隱私與資料

- 上傳或錄下的音訊只在記憶體中分析，**後端不會存檔**。
- 基本資料（年齡、身高、體重、性別）只用來計算預估 PEF，不輸入模型。
- 查詢空氣品質與天氣時，會把座標（取到小數點後兩位）送給 Open-Meteo；不想定位可改選縣市。
- 倉庫不含任何病人錄音、模型權重或研究資料。

## 📁 專案結構

```
├─ backend/
│  ├─ app.py            FastAPI：/api/status、/api/analyze、靜態檔與 PWA
│  ├─ pipeline.py       讀音檔、第一層、第二層、模型輸入
│  ├─ model.py          兩個多模態模型的定義與載入
│  └─ vendor/           論文原始前處理程式
├─ frontend/
│  ├─ index.html  app.js  style.css
│  ├─ sw.js  manifest.webmanifest  icons/
│  ├─ mascot.svg        漂亮Amber氣喘助理（原創角色）
│  ├─ edu.json          首頁衛教輪播內容
│  └─ screenshots/      README 與 PWA 安裝畫面截圖
├─ models/              權重放置處（不公開）
├─ samples/             示範用合成音檔
├─ requirements.txt
└─ start.bat
```

## ⚠️ 免責聲明

本專案為碩士論文之研究原型，**非醫療器材**，未經醫療器材查驗登記。
模型以兒童於門診用手機與輔助吹嘴錄製之吹氣訓練，筆電麥克風或成人吹氣的條件不同，結果僅供展示流程。
衛教內容為一般說明，不能取代醫師診斷；若出現呼吸困難、說話斷續、嘴唇發紫等情形，請立即就醫或撥打 119。

---

<div align="center">

### Author

**徐良慶 (Jasper Hsu)**<br>
中原大學 生物醫學工程所 (Dept. of Biomedical Engineering, CYCU) | T&T 803 Lab

</div>
