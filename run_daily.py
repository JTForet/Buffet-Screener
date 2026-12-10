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

OUT = os.path.join("docs", "data")
KEEP = ["BUY ZONE", "WATCH", "CHEAP BUT FLAWED", "DATA CHECK"]
FIELDS = ["ticker", "name", "sector", "verdict", "price", "buy_below", "intrinsic_value",
          "margin_of_safety", "pct_above_buy_below", "ret_metric", "ret_median", "ret_years_ok",
          "op_margin", "debt_to_oe", "debt_est", "oe_yield", "years", "failed", "last_fy_end"]
MIN_SHARE_EVALUATED = 0.6   # if fewer than 60% of companies got prices, something failed: don't publish


def _clean(v):
    """Turn numpy/pandas values into plain JSON-safe values (NaN becomes null)."""
    if v is None:
        return None
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return round(float(v), 4) if np.isfinite(v) else None
    if isinstance(v, str):
        return v
    try:
        if pd.isna(v):
            return None
    except Exception:
        pass
    return str(v)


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


def current_streak(hist, ticker):
    """(date, price) when the ticker most recently entered the BUY ZONE and has stayed since."""
    start = None
    for date, members in reversed(hist):
        if ticker in members:
            start = (date, members[ticker])
        else:
            break
    return start


def publish(res, out_dir, today, evaluated=None):
    """Save today's trimmed CSV and latest.json. `res` is the screener's full result table."""
    os.makedirs(out_dir, exist_ok=True)
    keep = res[res["verdict"].isin(KEEP)].copy()
    keep.to_csv(os.path.join(out_dir, f"buffett_screen_{today}.csv"), index=False)
    hist = buy_zone_history(out_dir)
    now = set(hist[-1][1]) if hist else set()
    before = set(hist[-2][1]) if len(hist) > 1 else None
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
    p = publish(res, OUT, today)
    print("Published:", p["counts"], "changes:", p["changes"])


if __name__ == "__main__":
    main()
