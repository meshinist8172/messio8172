"""株価アラート: 目安の価格の±3%以内に入ったらスマホへ通知する。

使い方:  python price_alert.py            (ずっと監視)
         python price_alert.py --once     (1回だけ確認)
         python price_alert.py --test     (通知のテスト送信)
通知先: ntfy (https://ntfy.sh) のトピック。環境変数 NTFY_TOPIC か notify.txt に書く。
"""
import argparse
import base64
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd
import yfinance as yf

HERE = Path(__file__).parent
THRESHOLD = 0.03  # ±3%


def to_symbol(code: str) -> str:
    code = code.strip()
    return f"{code}.T" if re.fullmatch(r"\d{3}[0-9A-Z]", code) else code


def topic() -> str:
    import os

    t = os.environ.get("NTFY_TOPIC", "").strip()
    f = HERE / "notify.txt"
    if not t and f.exists():
        t = f.read_text(encoding="utf-8").strip()
    return t


def notify(title: str, body: str):
    print(f"[通知] {title} {body}")
    t = topic()
    if not t:
        print("  (NTFY_TOPIC未設定のためスマホには送っていません)")
        return
    req = urllib.request.Request(
        f"https://ntfy.sh/{t}",
        data=body.encode("utf-8"),
        headers={"Title": "=?UTF-8?B?" + base64.b64encode(title.encode()).decode() + "?=", "Priority": "high"},
    )
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        print("  通知の送信に失敗:", e)


def last_price(symbol: str):
    try:
        return float(yf.Ticker(symbol).fast_info["last_price"])
    except Exception:
        return None


def check(alerts: pd.DataFrame, active: set):
    prices = {}
    for code in alerts["code"].unique():
        prices[code] = last_price(to_symbol(code))
    for _, r in alerts.iterrows():
        p = prices.get(r["code"])
        if p is None:
            continue
        lv = float(r["level"])
        key = (r["code"], lv)
        near = abs(p - lv) / lv <= THRESHOLD
        if near and key not in active:
            active.add(key)
            cur = "円" if to_symbol(r["code"]).endswith(".T") else "ドル"
            diff = (p / lv - 1) * 100
            memo = f"（{r['memo']}）" if r["memo"] else ""
            notify(f"{r['code']} が目安に接近", f"現在値 {p:,.2f}{cur} / 目安 {lv:g}{cur}{memo} / 差 {diff:+.1f}%")
        elif not near:
            active.discard(key)  # 離れたら再度通知できるようにする


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--interval", type=int, default=60, help="確認間隔(秒)")
    a = ap.parse_args()
    if a.test:
        notify("テスト通知", "株価アラートからのテストです")
        return
    alerts = pd.read_csv(HERE / "alerts.csv", dtype={"code": str}).fillna("")
    active: set = set()
    while True:
        print(datetime.now().strftime("%H:%M:%S"), "確認中...")
        check(alerts, active)
        if a.once:
            break
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
