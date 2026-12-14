"""株価タイルマップ（ローカル版）
起動: streamlit run app.py
銘柄は同じフォルダの tickers.csv（code,name,group）で管理します。
日本株は4桁コード（自動で .T を付与）、米国株・暗号資産はティッカーをそのまま書きます。
データは yfinance 経由（日本株は約20分遅れ）。
タイルをクリックすると詳細・チャート画面（線や図形の描画ツール付き）に移動します。
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from urllib.parse import urlencode

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
from plotly.subplots import make_subplots

TICKER_FILE = Path(__file__).with_name("tickers.csv")
NEUTRAL = (47, 52, 61)
RED = (194, 58, 50)
GREEN = (23, 131, 90)

SORTS = {
    "chg-desc": "変動率（高い順）",
    "chg-asc": "変動率（低い順）",
    "abs-desc": "変動の大きさ順",
    "orig": "tickers.csvの順",
}
INTERVALS = [30, 60, 120, 300]
MARKETS = {"all": "すべて", "jp": "日本株", "us": "米国株", "crypto": "暗号資産"}
# 足種ごとの設定: interval=足の長さ, period=取得期間, intraday=日中足, breaks=土日を詰める, bars=最初に表示する本数(0=全部)
FRAMES = {
    "1分": dict(interval="1m", period="5d", intraday=True, breaks=True, bars=300),
    "5分": dict(interval="5m", period="1mo", intraday=True, breaks=True, bars=300),
    "日足": dict(interval="1d", period="5y", intraday=False, breaks=True, bars=120),
    "週足": dict(interval="1wk", period="max", intraday=False, breaks=False, bars=104),
    "月足": dict(interval="1mo", period="max", intraday=False, breaks=False, bars=120),
    "年足": dict(interval="1y", period="max", intraday=False, breaks=False, bars=0),
}
WEEK_COLORS = {13: "#f5c542", 26: "#e879f9", 52: "#38bdf8"}   # 13/26/52週線
BAR_COLORS = {5: "#f5c542", 25: "#e879f9", 75: "#38bdf8"}      # 5/25/75本線
HOVER_BG, HOVER_BORDER, HOVER_TEXT = "#2a3142", "#8a93a3", "#f1f3f8"   # ホバー枠の固定色
ALT_COLORS = {5: "#a3e635", 25: "#fb923c", 75: "#94a3b8"}      # 週足で13/26/52と併記する5/25/75

st.set_page_config(page_title="株価タイルマップ", layout="wide")


# ---------------------------------------------------------------- データ取得
def to_symbol(code: str) -> str:
    code = code.strip()
    # 日本株: 4桁数字、または末尾英字付き(例: 285A)
    return f"{code}.T" if re.fullmatch(r"\d{3}[0-9A-Z]", code) else code


def market_of(symbol: str) -> str:
    """銘柄コードから市場を判定する（日本株=.T、暗号資産=-USD、それ以外は米国株）。"""
    if symbol.endswith(".T"):
        return "jp"
    if symbol.endswith("-USD"):
        return "crypto"
    return "us"


def load_tickers() -> pd.DataFrame:
    df = pd.read_csv(TICKER_FILE, dtype=str).fillna("")
    df["symbol"] = df["code"].map(to_symbol)
    df["market"] = df["symbol"].map(market_of)
    return df


def fetch_one(symbol: str):
    import yfinance as yf

    try:
        fi = yf.Ticker(symbol).fast_info
        last, prev = fi["last_price"], fi["previous_close"]
        if last is None or not prev:
            return symbol, None, None
        return symbol, float(last), float(prev)
    except Exception:
        return symbol, None, None


@st.cache_data(ttl=30, show_spinner=False)
def fetch_prices(symbols: tuple) -> dict:
    with ThreadPoolExecutor(max_workers=8) as ex:
        return {s: (l, p) for s, l, p in ex.map(fetch_one, symbols)}


INFO_KEYS = [
    "last_price", "previous_close", "open", "day_high", "day_low", "year_high",
    "year_low", "last_volume", "three_month_average_volume", "market_cap",
    "currency", "exchange",
]


@st.cache_data(ttl=30, show_spinner=False)
def fetch_info(symbol: str) -> dict:
    import yfinance as yf

    out = {k: None for k in INFO_KEYS}
    try:
        fi = yf.Ticker(symbol).fast_info
        for k in INFO_KEYS:
            try:
                out[k] = fi[k]
            except Exception:
                pass
    except Exception:
        pass
    return out


@st.cache_data(ttl=60, show_spinner="チャートを読み込み中…")
def fetch_hist(symbol: str, period: str, interval: str) -> pd.DataFrame:
    import yfinance as yf

    try:
        df = yf.Ticker(symbol).history(period=period, interval=interval, auto_adjust=False)
    except Exception:
        return pd.DataFrame()
    if df is None or df.empty:
        return pd.DataFrame()
    return df.dropna(subset=["Open", "High", "Low", "Close"])


# ---------------------------------------------------------------- 表示ヘルパー
def mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def tile_color(chg: float, cap: float, scheme: str) -> str:
    up, down = (RED, GREEN) if scheme == "jp" else (GREEN, RED)
    t = min(abs(chg) / cap, 1.0) ** 0.8
    r, g, b = mix(NEUTRAL, up if chg >= 0 else down, t)
    return f"rgb({r},{g},{b})"


def fmt_price(v) -> str:
    if v is None or pd.isna(v):
        return "-"
    return f"{v:,.0f}" if v >= 1000 else f"{v:,.2f}"


def fmt_volume(v) -> str:
    if v is None or pd.isna(v):
        return "-"
    return f"{v:,.0f}"


def fmt_cap(v, cur) -> str:
    if v is None or pd.isna(v):
        return "-"
    if cur == "JPY":
        return f"{v / 1e12:.2f}兆円" if v >= 1e12 else f"{v / 1e8:,.0f}億円"
    for div, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if v >= div:
            return f"{v / div:.2f}{unit} {cur or ''}".strip()
    return f"{v:,.0f} {cur or ''}".strip()


CSS = """
<style>
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:6px}
.tile{border-radius:10px;padding:10px 12px;min-height:104px;display:flex;flex-direction:column;
 justify-content:space-between;color:#fff;border:1px solid rgba(255,255,255,.06)}
a.tile,a.tile:hover,a.tile:visited{color:#fff !important;text-decoration:none !important;cursor:pointer}
a.tile *{color:#fff !important;text-decoration:none !important}
a.tile:hover{border-color:rgba(255,255,255,.35)}
.tile .code{font-size:12px;opacity:.85}
.tile .name{font-size:14px;font-weight:700;line-height:1.3}
.tile .row{display:flex;justify-content:space-between;align-items:baseline;gap:6px}
.tile .price{font-size:12px;opacity:.9}
.tile .chg{font-size:18px;font-weight:700}
.tile.na{background:#2f343d;opacity:.6}
@property --a{syntax:'<angle>';initial-value:0deg;inherits:false}
@keyframes glow{
 0%{box-shadow:0 0 0 0 rgba(255,255,255,0);filter:brightness(1)}
 12%{box-shadow:0 0 16px 3px rgba(255,255,255,.55);filter:brightness(1.25)}
 100%{box-shadow:0 0 0 0 rgba(255,255,255,0);filter:brightness(1)}
}
@keyframes run{to{--a:360deg}}
@keyframes runfade{0%,80%{opacity:1}100%{opacity:0}}
.tile.flash{position:relative;animation:glow 10s ease-out 1}
.tile.flash::after{content:"";position:absolute;inset:0;border-radius:10px;padding:2px;pointer-events:none;
 background:conic-gradient(from var(--a),transparent 0 62%,var(--run) 100%);
 -webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);
 -webkit-mask-composite:xor;mask-composite:exclude;
 animation:run 1.0667s linear 9.375,runfade 10s linear 1 forwards}
@media (prefers-reduced-motion: reduce){.tile.flash,.tile.flash::after{animation:none}}
a.back{display:inline-block;margin:0 0 8px;padding:6px 12px;border:1px solid #3a4150;border-radius:8px;
 color:#e8ebf0 !important;text-decoration:none !important;font-size:14px}
a.back:hover{border-color:#6b7587}
</style>
"""


# ---------------------------------------------------------------- サイドバー
tickers = load_tickers()
qp = st.query_params


def _qp_choice(key, options, default):
    v = qp.get(key, default)
    return v if v in options else default


def _qp_float(key, default, lo, hi):
    try:
        return min(max(float(qp.get(key, default)), lo), hi)
    except ValueError:
        return default


with st.sidebar:
    st.header("表示設定")
    scheme = st.radio(
        "色の見方", ["jp", "us"],
        index=["jp", "us"].index(_qp_choice("sc", ["jp", "us"], "jp")),
        format_func=lambda x: "日本式（上昇=赤）" if x == "jp" else "米国式（上昇=緑）",
    )
    sort = st.selectbox(
        "並び順", list(SORTS), format_func=SORTS.get,
        index=list(SORTS).index(_qp_choice("so", list(SORTS), "chg-desc")),
    )
    cap = st.slider("色が最大になる変動率(%)", 1.0, 10.0, _qp_float("cap", 5.0, 1.0, 10.0), 0.5)
    interval = st.select_slider(
        "自動更新間隔(秒)", INTERVALS,
        value=int(_qp_choice("iv", [str(i) for i in INTERVALS], str(min(INTERVALS)))),   # 初期値は一番短い間隔
    )
    market = st.radio(
        "市場", list(MARKETS), format_func=MARKETS.get,
        index=list(MARKETS).index(_qp_choice("mk", list(MARKETS), "all")),
    )
    in_market = tickers if market == "all" else tickers[tickers["market"] == market]
    groups = ["すべて"] + [g for g in in_market["group"].unique() if g]
    group = st.selectbox("グループ", groups, index=groups.index(_qp_choice("gr", groups, "すべて")))
    st.caption("日本株は約20分遅れ（yfinance）。tickers.csv を編集して銘柄を追加できます。")
    if st.button("今すぐ更新"):
        st.cache_data.clear()

BASE_PARAMS = {"sc": scheme, "so": sort, "mk": market, "gr": group, "cap": str(cap), "iv": str(interval)}
st.query_params.update(BASE_PARAMS)


def url(**extra) -> str:
    return "?" + urlencode({**BASE_PARAMS, **extra})


# ---------------------------------------------------------------- 一覧（タイル）
def render_tiles(df: pd.DataFrame, cap: float, scheme: str, flashed: dict | None = None) -> str:
    out = []
    flashed = flashed or {}
    up_c, down_c = ("#ff6b61", "#3ddc97") if scheme == "jp" else ("#3ddc97", "#ff6b61")
    for r in df.itertuples():
        head = f'<div><div class="code">{escape(r.code)}・{escape(r.group)}</div><div class="name">{escape(r.name)}</div></div>'
        href = escape(url(s=r.symbol))
        if pd.isna(r.chg):
            out.append(f'<a class="tile na" href="{href}" target="_self">{head}<div class="row"><span class="price">取得失敗</span></div></a>')
            continue
        arrow = "▲" if r.chg > 0 else "▼" if r.chg < 0 else "－"
        out.append(
            f'<a class="tile{" flash" if r.symbol in flashed else ""}" href="{href}" target="_self" '
            f'style="background:{tile_color(r.chg, cap, scheme)};--run:{up_c if flashed.get(r.symbol, 0) > 0 else down_c}">{head}'
            f'<div class="row"><span class="price">{fmt_price(r.last)}</span>'
            f'<span class="chg">{arrow} {r.chg:+.2f}%</span></div></a>'
        )
    return CSS + '<div class="grid">' + "".join(out) + "</div>"


@st.fragment(run_every=interval)
def board():
    prices = fetch_prices(tuple(tickers["symbol"]))
    df = tickers.copy()
    df["last"] = df["symbol"].map(lambda s: prices[s][0])
    df["prev"] = df["symbol"].map(lambda s: prices[s][1])
    df["chg"] = (df["last"] / df["prev"] - 1) * 100
    # 前回の更新から価格が動いた銘柄を検出（初回表示は光らせない）
    before = st.session_state.get("last_prices", {})
    flashed = {
        s: (1 if l > before[s] else -1)
        for s, (l, _) in prices.items()
        if l is not None and before.get(s) is not None and abs(l - before[s]) > 1e-9
    }
    st.session_state["last_prices"] = {s: l for s, (l, _) in prices.items()}
    if market != "all":
        df = df[df["market"] == market]
    if group != "すべて":
        df = df[df["group"] == group]
    if sort == "chg-desc":
        df = df.sort_values("chg", ascending=False, na_position="last")
    elif sort == "chg-asc":
        df = df.sort_values("chg", ascending=True, na_position="last")
    elif sort == "abs-desc":
        df = df.assign(_a=df["chg"].abs()).sort_values("_a", ascending=False, na_position="last")
    ok = df.dropna(subset=["chg"])
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("銘柄数", len(df))
    c2.metric("上昇", int((ok["chg"] > 0).sum()))
    c3.metric("下落", int((ok["chg"] < 0).sum()))
    c4.metric("平均変動率", f"{ok['chg'].mean():+.2f}%" if len(ok) else "-")
    st.markdown(render_tiles(df, cap, scheme, flashed), unsafe_allow_html=True)
    st.caption(f"最終更新 {pd.Timestamp.now(tz='Asia/Tokyo'):%H:%M:%S}（{interval}秒ごとに自動更新）　タイルをクリックすると詳細チャートを表示します。")


# ---------------------------------------------------------------- 詳細・チャート
def _naive(idx):
    return idx.tz_localize(None) if getattr(idx, "tz", None) is not None else idx


def to_yearly(df: pd.DataFrame) -> pd.DataFrame:
    """月足から年足を作る（yfinanceには年足がないため）。"""
    if df.empty:
        return df
    d = df.copy()
    d.index = _naive(d.index)
    return d.resample("YS").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    ).dropna(subset=["Open", "Close"])


def make_ma_specs(frame: str, df: pd.DataFrame, symbol: str):
    """移動平均線の仕様 [(名前, x, y, 色, 初期表示)]。"""
    c = df["Close"]
    specs = []
    if frame == "週足":
        for n, col in WEEK_COLORS.items():
            specs.append((f"{n}週線", df.index, c.rolling(n).mean(), col, True))
        for n, col in ALT_COLORS.items():
            specs.append((f"{n}週線", df.index, c.rolling(n).mean(), col, "legendonly"))
    elif frame == "年足":
        wk = fetch_hist(symbol, "max", "1wk")      # 年足には週データの13/26/52週線を重ねる
        if not wk.empty:
            wc = wk["Close"]
            for n, col in WEEK_COLORS.items():
                specs.append((f"{n}週線", _naive(wk.index), wc.rolling(n).mean(), col, True))
    else:
        for n, col in BAR_COLORS.items():
            specs.append((f"MA{n}", df.index, c.rolling(n).mean(), col, True if n != 5 else "legendonly"))
    return specs


# チャート内で完結する「元に戻す／やり直し」。Plotlyには描画の取り消しがないため履歴を自前で持つ。
UNDO_JS = """
(function(){
  var gd = document.getElementById('{plot_id}');
  var hist = [[]], redo = [], busy = false;
  var bu = document.getElementById('btn-undo'), br = document.getElementById('btn-redo'), bc = document.getElementById('btn-clear');
  function snap(){ return JSON.parse(JSON.stringify(gd.layout.shapes || [])); }
  function same(a, b){ return JSON.stringify(a) === JSON.stringify(b); }
  function refresh(){
    bu.disabled = hist.length < 2; br.disabled = redo.length < 1; bc.disabled = !(gd.layout.shapes && gd.layout.shapes.length);
  }
  function clearOverlay(){   // 取り消し後に残る「選択中の図形」の点線とハンドルを消す
    try {
      [].forEach.call(gd.querySelectorAll('.selectionlayer *, .outline-controllers'), function(n){ if (n.parentNode) n.parentNode.removeChild(n); });
      if (gd._fullLayout) delete gd._fullLayout._activeShapeIndex;
    } catch (err) {}
  }
  function apply(shapes){
    busy = true;
    Plotly.relayout(gd, {shapes: shapes}).then(function(){ busy = false; clearOverlay(); refresh(); }, function(){ busy = false; refresh(); });
  }
  gd.on('plotly_relayout', function(ev){
    if (busy) return;
    var touched = Object.keys(ev || {}).some(function(k){ return k.indexOf('shapes') === 0; });
    if (!touched) return;
    var s = snap();
    if (!same(s, hist[hist.length - 1])) { hist.push(s); redo = []; if (hist.length > 300) hist.shift(); }
    refresh();
  });
  function undo(){ if (hist.length > 1) { redo.push(hist.pop()); apply(hist[hist.length - 1]); } }
  function redoIt(){ if (redo.length) { var s = redo.pop(); hist.push(s); apply(s); } }
  function clearAll(){ if (gd.layout.shapes && gd.layout.shapes.length) { hist.push([]); redo = []; apply([]); } }
  bu.onclick = undo; br.onclick = redoIt; bc.onclick = clearAll;
  var kc = document.getElementById('k-candle'), kl = document.getElementById('k-line');
  function setKind(candle){   // ローソク足／ラインの切り替え（トレース0と1）
    Plotly.restyle(gd, {visible: candle ? [true, false] : [false, true]}, [0, 1]);
    kc.classList.toggle('on', candle); kl.classList.toggle('on', !candle);
  }
  kc.onclick = function(){ setKind(true); }; kl.onclick = function(){ setKind(false); };
  function onKey(e){
    if (!(e.ctrlKey || e.metaKey)) return;
    var t = e.target, tag = ((t && t.tagName) || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || (t && t.isContentEditable)) return;
    var k = (e.key || '').toLowerCase();
    if (k === 'z' && !e.shiftKey) { e.preventDefault(); undo(); }
    else if (k === 'y' || (k === 'z' && e.shiftKey)) { e.preventDefault(); redoIt(); }
  }
  document.addEventListener('keydown', onKey);
  try {   // 画面のほかの場所にフォーカスがあってもCtrl+Zが効くよう、親ページにも登録（再実行時は付け替え）
    var P = window.parent;
    if (P.__tileUndoKey) P.document.removeEventListener('keydown', P.__tileUndoKey);
    P.__tileUndoKey = onKey; P.document.addEventListener('keydown', onKey);
  } catch (err) {}
  refresh();
})();
"""

CHART_WRAP = """
<style>
 html,body{margin:0;background:transparent;color:#e8ebf0;font-family:system-ui,-apple-system,"Hiragino Sans","Yu Gothic UI",Meiryo,sans-serif}
 #bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:2px 2px 8px;font-size:12px;color:#9aa3b2}
 #bar span{white-space:nowrap}
 #bar button{white-space:nowrap;background:#1c2027;color:#e8ebf0;border:1px solid #3a4150;border-radius:8px;padding:5px 10px;font-size:13px;cursor:pointer}
 #bar button:hover:not(:disabled){border-color:#6b7587}
 #bar button:disabled{opacity:.4;cursor:default}
 #bar button.on{background:#34415f;border-color:#7aa2ff}
</style>
<div id="bar">
  <button id="btn-undo" title="Ctrl+Z">↶ 元に戻す</button>
  <button id="btn-redo" title="Ctrl+Y / Ctrl+Shift+Z">↷ やり直し</button>
  <button id="btn-clear">全消去</button>
  <span>Ctrl+Z：元に戻す　Ctrl+Y：やり直し</span>
  <span style="flex:1"></span>
  <button id="k-candle" class="on">ローソク足</button>
  <button id="k-line">ライン</button>
</div>
"""

# カーソル位置の情報を表示する「分離した枠」。チャート内の左上に置き、ドラッグで動かせる。
INFO_CSS = """
<style>
 #chartbox{position:relative}
 #infobox{position:absolute;left:10px;top:10px;z-index:20;min-width:184px;box-sizing:border-box;
  background:__BG__;border:1px solid __BORDER__;border-radius:8px;padding:8px 10px;font-size:12px;line-height:1.55;
  color:__TEXT__;cursor:grab;user-select:none;-webkit-user-select:none;touch-action:none;
  box-shadow:0 4px 14px rgba(0,0,0,.35);opacity:.97}
 #infobox.drag{cursor:grabbing;opacity:.88}
 #infobox .d{font-weight:700;color:#fff;margin-bottom:3px;padding-bottom:3px;border-bottom:1px solid rgba(255,255,255,.14)}
 #infobox .r{display:flex;justify-content:space-between;gap:14px;white-space:nowrap}
 #infobox .r b{font-weight:600}
 #infobox .sw{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:5px}
 #infobox .sep{border-top:1px solid rgba(255,255,255,.14);margin:3px 0}
</style>
""".replace("__BG__", HOVER_BG).replace("__BORDER__", HOVER_BORDER).replace("__TEXT__", HOVER_TEXT)

INFO_BOX = '<div id="infobox" title="ドラッグで移動／ダブルクリックで左上に戻す"><div class="d" id="ib-date"></div><div id="ib-body"></div></div>'

# カーソルを合わせた位置のデータ（枠の中身）を、ブラウザ側だけで更新する。Plotly標準の吹き出しは使わない。
INFO_JS = """
(function(){
  var gd = document.getElementById('{plot_id}');
  var D = __DATA__;
  var box = document.getElementById('chartbox'), p = document.getElementById('infobox');
  var elDate = document.getElementById('ib-date'), elBody = document.getElementById('ib-body');
  var px = 10, py = 10, drag = null;

  function fmtP(v){ return v == null ? '-' : (Math.abs(v) >= 1000 ? v.toLocaleString('ja-JP', {maximumFractionDigits: 0}) : v.toLocaleString('ja-JP', {minimumFractionDigits: 2, maximumFractionDigits: 2})); }
  function fmtV(v){ return v == null ? '-' : Math.round(v).toLocaleString('ja-JP'); }
  function row(label, val, color){ return '<div class="r"><span>' + label + '</span><b' + (color ? ' style="color:' + color + '"' : '') + '>' + val + '</b></div>'; }

  function render(i, mas){
    if (i == null || i < 0 || i >= D.t.length) return;
    var c = D.c[i], prev = i > 0 ? D.c[i - 1] : null, col = null, chg = '';
    if (prev) {
      var d = c - prev, pct = (c / prev - 1) * 100;
      col = d >= 0 ? D.up : D.down;
      chg = (d >= 0 ? '▲ ' : '▼ ') + (d >= 0 ? '+' : '') + fmtP(d) + '（' + (pct >= 0 ? '+' : '') + pct.toFixed(2) + '%）';
    }
    var h = row('始値', fmtP(D.o[i])) + row('高値', fmtP(D.h[i])) + row('安値', fmtP(D.l[i])) + row('終値', fmtP(c), col);
    if (chg) h += row('前の足比', chg, col);
    h += row('出来高', fmtV(D.v[i]));
    if (mas && mas.length) {
      h += '<div class="sep"></div>';
      mas.forEach(function(m){ h += row('<span class="sw" style="background:' + m.color + '"></span>' + m.name, fmtP(m.y)); });
    }
    elDate.textContent = D.t[i];
    elBody.innerHTML = h;
    setPos(px, py);   // 中身の大きさが変わっても、枠がチャートからはみ出さないようにする
  }

  // 枠をチャートの内側に収める（ドラッグ時・チャートの大きさが変わった時に使う）
  function setPos(x, y){
    var maxX = Math.max(0, box.clientWidth - p.offsetWidth), maxY = Math.max(0, box.clientHeight - p.offsetHeight);
    px = Math.min(Math.max(0, x), maxX); py = Math.min(Math.max(0, y), maxY);
    p.style.left = px + 'px'; p.style.top = py + 'px';
  }

  p.addEventListener('pointerdown', function(e){
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    var r = p.getBoundingClientRect();
    drag = {dx: e.clientX - r.left, dy: e.clientY - r.top};
    try { p.setPointerCapture(e.pointerId); } catch (err) {}
    p.classList.add('drag'); e.preventDefault(); e.stopPropagation();
  });
  p.addEventListener('pointermove', function(e){
    if (!drag) return;
    var b = box.getBoundingClientRect();
    setPos(e.clientX - b.left - drag.dx, e.clientY - b.top - drag.dy);
  });
  function endDrag(e){ if (!drag) return; drag = null; p.classList.remove('drag'); try { p.releasePointerCapture(e.pointerId); } catch (err) {} }
  p.addEventListener('pointerup', endDrag);
  p.addEventListener('pointercancel', endDrag);
  p.addEventListener('dblclick', function(){ setPos(10, 10); });   // ダブルクリックで左上に戻す

  // チャートの大きさ・ウィンドウの大きさが変わったら、枠をチャート内に収め直す
  if (window.ResizeObserver) new ResizeObserver(function(){ setPos(px, py); }).observe(box);
  window.addEventListener('resize', function(){ setPos(px, py); });
  gd.on('plotly_relayout', function(){ setPos(px, py); });

  gd.on('plotly_hover', function(ev){
    var pts = (ev && ev.points) || [], idx = null, mas = [];
    pts.forEach(function(pt){
      if (D.base.indexOf(pt.curveNumber) >= 0) { if (idx === null) idx = pt.pointNumber; }
      else if (pt.data && pt.data.name && pt.y != null) mas.push({name: pt.data.name, y: pt.y, color: (pt.data.line && pt.data.line.color) || '#9aa3b2'});
    });
    render(idx, mas);
  });
  // カーソルを外しても、直前の内容を表示したままにする（最初は最新の足）
  render(D.t.length - 1, []);
})();
"""


def info_data(df: pd.DataFrame, frame: str, n_traces: int, scheme: str) -> str:
    """枠に表示するデータ（ローソク足の各本）をJSON化する。トレース順は build_chart と同じ。"""
    idx = _naive(df.index)
    wd = "月火水木金土日"
    if frame in ("1分", "5分"):
        labels = [f"{t:%Y/%m/%d} ({wd[t.weekday()]}) {t:%H:%M}" for t in idx]
    elif frame in ("日足", "週足"):
        labels = [f"{t:%Y/%m/%d} ({wd[t.weekday()]})" for t in idx]
    elif frame == "月足":
        labels = [f"{t:%Y年%m月}" for t in idx]
    else:
        labels = [f"{t:%Y年}" for t in idx]

    def col(name):
        return [None if pd.isna(v) else float(v) for v in df[name]]

    up_c, down_c = ("#ff6b61", "#3ddc97") if scheme == "jp" else ("#3ddc97", "#ff6b61")
    data = {
        "t": labels, "o": col("Open"), "h": col("High"), "l": col("Low"), "c": col("Close"), "v": col("Volume"),
        "base": [0, 1, n_traces - 1],   # 0=ローソク足 1=ライン 最後=出来高（移動平均線とは別扱い）
        "up": up_c, "down": down_c,
    }
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")



INDICATORS = {
    "bb": "ボリンジャーバンド(20,±1σ/±2σ)",
    "env": "エンベロープ(25,±3%)",
    "ichi": "一目均衡表",
    "macd": "MACD(12,26,9)",
}
ICHI_SHIFT = 26


def future_index(df: pd.DataFrame, frame: str, n: int):
    """一目均衡表の先行スパン用に、最終足より先の日時をn本つくる（日中足は未対応=None）。"""
    last = df.index[-1]
    if frame == "日足":
        return pd.bdate_range(last + pd.Timedelta(days=1), periods=n)
    if frame == "週足":
        return pd.date_range(last + pd.Timedelta(days=7), periods=n, freq="7D")
    if frame == "月足":
        return pd.date_range(last + pd.offsets.MonthBegin(1), periods=n, freq="MS")
    if frame == "年足":
        return pd.date_range(last + pd.offsets.YearBegin(1), periods=n, freq="YS")
    return None


def build_chart(df, symbol, cfg, ma_specs, frame="日足", opts=()):
    """トレース順: 0=ローソク足 1=ライン 2..=移動平均 最後=出来高。
    種類・移動平均の切り替えはチャート内（ブラウザ側）で完結する。"""
    is_crypto = symbol.endswith("-USD")
    up_c, down_c = ("#e0473e", "#1fa87a") if scheme == "jp" else ("#1fa87a", "#e0473e")

    df = df.copy()
    df.index = _naive(df.index)  # 取引所の現地時刻のまま表示する

    use_macd = "macd" in opts
    chart_h = 800 if use_macd else 680
    if use_macd:
        fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.03, row_heights=[0.58, 0.16, 0.26])
    else:
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.03, row_heights=[0.76, 0.24])
    fig.add_trace(go.Candlestick(
        x=df.index, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"],
        increasing_line_color=up_c, increasing_fillcolor=up_c,
        decreasing_line_color=down_c, decreasing_fillcolor=down_c,
        name="", showlegend=False,   # 名前を空にして、枠の横に出る赤/緑の「価格」ラベルを消す
    ), row=1, col=1)
    fig.add_trace(go.Scatter(
        x=df.index, y=df["Close"], mode="lines", line=dict(color="#7aa2ff", width=2),
        name="終値", showlegend=False, visible=False,
    ), row=1, col=1)
    for name, x, y, color, vis in ma_specs:
        fig.add_trace(go.Scatter(x=x, y=y, mode="lines", line=dict(color=color, width=1.4), name=name, visible=vis), row=1, col=1)
    close = df["Close"]
    x_end = df.index[-1]
    if "bb" in opts:
        mid, sd = close.rolling(20).mean(), close.rolling(20).std(ddof=0)
        for nm, y, show, w in (
            ("BB+2σ", mid + 2 * sd, True, 1.2), ("BB-2σ", mid - 2 * sd, False, 1.2),
            ("BB+1σ", mid + sd, False, 0.8), ("BB-1σ", mid - sd, False, 0.8),
        ):
            fig.add_trace(go.Scatter(x=df.index, y=y, mode="lines", name=nm, legendgroup="bb", showlegend=show,
                                     line=dict(color="#22d3ee", width=w, dash="dot")), row=1, col=1)
    if "env" in opts:
        base = close.rolling(25).mean()
        for nm, y, show in (("ENV+3%", base * 1.03, True), ("ENV-3%", base * 0.97, False)):
            fig.add_trace(go.Scatter(x=df.index, y=y, mode="lines", name=nm, legendgroup="env", showlegend=show,
                                     line=dict(color="#f472b6", width=1.2, dash="dash")), row=1, col=1)
    if "ichi" in opts:
        hi, lo = df["High"], df["Low"]
        tenkan = (hi.rolling(9).max() + lo.rolling(9).min()) / 2
        kijun = (hi.rolling(26).max() + lo.rolling(26).min()) / 2
        span_a = (tenkan + kijun) / 2
        span_b = (hi.rolling(52).max() + lo.rolling(52).min()) / 2
        fut = future_index(df, frame, ICHI_SHIFT)
        if fut is not None:      # 先行スパンは26本先に描く
            xs = df.index.append(fut)
            a = pd.concat([span_a, pd.Series([float("nan")] * len(fut))]).shift(0).to_numpy()
            b = pd.concat([span_b, pd.Series([float("nan")] * len(fut))]).to_numpy()
            ya = pd.Series(a).shift(ICHI_SHIFT).to_numpy()
            yb = pd.Series(b).shift(ICHI_SHIFT).to_numpy()
            x_end = fut[-1]
        else:
            xs = df.index
            ya, yb = span_a.shift(ICHI_SHIFT).to_numpy(), span_b.shift(ICHI_SHIFT).to_numpy()
        fig.add_trace(go.Scatter(x=df.index, y=tenkan, mode="lines", name="転換線", legendgroup="ichi",
                                 line=dict(color="#f87171", width=1.2)), row=1, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=kijun, mode="lines", name="基準線", legendgroup="ichi",
                                 line=dict(color="#60a5fa", width=1.2)), row=1, col=1)
        fig.add_trace(go.Scatter(x=xs, y=ya, mode="lines", name="先行スパン1", legendgroup="ichi",
                                 line=dict(color="rgba(52,211,153,.7)", width=0.8)), row=1, col=1)
        fig.add_trace(go.Scatter(x=xs, y=yb, mode="lines", name="先行スパン2", legendgroup="ichi",
                                 line=dict(color="rgba(248,113,113,.7)", width=0.8),
                                 fill="tonexty", fillcolor="rgba(148,163,184,.18)"), row=1, col=1)
        fig.add_trace(go.Scatter(x=df.index[:-ICHI_SHIFT], y=close.iloc[ICHI_SHIFT:].to_numpy(), mode="lines",
                                 name="遅行スパン", legendgroup="ichi",
                                 line=dict(color="#c084fc", width=1.2)), row=1, col=1)
    if use_macd:
        ema12, ema26 = close.ewm(span=12, adjust=False).mean(), close.ewm(span=26, adjust=False).mean()
        macd = ema12 - ema26
        sig = macd.ewm(span=9, adjust=False).mean()
        hist = macd - sig
        fig.add_trace(go.Bar(x=df.index, y=hist, name="ヒストグラム", showlegend=False,
                             marker_color=[up_c if v >= 0 else down_c for v in hist.fillna(0)]), row=3, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=macd, mode="lines", name="MACD", showlegend=False,
                                 line=dict(color="#7aa2ff", width=1.3)), row=3, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=sig, mode="lines", name="シグナル", showlegend=False,
                                 line=dict(color="#f5c542", width=1.3)), row=3, col=1)
    colors = [up_c if c >= o else down_c for o, c in zip(df["Open"], df["Close"])]
    fig.add_trace(go.Bar(x=df.index, y=df["Volume"], marker_color=colors, name="出来高", showlegend=False), row=2, col=1)

    # 休場時間の詰め（暗号資産は24時間365日なので詰めない）
    if not is_crypto and cfg["breaks"]:
        breaks = [dict(bounds=["sat", "mon"])]
        if cfg["intraday"]:
            if symbol.endswith(".T"):
                breaks += [dict(bounds=[15.5, 9], pattern="hour"), dict(bounds=[11.5, 12.5], pattern="hour")]
            else:
                breaks.append(dict(bounds=[16, 9.5], pattern="hour"))
        fig.update_xaxes(rangebreaks=breaks)

    # 最初は直近の数十〜数百本だけを表示（左へドラッグ/ズームで過去も見られる）
    n = cfg["bars"]
    if n and len(df) > n:
        win = df.iloc[-n:]
        pad = (win.index[-1] - win.index[0]) * 0.03 + pd.Timedelta(seconds=1)
        fig.update_xaxes(range=[win.index[0], max(win.index[-1] + pad, x_end + pad) if x_end > win.index[-1] else win.index[-1] + pad])
    else:
        win = df
        if x_end > df.index[-1]:
            fig.update_xaxes(range=[df.index[0], x_end + (x_end - df.index[0]) * 0.02])
    lo, hi = float(win["Low"].min()), float(win["High"].max())
    m = (hi - lo) * 0.06 or hi * 0.05
    fig.update_yaxes(range=[lo - m, hi + m], row=1, col=1)
    fig.update_yaxes(range=[0, float(win["Volume"].max() or 1) * 1.15], row=2, col=1)

    fig.update_xaxes(rangeslider_visible=False, showspikes=True, spikemode="across",
                     spikethickness=1, spikecolor="#8a93a3", spikedash="dot")
    fig.update_yaxes(showspikes=True, spikethickness=1, spikecolor="#8a93a3", spikedash="dot",
                     side="right", fixedrange=False)
    fig.update_layout(
        template="plotly_dark", height=chart_h, margin=dict(l=8, r=8, t=40, b=8),
        dragmode="pan", hovermode="x",
        legend=dict(orientation="h", y=1.0, x=1, xanchor="right", yanchor="bottom"),
        newshape=dict(line=dict(color="#f5c542", width=2), fillcolor="rgba(245,197,66,0.12)"),
        modebar=dict(orientation="v"),
    )
    # Plotly標準の吹き出しは出さない（ホバーのイベントと十字線は残す）。情報はチャート内の別枠に表示する。
    fig.update_traces(hoverinfo="none")
    return fig


def detail(symbol: str):
    row = tickers[tickers["symbol"] == symbol]
    st.markdown(CSS + f'<a class="back" href="{escape(url())}" target="_self">← 一覧に戻る</a>', unsafe_allow_html=True)
    if row.empty:
        st.error(f"銘柄 {symbol} は tickers.csv にありません。")
        return
    r = row.iloc[0]
    info = fetch_info(symbol)
    cur = info.get("currency") or ""
    last, prev = info.get("last_price"), info.get("previous_close")

    st.subheader(f"{r['name']}　{r['code']}" + (f"　・{r['group']}" if r["group"] else ""))
    if last and prev:
        chg = last - prev
        pct = (last / prev - 1) * 100
        up_c, down_c = ("#ff6b61", "#3ddc97") if scheme == "jp" else ("#3ddc97", "#ff6b61")
        col = up_c if chg >= 0 else down_c
        st.markdown(
            f'<div style="font-size:34px;font-weight:700;line-height:1.2">{fmt_price(last)} <span style="font-size:16px;opacity:.7">{escape(cur)}</span>'
            f'<span style="font-size:20px;color:{col};margin-left:14px">{"▲" if chg >= 0 else "▼"} {chg:+,.2f}（{pct:+.2f}%）</span></div>',
            unsafe_allow_html=True,
        )
    else:
        st.warning("現在値を取得できませんでした。")

    cols = st.columns(5)
    items = [
        ("前日終値", fmt_price(prev)), ("始値", fmt_price(info.get("open"))),
        ("高値", fmt_price(info.get("day_high"))), ("安値", fmt_price(info.get("day_low"))),
        ("出来高", fmt_volume(info.get("last_volume"))),
        ("52週高値", fmt_price(info.get("year_high"))), ("52週安値", fmt_price(info.get("year_low"))),
        ("3ヶ月平均出来高", fmt_volume(info.get("three_month_average_volume"))),
        ("時価総額", fmt_cap(info.get("market_cap"), cur)), ("取引所", str(info.get("exchange") or "-")),
    ]
    for i, (label, val) in enumerate(items):
        cols[i % 5].metric(label, val)

    frame = st.radio("足種", list(FRAMES), index=2, horizontal=True)
    cfg = FRAMES[frame]
    if frame == "年足":
        df = to_yearly(fetch_hist(symbol, "max", "1mo"))
    else:
        df = fetch_hist(symbol, cfg["period"], cfg["interval"])
    if df.empty:
        st.warning("チャートデータを取得できませんでした（市場が閉まっている、または銘柄コードの誤りの可能性があります）。")
        return
    st.caption("オプション表示（オン／オフ）")
    ocols = st.columns(len(INDICATORS))
    opts = tuple(k for (k, label), c in zip(INDICATORS.items(), ocols) if c.checkbox(label, key=f"opt_{k}"))
    fig = build_chart(df, symbol, cfg, make_ma_specs(frame, df, symbol), frame, opts)
    chart_h = fig.layout.height
    config = {
        "scrollZoom": True,
        "displaylogo": False,
        "modeBarButtonsToAdd": ["drawline", "drawopenpath", "drawrect", "drawcircle", "eraseshape"],
        "modeBarButtonsToRemove": ["select2d", "lasso2d", "sendDataToCloud", "sendChartToCloud", "editInChartStudio"],
        "edits": {"shapePosition": True},
    }
    info_js = INFO_JS.replace("__DATA__", info_data(df, frame, len(fig.data), scheme))
    chart_html = fig.to_html(
        full_html=False, include_plotlyjs="cdn", config=config, post_script=[UNDO_JS, info_js],
        default_width="100%", default_height=f"{chart_h}px",
    )
    # 情報枠はチャートより前に置く（チャートの描画後にスクリプトが枠を探すため）
    page = CHART_WRAP + INFO_CSS + '<div id="chartbox">' + INFO_BOX + chart_html + "</div>"
    if hasattr(st, "iframe"):       # 新しいStreamlit
        st.iframe(page, height=chart_h + 90)
    else:                           # 古いStreamlit
        components.html(page, height=chart_h + 90, scrolling=False)
    notes = {
        "1分": "1分足はYahoo側の制限で直近約5営業日分です。",
        "5分": "5分足はYahoo側の制限で直近約1ヶ月分です。",
        "週足": "週足は13・26・52週線を表示しています（5・25・75週線は凡例をクリックで表示）。",
        "年足": "年足は月足データから作成しています。移動平均線は週足データの13・26・52週線を重ねています。",
    }
    st.caption(
        notes.get(frame, "") + ("　" if frame in notes else "")
        + "チャート上部のボタンでローソク足／ライン、右上の凡例で移動平均線の表示を切り替えます。"
        "カーソルを合わせた位置の価格は左上の枠に表示され、枠はドラッグで動かせます（ダブルクリックで左上に戻ります）。"
        "描画は右上のツールバーで「線」「自由線」「四角」「円」を選んでドラッグ。図形はクリックで選択して移動でき、"
        "Ctrl+Z で元に戻す・Ctrl+Y でやり直せます。足種を変えるか画面を開き直すと、描いた図形は消えます。"
    )


# ---------------------------------------------------------------- 画面切り替え
st.title("株価タイルマップ")
sym = qp.get("s")
if sym:
    detail(sym)
else:
    board()
