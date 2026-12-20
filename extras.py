"""
Extra numbers for the stocks shown on the site, looked up from Yahoo Finance one stock at a time:
  div_yield      dividends paid in a year, as a share of the price (0 = pays none)
  payout_ratio   dividends as a share of the company's earnings (above 1 = pays out more than it earned)
  net_cash_pct   cash minus debt, as a share of the company's stock-market value
                 (left blank for banks, insurers and other financial companies, where cash and debt mean something else)
If Yahoo fails for a stock, that stock is simply left blank. This never stops the daily run.
"""
import time


def from_info(info, price=None):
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
    return {"div_yield": y, "payout_ratio": payout, "net_cash_pct": net}


def fetch_extras(tickers, prices=None, pause=0.3):
    import yfinance as yf
    prices, out, failed = prices or {}, {}, 0
    for t in tickers:
        try:
            out[t] = from_info(yf.Ticker(t).info, prices.get(t))
        except Exception:
            failed += 1
        time.sleep(pause)
    print(f"Dividend and cash details: {len(out)} found, {failed} failed.")
    return out
