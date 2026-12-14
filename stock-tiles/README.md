# 株価タイルマップ

Streamlit + yfinance の株価タイルマップ。タイルをクリックすると詳細チャートを表示します。

## 起動手順
```
cd stock-tiles
python -m venv .venv
# Windows: .venv\Scripts\activate / Mac・Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```
ブラウザで http://localhost:8501 が開きます。

## 銘柄の編集
`tickers.csv`（列: code,name,group）を編集します。
- 日本株は4桁コード（285Aのような英字付きも可、自動で .T を付与）
- 米国株・暗号資産はティッカーそのまま（例: AAPL, BTC-USD）

## 注意
- データは yfinance 経由で、日本株は約20分遅れです。
- チャート描画に Plotly を CDN から読み込むため、インターネット接続が必要です。
