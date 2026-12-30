"""
Extra numbers for the stocks shown on the site, looked up from Yahoo Finance one stock at a time:
  div_yield      dividends paid in a year, as a share of the price (0 = pays none)
  payout_ratio   dividends as a share of the company's earnings (above 1 = pays out more than it earned)
  forward_pe     (Buffett page) price divided by the profit analysts expect over the next 12 months
  earnings_change (Buffett page) expected profit per share over the next 12 months vs the last 12 months
  ret_1y, ret_2y, ret_5y  (Buffett page) how much the share price rose or fell over the last 1, 2 and 5 years
  net_cash_pct   cash minus debt, as a share of the company's stock-market value
                 (left blank for banks, insurers and other financial companies, where cash and debt mean something else)
If Yahoo fails for a stock, that stock is simply left blank. This never stops the daily run.
"""
import time


def from_info(info, price=None, forward=False):
    """Work out the three numbers from one Yahoo 'info' record."""
    rate = info.get("dividendRate")
    px = price or info.get("currentPrice") or info.get("regularMarketPrice")
    if rate and px:
        y = rate / px
    elif (info.get("trailingAnnualDividendYield") or 0) > 0:
        y = info["trailingAnnualDividendYield"]
    else:
        y = 0.0
    if y > 0.5:                      # no real stock yields 50%: treat as bad data
        y = None
    payout = info.get("payoutRatio")
    if payout is not None and not (0 <= payout < 20):
        payout = None
    net = None
    cash, debt, cap = info.get("totalCash"), info.get("totalDebt"), info.get("marketCap")
    if cash is not None and cap and info.get("sector") != "Financial Services":
        net = (cash - (debt or 0)) / cap
    out = {"div_yield": y, "payout_ratio": payout, "net_cash_pct": net}
    if forward:
        fpe = info.get("forwardPE")
        out["forward_pe"] = fpe if isinstance(fpe, (int, float)) and 0 < fpe < 1000 else None
        feps, teps = info.get("forwardEps"), info.get("trailingEps")
        chg = (feps / teps - 1) if feps is not None and teps and teps > 0 else None
        out["earnings_change"] = chg if chg is not None and abs(chg) <= 10 else None
    return out


def returns_from_series(close, years=(1, 2, 5)):
    """Share-price change over the last 1, 2 and 5 years, from a series of daily closes.
    A stock without enough history for a period gets None for that period."""
    import pandas as pd
    out = {f"ret_{y}y": None for y in years}
    close = close.dropna()
    if close.empty:
        return out
    last, end = float(close.iloc[-1]), close.index[-1]
    for y in years:
        target = end - pd.DateOffset(years=y)
        if close.index[0] > target + pd.Timedelta(days=7):
            continue
        before = close.loc[:target]
        if len(before) and before.iloc[-1] > 0:
            out[f"ret_{y}y"] = last / float(before.iloc[-1]) - 1
    return out


def fetch_returns(tickers, batch=50):
    """{ticker: {ret_1y, ret_2y, ret_5y}} from Yahoo price history (price changes only, no dividends)."""
    import pandas as pd
    import yfinance as yf
    tickers, out = list(tickers), {}
    start = pd.Timestamp.today().normalize() - pd.DateOffset(years=5) - pd.Timedelta(days=14)
    for i in range(0, len(tickers), batch):
        chunk = tickers[i:i + batch]
        try:
            df = yf.download(chunk, start=start, end=pd.Timestamp.today() + pd.Timedelta(days=1),
                             auto_adjust=False, progress=False)
            close = df["Close"]
            if isinstance(close, pd.Series):
                close = close.to_frame(chunk[0])
            if getattr(close.index, "tz", None) is not None:
                close.index = close.index.tz_localize(None)
        except Exception as e:
            print("Could not download price history for a group of stocks:", e)
            continue
        for t in chunk:
            if t in close.columns:
                out[t] = returns_from_series(close[t])
    print(f"Past returns: {len(out)} of {len(tickers)} stocks found.")
    return out


def fetch_extras(tickers, prices=None, pause=0.3, forward=False, returns=False):
    import yfinance as yf
    prices, out, failed = prices or {}, {}, 0
    for t in tickers:
        try:
            out[t] = from_info(yf.Ticker(t).info, prices.get(t), forward)
        except Exception:
            failed += 1
        time.sleep(pause)
    print(f"Dividend and cash details: {len(out)} found, {failed} failed.")
    if returns:
        for t, r in fetch_returns(tickers).items():
            out.setdefault(t, {}).update(r)
    return out
