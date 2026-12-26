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

## 株価アラート(スマホ通知)
`alerts.csv`(code,level,memo)の価格の±3%以内に入ると通知します。
1. スマホに無料アプリ「ntfy」を入れ、推測されにくいトピック名(例: messio-stock-8x2k)を購読
2. `notify.txt` にそのトピック名だけを書く
3. `python price_alert.py --test` でテスト → `python price_alert.py` で常時監視
