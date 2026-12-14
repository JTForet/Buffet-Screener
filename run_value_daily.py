"""
Daily runner for the VALUE screener (cheap vs. industry peers), used by GitHub Actions.

It runs your value screener (value_screener.py, unchanged), then writes:
  docs/data/value_screen_YYYY-MM-DD.csv   that day's top 60 (each day's top 20 = that day's "picks")
  docs/data/value_latest.json             what the web page reads
Saved pick lists (like your Oct 2 and Dec 2 files) are scored against SPY and RSP using today's prices.
"""
import os, re, sys, glob, json, time
from datetime import datetime, timezone
import numpy as np
import pandas as pd

from run_daily import _clean, current_streak

OUT = os.path.join("docs", "data")
TOP_N = 20          # the "picks" = the 20 cheapest stocks that pass the quality checks
KEEP_ROWS = 60      # how many rows to save each day
FIELDS = ["rank", "ticker", "name", "industry", "peer_group", "peer_type", "peer_count", "price",
          "forward_pe", "industry_median_fwd_pe", "fwd_pe_vs_median", "pe", "pb", "ev_ebitda",
          "fcf_yield", "roe", "value_score", "debt_to_equity", "vs_52wk_high_pct"]


def fill_prices(tickers, date):
    """Closing price of each ticker on (or just before) `date`, from Yahoo. Returns {ticker: price}."""
    import yfinance as yf
    tickers = list(tickers)
    start = pd.Timestamp(date) - pd.Timedelta(days=7)
    end = pd.Timestamp(date) + pd.Timedelta(days=1)
    df = yf.download(tickers, start=start, end=end, auto_adjust=False, progress=False)
    close = df["Close"]
    if isinstance(close, pd.Series):          # a single ticker comes back as a Series
        close = close.to_frame(tickers[0])
    out = {}
    for t in tickers:
        if t in close.columns:
            s = close[t].dropna()
            if len(s):
                out[t] = float(s.iloc[-1])
    return out


def pick_history(out_dir, price_fn=fill_prices):
    """[(date, {ticker: price})] - the top-20 of every saved file, oldest first.
    A file with no price column (e.g. a list recreated from tickers) gets its prices looked up once
    and saved back into the file, so the lookup is not repeated."""
    hist = []
    for f in sorted(glob.glob(os.path.join(out_dir, "value_screen_*.csv"))):
        m = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(f))
        if not m:
            continue
        d = pd.read_csv(f)
        if "value_score" in d.columns:
            d = d.sort_values("value_score")
        top = d.head(TOP_N).copy()
        if "price" not in top.columns or top["price"].isna().any():
            try:
                found = price_fn(top["ticker"], m.group(1))
                top["price"] = top["ticker"].map(found).where(top["ticker"].isin(found), top.get("price"))
                full = d.copy()
                full["price"] = full["ticker"].map(found).where(full["ticker"].isin(found), full.get("price"))
                full.to_csv(f, index=False)
            except Exception as e:
                print(f"Could not look up prices for {os.path.basename(f)}: {e}")
                if "price" not in top.columns:
                    top["price"] = np.nan
        hist.append((m.group(1), dict(zip(top["ticker"], top["price"]))))
    return hist


def px_on(series, date):
    s = series.loc[:pd.Timestamp(date)].dropna()
    return float(s.iloc[-1]) if len(s) else None


def bench_closes(start):
    """Daily closes for SPY (S&P 500) and RSP (equal-weight S&P 500), or None if the download fails."""
    try:
        import yfinance as yf
        end = (pd.Timestamp.today() + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        df = yf.download(["SPY", "RSP"], start=start, end=end, auto_adjust=False, progress=False)
        c = df["Close"].dropna(how="all")
        if getattr(c.index, "tz", None) is not None:
            c.index = c.index.tz_localize(None)
        return c
    except Exception as e:
        print("Could not download SPY/RSP:", e)
        return None


def list_performance(hist, now_prices, closes, today, names=None):
    """For each saved pick list: average price change since then, next to SPY and RSP."""
    rows = []
    for date, members in hist:
        rets, detail = [], []
        for rank, (t, p0) in enumerate(members.items(), 1):
            p1 = now_prices.get(t)
            ok = bool(p0 and p1 and p0 > 0 and p1 > 0 and np.isfinite(p0) and np.isfinite(p1))
            if ok:
                rets.append(p1 / p0 - 1)
            detail.append({"rank": rank, "ticker": t, "name": (names or {}).get(t),
                           "price_then": _clean(p0), "price_now": _clean(p1),
                           "change": _clean(p1 / p0 - 1) if ok else None})
        row = {"date": date, "picks": len(members), "priced": len(rets),
               "days": (pd.Timestamp(today) - pd.Timestamp(date)).days,
               "avg_change": _clean(float(np.mean(rets))) if rets else None, "SPY": None, "RSP": None,
               "members": detail}
        if closes is not None:
            for b in ("SPY", "RSP"):
                if b in closes.columns:
                    a, z = px_on(closes[b], date), px_on(closes[b], today)
                    row[b] = _clean(z / a - 1) if a and z else None
        rows.append(row)
    return rows


def publish(pool, ranked, raw, today, out_dir, bench_fn=bench_closes, price_fn=fill_prices):
    os.makedirs(out_dir, exist_ok=True)
    # how each stock's forward P/E compares with the MEDIAN of its industry peers
    med = pool.groupby("peer_group")["forward_pe"].median()
    ranked = ranked.copy().reset_index(drop=True)
    ranked["rank"] = ranked.index + 1
    ranked["industry_median_fwd_pe"] = ranked["peer_group"].map(med)
    ranked["fwd_pe_vs_median"] = ranked["forward_pe"] / ranked["industry_median_fwd_pe"] - 1
    top = ranked.head(KEEP_ROWS)
    top.to_csv(os.path.join(out_dir, f"value_screen_{today}.csv"), index=False)

    hist = pick_history(out_dir, price_fn)
    now = set(hist[-1][1]) if hist else set()
    before = set(hist[-2][1]) if len(hist) > 1 else None
    rows = []
    for _, r in top.iterrows():
        row = {k: _clean(r[k]) for k in FIELDS if k in top.columns}
        if row["rank"] <= TOP_N:
            s = current_streak(hist, row["ticker"])
            if s:
                row["in_top_since"], row["price_then"] = s[0], _clean(s[1])
        rows.append(row)

    now_prices = {}
    for t, p in zip(raw["ticker"], pd.to_numeric(raw["price"], errors="coerce")):
        if pd.notna(p):
            now_prices[t] = float(p)
    names = {t: n for t, n in zip(raw["ticker"], raw["name"])} if "name" in raw.columns else {}
    closes = bench_fn(pd.Timestamp(hist[0][0]) - pd.Timedelta(days=10)) if (hist and bench_fn) else None
    payload = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "as_of": today, "scanned": int(len(raw)), "complete": int(len(pool)), "passed": int(len(ranked)),
        "top_n": TOP_N,
        "changes": None if before is None else {"entered": sorted(now - before), "left": sorted(before - now)},
        "rows": rows,
        "lists": list(reversed(list_performance(hist, now_prices, closes, today, names))),
    }
    with open(os.path.join(out_dir, "value_latest.json"), "w") as f:
        json.dump(payload, f, separators=(",", ":"))
    return payload


def main():
    import value_screener as v
    tickers = v.get_sp500_tickers()
    rows = []
    for i, t in enumerate(tickers, 1):
        try:
            rows.append(v.fetch_stock(t))
        except Exception as e:
            print(f"Skipped {t}: {e}")
        if i % 25 == 0:
            print(f"{i}/{len(tickers)} stocks fetched...")
        time.sleep(0.3)
    raw = pd.DataFrame(rows)
    if len(raw) < 0.7 * len(tickers):
        sys.exit(f"Only {len(raw)} of {len(tickers)} stocks downloaded from Yahoo, so the site was not updated.")
    pool = v.score_stocks(raw)
    if len(pool) < 0.3 * len(tickers):
        sys.exit(f"Only {len(pool)} stocks had complete data (Yahoo may be blocking us), so the site was not updated.")
    ranked = pool[pool["passed"]].sort_values("value_score").reset_index(drop=True)
    today = str(pd.Timestamp.today().date())
    p = publish(pool, ranked, raw, today, OUT)
    print(f"Published value screen: {p['passed']} passed; top 20 changes: {p['changes']}")


if __name__ == "__main__":
    main()
