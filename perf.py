"""
Shared helpers used by both daily runners:
  clean()             turns numpy/pandas values into plain JSON-safe values (NaN becomes null)
  bench_closes()      daily closes for SPY (S&P 500) and RSP (equal-weight S&P 500)
  list_performance()  scores each saved list of picks against those two benchmarks
"""
import numpy as np
import pandas as pd


def clean(v):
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
    """For each saved pick list: average price change since then, next to SPY and RSP.
    hist = [(date, {ticker: price_then})], oldest first."""
    rows = []
    for date, members in hist:
        rets, detail = [], []
        for rank, (t, p0) in enumerate(members.items(), 1):
            p1 = now_prices.get(t)
            ok = bool(p0 and p1 and p0 > 0 and p1 > 0 and np.isfinite(p0) and np.isfinite(p1))
            if ok:
                rets.append(p1 / p0 - 1)
            detail.append({"rank": rank, "ticker": t, "name": (names or {}).get(t),
                           "price_then": clean(p0), "price_now": clean(p1),
                           "change": clean(p1 / p0 - 1) if ok else None})
        row = {"date": date, "picks": len(members), "priced": len(rets),
               "days": (pd.Timestamp(today) - pd.Timestamp(date)).days,
               "avg_change": clean(float(np.mean(rets))) if rets else None, "SPY": None, "RSP": None,
               "members": detail}
        if closes is not None:
            for b in ("SPY", "RSP"):
                if b in closes.columns:
                    a, z = px_on(closes[b], date), px_on(closes[b], today)
                    row[b] = clean(z / a - 1) if a and z else None
        rows.append(row)
    return rows
