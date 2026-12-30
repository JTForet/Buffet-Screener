"""
Daily runner for the Buffett screener (used by GitHub Actions).

It runs the screener with today's prices, then writes:
  docs/data/buffett_screen_YYYY-MM-DD.csv   one small file per day (only stocks with a verdict)
  docs/data/latest.json                     what the web page reads
"""
import os, re, sys, glob, json
from datetime import datetime, timezone
import numpy as np
import pandas as pd

from perf import clean as _clean, bench_closes, list_performance
from extras import fetch_extras

OUT = os.path.join("docs", "data")
KEEP = ["BUY ZONE", "WATCH", "CHEAP BUT FLAWED", "DATA CHECK"]
FIELDS = ["ticker", "name", "sector", "verdict", "price", "buy_below", "intrinsic_value",
          "margin_of_safety", "pct_above_buy_below", "ret_metric", "ret_median", "ret_years_ok",
          "op_margin", "debt_to_oe", "debt_est", "oe_yield", "years", "failed", "last_fy_end",
          "div_yield", "payout_ratio", "net_cash_pct", "forward_pe", "earnings_change", "ret_1y", "ret_2y", "ret_5y"]
MIN_SHARE_EVALUATED = 0.6   # if fewer than 60% of companies got prices, something failed: don't publish


def buy_zone_history(out_dir):
    """[(date, {ticker: price})] for every saved daily file, oldest first."""
    hist = []
    for f in sorted(glob.glob(os.path.join(out_dir, "buffett_screen_*.csv"))):
        m = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(f))
        if not m:
            continue
        d = pd.read_csv(f, usecols=lambda c: c in ("ticker", "verdict", "price"))
        bz = d[d["verdict"] == "BUY ZONE"]
        hist.append((m.group(1), dict(zip(bz["ticker"], bz["price"]))))
    return hist


def basket_history(out_dir):
    """([(date, {BUY ZONE ticker: price}, {BUY ZONE + WATCH ticker: price})], {ticker: name}), oldest first."""
    out, names = [], {}
    for f in sorted(glob.glob(os.path.join(out_dir, "buffett_screen_*.csv"))):
        m = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(f))
        if not m:
            continue
        d = pd.read_csv(f, usecols=lambda c: c in ("ticker", "name", "verdict", "price"))
        if "name" in d.columns:
            names.update(dict(zip(d["ticker"], d["name"])))
        buy = d[d["verdict"] == "BUY ZONE"]
        qual = d[d["verdict"].isin(["BUY ZONE", "WATCH"])]
        out.append((m.group(1), dict(zip(buy["ticker"], buy["price"])), dict(zip(qual["ticker"], qual["price"]))))
    return out, names


def current_streak(hist, ticker):
    """(date, price) when the ticker most recently entered the BUY ZONE and has stayed since."""
    start = None
    for date, members in reversed(hist):
        if ticker in members:
            start = (date, members[ticker])
        else:
            break
    return start


def publish(res, out_dir, today, evaluated=None, extras_fn=None, bench_fn=None):
    """Save today's trimmed CSV and latest.json. `res` is the screener's full result table."""
    os.makedirs(out_dir, exist_ok=True)
    keep = res[res["verdict"].isin(KEEP)].copy()
    if extras_fn:                      # dividend yield, payout and cash for the stocks we will show
        show = keep[keep["verdict"] != "DATA CHECK"]
        ex = extras_fn(list(show["ticker"]), dict(zip(show["ticker"], pd.to_numeric(show["price"], errors="coerce"))))
        for col in ("div_yield", "payout_ratio", "net_cash_pct", "forward_pe", "earnings_change", "ret_1y", "ret_2y", "ret_5y"):
            keep[col] = keep["ticker"].map(lambda t, c=col: (ex.get(t) or {}).get(c))
    keep.to_csv(os.path.join(out_dir, f"buffett_screen_{today}.csv"), index=False)
    hist = buy_zone_history(out_dir)
    now = set(hist[-1][1]) if hist else set()
    before = set(hist[-2][1]) if len(hist) > 1 else None
    # how every earlier BUY ZONE list (and every earlier BUY ZONE + WATCH list) has done since, next to SPY and RSP
    bh, names = basket_history(out_dir)
    now_prices = {t: float(p) for t, p in zip(res["ticker"], pd.to_numeric(res["price"], errors="coerce")) if pd.notna(p)}
    closes = bench_fn(pd.Timestamp(bh[0][0]) - pd.Timedelta(days=10)) if (bh and bench_fn) else None
    buy_rows = list_performance([(d, b) for d, b, q in bh], now_prices, closes, today, names)
    qual_rows = list_performance([(d, q) for d, b, q in bh], now_prices, closes, today, names)
    for rb, rq in zip(buy_rows, qual_rows):
        rb["quality_picks"], rb["quality_priced"], rb["quality_avg_change"] = rq["picks"], rq["priced"], rq["avg_change"]
    lists = list(reversed(buy_rows))
    rows = []
    for _, r in keep.iterrows():
        row = {k: _clean(r[k]) for k in FIELDS if k in keep.columns}
        if row["verdict"] == "BUY ZONE":
            s = current_streak(hist, row["ticker"])
            if s:
                row["flagged_on"], row["price_when_flagged"] = s[0], _clean(s[1])
        rows.append(row)
    payload = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "as_of": today,
        "evaluated": int(evaluated if evaluated is not None else len(res)),
        "counts": {v: int((res["verdict"] == v).sum()) for v in KEEP},
        "changes": None if before is None else {"entered": sorted(now - before), "left": sorted(before - now)},
        "rows": rows,
        "lists": lists,
    }
    with open(os.path.join(out_dir, "latest.json"), "w") as f:
        json.dump(payload, f, separators=(",", ":"))
    return payload


def main():
    import buffett_screener as b
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua or "your.email" in ua:
        sys.exit("Set the SEC_USER_AGENT secret (your name and email) in the repository settings.")
    b.SEC_USER_AGENT = ua
    b.TEST_LIMIT = None
    b.RUN_BACKTEST = False
    b.CACHE_DIR = "sec_cache"
    b.OUTPUT_DIR = OUT
    os.makedirs(OUT, exist_ok=True)
    uni, facts = b.prepare(None)
    res = b.run_live(uni, facts)
    if res is None or res.empty:
        sys.exit("The screener returned nothing, so the site was not updated.")
    if len(res) < MIN_SHARE_EVALUATED * len(uni):
        sys.exit(f"Only {len(res)} of {len(uni)} companies were evaluated (price download probably failed), "
                 "so the site was not updated.")
    today = str(pd.Timestamp.today().date())
    p = publish(res, OUT, today, extras_fn=lambda t, p: fetch_extras(t, p, forward=True, returns=True), bench_fn=bench_closes)
    print("Published:", p["counts"], "changes:", p["changes"])


if __name__ == "__main__":
    main()
