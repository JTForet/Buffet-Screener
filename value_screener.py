# =====================================================================
# STAGE 1, VERSION 2: VALUE SCREENER
#
# What's new compared to v1:
#   1. Uses FORWARD P/E (based on analysts' earnings estimates) in the
#      score, and filters out companies whose earnings are expected to drop.
#   2. Ranks each stock against its narrow INDUSTRY peers (e.g. "Specialty
#      Industrial Machinery") instead of a broad sector (e.g. "Industrials").
#   3. Scans all ~500 S&P 500 stocks by default.
#   4. Saves dated results files and (in Colab) downloads them to your computer.
#   5. Prints a check on the 4 stocks Fidelity did not rate undervalued.
#
# HOW TO RUN IN GOOGLE COLAB:
#   Cell 1 (run first, wait for it to finish):   !pip install yfinance lxml
#   Cell 2: paste this whole file, then click the play button.
#   A full scan takes roughly 10-15 minutes. Leave the tab open.
# =====================================================================

import datetime
import io
import time

import numpy as np
import pandas as pd
import requests
import yfinance as yf

# ---------- SETTINGS YOU CAN CHANGE ----------
MAX_STOCKS = None               # None = scan all ~500. Use a number like 100 for a quick test run.
MIN_MARKET_CAP = 2e9            # ignore companies worth less than $2 billion
MAX_DEBT_TO_EQUITY = 150        # Yahoo reports this as a percent: 150 means debt is 1.5x equity
MIN_ROE = 0.08                  # require at least 8% return on equity
MAX_FORWARD_TO_TRAILING = 1.10  # earnings-drop warning: see the note in score_stocks() below
MIN_PEERS = 5                   # an industry needs at least this many stocks to be used as a peer group
TOP_N = 20                      # how many top results to show
CHECK_TICKERS = ["XYL", "EMR", "IEX", "NVR"]  # stocks to report on at the end

# Industries excluded because they're commodity- or interest-rate-driven cyclicals: demand is
# highly price-sensitive and the product itself is largely fungible (steel is steel, a house is
# a house), so buyers shop mostly on price and reported earnings swing hard with commodity
# prices or interest rates. This makes trailing valuation ratios misleading -- a stock can look
# "cheap" right at the peak of its earnings cycle, just before profits fall. Branded/differentiated
# equipment makers (e.g. Caterpillar, John Deere) are deliberately kept IN, since they compete on
# product and dealer network, not just price. Validated against 14 years of backtesting -- see
# value_backtest_v3.py. This list is a judgment call, not something derived from the data.
EXCLUDE_INDUSTRIES = [
    # Each line lists the GICS/Wikipedia name (used in the backtest, which pulls from Wikipedia)
    # alongside Yahoo Finance's own, different taxonomy name (used here, since this script pulls
    # from Yahoo) -- confirmed by checking real tickers on Yahoo Finance directly. Yahoo's name
    # is the one that actually matters for this script; the GICS name is kept too in case Yahoo
    # changes its labels or a ticker reports differently.
    "Homebuilding", "Residential Construction",
    "Automobile Manufacturers", "Auto Manufacturers",
    "Auto Parts & Equipment", "Automotive Parts & Equipment", "Auto Parts",
    "Steel",
    "Fertilizers & Agricultural Chemicals", "Agricultural Inputs",
    "Agricultural Products & Services", "Farm Products",
    "Oil & Gas Exploration & Production", "Oil & Gas E&P",
    "Oil & Gas Equipment & Services",
    "Oil & Gas Refining & Marketing",
    "Oil & Gas Integrated",  # added in v5 (Dec 2026): oil majors like CVX/XOM; earnings track oil prices
    "Oil & Gas Drilling",
    "Copper",
    "Aluminum",
    "Diversified Metals & Mining", "Other Industrial Metals & Mining",
    "Airlines", "Passenger Airlines",
]
# ---------------------------------------------

NUMBER_COLS = ["price", "market_cap", "pe", "forward_pe", "pb", "ev_ebitda",
               "fcf_yield", "debt_to_equity", "roe", "high_52w", "avg_200d"]


def get_sp500_tickers():
    """Downloads the current list of S&P 500 stock symbols from Wikipedia."""
    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    html = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30).text
    table = pd.read_html(io.StringIO(html))[0]
    return [t.replace(".", "-") for t in table["Symbol"]]  # Yahoo writes BRK.B as BRK-B


def fetch_stock(ticker):
    """Pulls the numbers we care about for one stock from Yahoo Finance (retries once)."""
    for attempt in range(2):
        try:
            info = yf.Ticker(ticker).info
            break
        except Exception:
            if attempt == 1:
                raise
            time.sleep(2)

    market_cap = info.get("marketCap")
    free_cash_flow = info.get("freeCashflow")
    return {
        "ticker": ticker,
        "name": info.get("shortName"),
        "sector": info.get("sector") or "Unknown",
        "industry": info.get("industry") or "Unknown",
        "price": info.get("currentPrice"),
        "market_cap": market_cap,
        "pe": info.get("trailingPE"),           # price / LAST 12 months of earnings
        "forward_pe": info.get("forwardPE"),    # price / analysts' estimate of NEXT 12 months of earnings
        "pb": info.get("priceToBook"),          # price / book value
        "ev_ebitda": info.get("enterpriseToEbitda"),  # total company value / operating profit
        "fcf_yield": (free_cash_flow / market_cap) if free_cash_flow and market_cap else None,
        "debt_to_equity": info.get("debtToEquity"),
        "roe": info.get("returnOnEquity"),
        "high_52w": info.get("fiftyTwoWeekHigh"),
        "avg_200d": info.get("twoHundredDayAverage"),
    }


def score_stocks(df):
    """
    Step A: rank every stock against its peers on how cheap it is.
    Step B: mark which stocks pass the quality checks.
    Returns one table with everything; the 'passed' column says who made the cut.
    """
    df = df.copy()
    df[NUMBER_COLS] = df[NUMBER_COLS].apply(pd.to_numeric, errors="coerce")
    df = df.replace([np.inf, -np.inf], np.nan)
    df["debt_to_equity"] = df["debt_to_equity"].fillna(0)  # no debt figure usually means no debt

    # Only stocks with all valuation numbers present and positive can be compared fairly
    needed = ["pe", "forward_pe", "pb", "ev_ebitda", "fcf_yield", "market_cap", "roe"]
    pool = df.dropna(subset=needed)
    pool = pool[(pool["pe"] > 0) & (pool["forward_pe"] > 0) & (pool["pb"] > 0)
                & (pool["ev_ebitda"] > 0) & (pool["fcf_yield"] > 0)].copy()

    # Drop commodity/interest-rate-driven cyclicals (homebuilders, steel, autos, oil & gas, etc.)
    excluded = pool[pool["industry"].isin(EXCLUDE_INDUSTRIES)]
    if not excluded.empty:
        print(f"Excluded {len(excluded)} cyclical/commodity stocks: {', '.join(excluded['ticker'])}")
    pool = pool[~pool["industry"].isin(EXCLUDE_INDUSTRIES)].copy()

    # Sanity check: flag any exclusion-list name that matched nothing, in case Yahoo renames an
    # industry again in the future. Only checked on a full scan, since a partial/sample run
    # (MAX_STOCKS set) can legitimately miss an industry just by chance.
    if MAX_STOCKS is None:
        matched = set(excluded["industry"].unique())
        unmatched = [name for name in EXCLUDE_INDUSTRIES if name not in matched]
        if unmatched:
            print(f"NOTE: these exclusion-list names matched nothing this run (may be fine, or may")
            print(f"      mean Yahoo renamed the industry again): {', '.join(unmatched)}")

    # ---- Step A: rank against peers ----
    # Use the narrow industry if it has enough stocks, otherwise fall back to the broad sector.
    industry_size = pool.groupby("industry")["ticker"].transform("count")
    use_industry = (industry_size >= MIN_PEERS) & (pool["industry"] != "Unknown")
    pool["peer_type"] = np.where(use_industry, "industry", "sector")
    pool["peer_group"] = np.where(use_industry, pool["industry"], pool["sector"])

    groups = pool.groupby(["peer_type", "peer_group"])
    pool["peer_count"] = groups["ticker"].transform("count")
    # Each rank runs from 0 (cheapest among peers) to 1 (priciest among peers)
    pool["rank_fwd_pe"] = groups["forward_pe"].rank(pct=True)
    pool["rank_pb"] = groups["pb"].rank(pct=True)
    pool["rank_ev_ebitda"] = groups["ev_ebitda"].rank(pct=True)
    pool["rank_fcf"] = groups["fcf_yield"].rank(pct=True, ascending=False)  # higher yield = cheaper
    pool["value_score"] = pool[["rank_fwd_pe", "rank_pb", "rank_ev_ebitda", "rank_fcf"]].mean(axis=1)

    # ---- Step B: quality checks (True = passes) ----
    pool["ok_size"] = pool["market_cap"] >= MIN_MARKET_CAP
    pool["ok_roe"] = pool["roe"] >= MIN_ROE
    pool["ok_debt"] = pool["debt_to_equity"] <= MAX_DEBT_TO_EQUITY
    # EARNINGS-DROP CHECK: forward P/E divided by trailing P/E is above 1 when analysts expect
    # earnings to FALL. A limit of 1.10 allows an expected drop of up to about 9%.
    pool["ok_earnings_trend"] = (pool["forward_pe"] / pool["pe"]) <= MAX_FORWARD_TO_TRAILING
    checks = ["ok_size", "ok_roe", "ok_debt", "ok_earnings_trend"]
    pool["passed"] = pool[checks].all(axis=1)

    # Extra context (not used in the score)
    pool["vs_52wk_high_pct"] = (pool["price"] / pool["high_52w"] - 1) * 100
    pool["vs_200day_avg_pct"] = (pool["price"] / pool["avg_200d"] - 1) * 100
    return pool


def check_watchlist(pool, raw, ranked):
    """Reports what happened to the stocks you asked about."""
    print(f"\nWATCHLIST CHECK: {', '.join(CHECK_TICKERS)}")
    labels = {"ok_size": "too small", "ok_roe": "low return on equity",
              "ok_debt": "too much debt", "ok_earnings_trend": "earnings expected to drop"}
    raw_tickers, pool_tickers = set(raw["ticker"]), set(pool["ticker"])
    raw_industry = raw.set_index("ticker")["industry"] if "ticker" in raw.columns else {}
    for t in CHECK_TICKERS:
        if t not in raw_tickers:
            print(f"  {t}: not scanned (it wasn't in the stocks fetched this run)")
        elif t not in pool_tickers:
            industry = raw_industry.get(t) if hasattr(raw_industry, "get") else None
            if industry in EXCLUDE_INDUSTRIES:
                print(f"  {t}: EXCLUDED (cyclical/commodity industry: {industry})")
            else:
                print(f"  {t}: skipped (missing or negative valuation data on Yahoo)")
        else:
            row = pool[pool["ticker"] == t].iloc[0]
            numbers = f"trailing P/E {row['pe']:.1f}, forward P/E {row['forward_pe']:.1f}"
            failed = [labels[c] for c in labels if not row[c]]
            if failed:
                print(f"  {t}: FILTERED OUT ({', '.join(failed)}); {numbers}")
            else:
                position = int(ranked.index[ranked["ticker"] == t][0]) + 1
                print(f"  {t}: STILL SELECTED, #{position} of {len(ranked)}; {numbers}; "
                      f"compared against {int(row['peer_count'])} {row['peer_type']} peers")


def main():
    today = datetime.date.today().isoformat()
    tickers = get_sp500_tickers()
    if MAX_STOCKS:
        tickers = pd.Series(tickers).sample(min(MAX_STOCKS, len(tickers)), random_state=1).tolist()

    rows = []
    for i, ticker in enumerate(tickers, 1):
        try:
            rows.append(fetch_stock(ticker))
        except Exception as error:
            print(f"Skipped {ticker}: {error}")
        if i % 25 == 0:
            print(f"{i}/{len(tickers)} stocks fetched...")
        time.sleep(0.3)  # small pause so Yahoo doesn't block us

    raw = pd.DataFrame(rows)
    pool = score_stocks(raw)
    ranked = pool[pool["passed"]].sort_values("value_score").reset_index(drop=True)

    show = ["ticker", "name", "industry", "price", "pe", "forward_pe", "pb", "ev_ebitda",
            "fcf_yield", "roe", "vs_52wk_high_pct", "value_score", "peer_count"]
    print(f"\nFetched {len(raw)} stocks; {len(pool)} had complete valuation data; "
          f"{len(ranked)} passed the quality checks.")
    print(f"\nTop {TOP_N} cheapest vs. their industry peers:\n")
    print(ranked[show].head(TOP_N).round(3).to_string(index=False))

    check_watchlist(pool, raw, ranked)

    # Save dated files. Colab deletes files when your session ends, so we also try to download them.
    results_file = f"value_screen_{today}.csv"
    raw_file = f"raw_data_{today}.csv"
    ranked.to_csv(results_file, index=False)
    raw.to_csv(raw_file, index=False)
    print(f"\nSaved {results_file} and {raw_file}.")
    try:
        from google.colab import files
        files.download(results_file)
        files.download(raw_file)
    except Exception:
        pass  # not running in Colab, or the download was blocked; files are still saved


if __name__ == "__main__":
    main()