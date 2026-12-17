# QuantLab｜台指期策略回測工作台

以 Python、Streamlit、Plotly、Pandas 與 NumPy 製作的本機量化研究專題，使用 TXFR1 台指期 1 分 K CSV，支援 1、5、15、30、60 分鐘回測、SMA 指標、成交標記與累計損益圖。

## 教授試用

公開示範版部署在 Streamlit Community Cloud 時，請選 `public_app.py` 作為入口。公開版使用內建 5/20 SMA 示範策略，不開放訪客輸入任意 Python 程式碼；日期區間與回測週期仍可調整。

1. 開啟 GitHub 上的 QuantLab repository。
2. 選擇 **Deploy to Streamlit Community Cloud**，或到 [share.streamlit.io](https://share.streamlit.io/) 建立 App。
3. 選取此 repository、`main` 分支與 `public_app.py`。
4. 部署成功後，將 Streamlit 提供的網址交給教授。

## 本機使用完整策略編輯器

本機版保留 Python 策略編輯器，可直接輸入程式碼並執行回測，不會存檔。只執行自己信任的程式碼。

Windows PowerShell：

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

瀏覽器開啟 `http://localhost:8501`。初次安裝套件需要網路連線。

## 行情資料

`data/raw/` 收錄 TXFR1 1 分 K CSV，合併資料涵蓋交易日 2025-01-02 至 2026-11-30（來源最新 K 線時間為 2026-11-28 04:59）。資料來源與格式說明見 [CSV 規格](docs/csv_format_spec.md)。上游資料集標示僅供研究與學術用途，資料準確性不保證；請遵守[資料來源說明](https://github.com/jason43314-crypto/taiwan-futures-1min-ohlc)。

## 專題範圍與限制

- 回測以單口計算，成交採訊號下一根 K 棒開盤。
- 預設手續費與滑價為 0，可於回測面板調整。
- 公開入口僅執行固定、隨專案發布的示範策略；本機編輯器程式碼在目前工作階段直接執行，不會寫入檔案。
- 僅供學習與研究，不構成投資建議。
