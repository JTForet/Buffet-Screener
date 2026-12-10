"""
BUFFETT SCREENER  (standalone)
==============================
Finds high-quality businesses and tells you the price at which they become a
bargain, using up to 10 years of SEC filings (EDGAR).

HOW TO RUN IN GOOGLE COLAB
  1. Paste this whole file into one cell.
  2. Put your name + email in SEC_USER_AGENT below (the SEC requires it).
  3. First run: leave TEST_LIMIT = 30 (a quick trial on 30 companies).
     Then set TEST_LIMIT = None for the full S&P 500 (first run ~10-15 min,
     later runs are fast because filings are cached).

WHAT IT CHECKS (all numbers come from 10-K filings, thresholds are editable)
  1. Returns on capital: ROIC >= 15% in most years (banks/insurers: ROE >= 12%)
  2. Stable operating margins (never negative, wobble <= 5 points)
  3. Earnings consistency: profitable in >= 90% of years
  4. Owner earnings (net income + D&A - capex) positive and not shrinking
  5. Debt payable from ~4 years of owner earnings
  6. Price: a conservative 10-year DCF on owner earnings -> intrinsic value,
     margin of safety, and the "buy below" price.

VERDICTS
  BUY ZONE          passes tests 1-5 AND price is >= 25% below intrinsic value
  WATCH             passes tests 1-5, price too high -> wait for the buy-below price
  CHEAP BUT FLAWED  fails exactly one of tests 1-5 but is >= 25% below value
  DATA CHECK        implausible numbers (e.g. owner-earnings yield > 30%): inspect by hand
  debt_est = True   means the filing's debt tag wasn't found and debt was estimated from
                    interest expense; verify those by hand.

Educational tool, not investment advice. Every intrinsic value is an estimate.
"""
import os, json, time, math
from io import StringIO
import numpy as np
import pandas as pd
import requests

# =============================== SETTINGS ===================================
SEC_USER_AGENT = "Your Name your.email@example.com"   # <-- EDIT THIS

TEST_LIMIT = 30            # None = whole S&P 500
INCLUDE_FINANCIALS = True  # banks/insurers/brokers are scored on ROE (ROIC, margin and debt tests don't fit them).
                           # Payment networks, exchanges, ratings agencies and insurance brokers (Visa, Mastercard,
                           # S&P Global, Moody's...) are ordinary operating businesses and are always scored normally.
RUN_LIVE = True            # screen using today's prices
RUN_BACKTEST = True        # "what would we have picked" test
BACKTEST_YEARS = list(range(2014, 2026))   # picks made on June 30 of each year (SEC data starts ~2009)
HORIZONS = [3, 5, 10]      # years to hold. NOTE: 10-yr only has ~3 start years (2014-2016), 5-yr ~8.

# --- quality thresholds ---
MIN_YEARS = 5              # need at least this many annual filings
MAX_YEARS = 10             # look back at most this many
ROIC_MIN = 0.15
ROE_MIN_FINANCIALS = 0.12
ROIC_YEARS_FRAC = 0.70     # share of years that must clear the ROIC bar
OPM_STD_MAX = 0.05         # operating-margin wobble (std dev), in fractions
NI_POS_FRAC = 0.90
OE_POS_FRAC = 0.80
USE_DEBT_TEST = True
DEBT_TO_OE_MAX = 4.0       # total debt / average recent owner earnings
QUALITY_MAX_MISSES = 0     # how many of tests 1-5 may fail and still count as "quality"

# --- valuation assumptions ---
DISCOUNT_RATE = 0.09
TERMINAL_GROWTH = 0.025
GROWTH_CAP = 0.05          # never assume more than this growth
DEFAULT_GROWTH = 0.03      # used when history is too short to measure growth
MOS_REQUIRED = 0.25        # margin of safety for BUY ZONE
MAX_PLAUSIBLE_OE_YIELD = 0.30   # above this the result is flagged DATA CHECK instead of trusted

CACHE_DIR = "/content/sec_cache" if os.path.isdir("/content") else "sec_cache"
OUTPUT_DIR = "/content" if os.path.isdir("/content") else "."
# ============================================================================

# metric -> (candidate XBRL tags in priority order, 'flow' or 'instant', unit)
TAGS = {
    "revenue": (["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                 "RevenueFromContractWithCustomerIncludingAssessedTax",
                 "SalesRevenueNet", "SalesRevenueGoodsNet"], "flow", "USD"),
    "op_income": (["OperatingIncomeLoss"], "flow", "USD"),
    "net_income": (["NetIncomeLoss", "ProfitLoss"], "flow", "USD"),
    "pretax": (["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
               "flow", "USD"),
    "tax": (["IncomeTaxExpenseBenefit"], "flow", "USD"),
    "cfo": (["NetCashProvidedByUsedInOperatingActivities",
             "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"], "flow", "USD"),
    "capex": (["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"], "flow", "USD"),
    "da": (["DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
            "DepreciationAmortizationAndAccretionNet"], "flow", "USD"),
    "interest": (["InterestExpense", "InterestExpenseDebt"], "flow", "USD"),
    "shares": (["WeightedAverageNumberOfDilutedSharesOutstanding"], "flow", "shares"),
    "equity": (["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
               "instant", "USD"),
    "debt_nc": (["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"], "instant", "USD"),
    "debt_total": (["LongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
                    "DebtLongtermAndShorttermCombinedAmount"], "instant", "USD"),
    "debt_cur": (["LongTermDebtCurrent", "DebtCurrent"], "instant", "USD"),
    "cash": (["CashAndCashEquivalentsAtCarryingValue",
              "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"], "instant", "USD"),
}
ALL_TAGS = {t: (m, u) for m, (tags, _k, u) in TAGS.items() for t in tags}
TEST_NAMES = {"t1": "returns on capital", "t2": "margin stability", "t3": "earnings consistency",
              "t4": "owner earnings", "t5": "debt"}


# ============================ DATA ACCESS ===================================
def _http_get(url, headers, tries=4):
    for i in range(tries):
        try:
            r = requests.get(url, headers=headers, timeout=60)
            if r.status_code == 404:
                return None
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** i)
                continue
            r.raise_for_status()
            return r
        except requests.RequestException:
            time.sleep(2 ** i)
    return None


def get_universe():
    """S&P 500 list (ticker, name, sector) from Wikipedia."""
    r = _http_get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", {"User-Agent": SEC_USER_AGENT})
    if r is None:
        raise RuntimeError("Could not download the S&P 500 list from Wikipedia.")
    t = pd.read_html(StringIO(r.text))[0]
    out = pd.DataFrame({"ticker": t["Symbol"].str.replace(".", "-", regex=False),
                        "name": t["Security"], "sector": t["GICS Sector"],
                        "sub_industry": t["GICS Sub-Industry"] if "GICS Sub-Industry" in t else ""})
    return out


# Financial sub-industries whose balance sheet IS the business (scored on ROE, no margin/debt tests).
BALANCE_SHEET_SUBS = {
    "Diversified Banks", "Regional Banks", "Investment Banking & Brokerage",
    "Asset Management & Custody Banks", "Consumer Finance", "Multi-Sector Holdings",
    "Property & Casualty Insurance", "Life & Health Insurance", "Multi-line Insurance", "Reinsurance",
    "Commercial & Residential Mortgage Finance", "Diversified Financial Services", "Thrifts & Mortgage Finance",
}


def is_balance_sheet_fin(sector, sub):
    """True for banks/insurers/brokers. Visa, Mastercard, exchanges, ratings agencies are NOT (they're operating businesses).
    If the sub-industry is unknown, any Financials-sector company is treated as balance-sheet."""
    if sector != "Financials":
        return False
    return (sub in BALANCE_SHEET_SUBS) if isinstance(sub, str) and sub else True


def get_cik_map():
    r = _http_get("https://www.sec.gov/files/company_tickers.json", {"User-Agent": SEC_USER_AGENT})
    if r is None:
        raise RuntimeError("Could not download the SEC ticker->CIK list.")
    return {v["ticker"].upper(): int(v["cik_str"]) for v in r.json().values()}


def fetch_companyfacts(cik):
    """Raw SEC 'company facts' JSON for one company (all XBRL facts ever filed)."""
    r = _http_get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
                  {"User-Agent": SEC_USER_AGENT})
    time.sleep(0.15)  # SEC asks for <= 10 requests/second
    return None if r is None else r.json()


def _slim(raw):
    """Keep only the tags we need, only 10-K rows."""
    out = {}
    gaap = (raw or {}).get("facts", {}).get("us-gaap", {})
    for tag, (_m, unit) in ALL_TAGS.items():
        rows = gaap.get(tag, {}).get("units", {}).get(unit, [])
        keep = [[r.get("start"), r["end"], r["val"], r["filed"]] for r in rows
                if str(r.get("form", "")).startswith("10-K") and "end" in r and "filed" in r]
        if keep:
            out[tag] = keep
    return out


def load_facts(ticker, cik, max_age_days=30):
    """Slimmed facts for a ticker, cached on disk. Returns {tag: [(start,end,val,filed),...]} or None."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, f"{ticker}.json")
    slim = None
    if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < max_age_days * 86400:
        with open(path) as f:
            slim = json.load(f)
    else:
        raw = fetch_companyfacts(cik)
        if raw is None:
            return None
        slim = _slim(raw)
        with open(path, "w") as f:
            json.dump(slim, f)
    return {tag: [(pd.Timestamp(s) if s else None, pd.Timestamp(e), v, pd.Timestamp(fl))
                  for s, e, v, fl in rows] for tag, rows in slim.items()}


def download_prices(tickers, start, end):
    """{ticker: DataFrame(Close, AdjClose, Splits)}; Close is split-adjusted, AdjClose also dividend-adjusted."""
    import yfinance as yf
    out = {}
    tickers = list(tickers)
    for i in range(0, len(tickers), 100):
        chunk = tickers[i:i + 100]
        try:
            df = yf.download(chunk, start=start, end=end, auto_adjust=False, actions=True,
                             group_by="ticker", threads=True, progress=False)
        except Exception as e:
            print("  price download problem:", e)
            continue
        multi = isinstance(df.columns, pd.MultiIndex)
        for t in chunk:
            try:
                sub = df[t] if multi else df
                sub = sub.dropna(subset=["Close"])
                if sub.empty:
                    continue
                idx = sub.index.tz_localize(None) if sub.index.tz is not None else sub.index
                adj = sub["Adj Close"].values if "Adj Close" in sub else sub["Close"].values
                spl = sub["Stock Splits"].fillna(0).values if "Stock Splits" in sub else np.zeros(len(sub))
                out[t] = pd.DataFrame({"Close": sub["Close"].values, "AdjClose": adj, "Splits": spl}, index=idx)
            except Exception:
                continue
    return out


# ============================= FUNDAMENTALS =================================
def _best_per_end(rows, kind, asof):
    """For each period end, the latest-filed value that was public on `asof` (no look-ahead)."""
    out = {}
    for start, end, val, filed in rows:
        if filed > asof:
            continue
        if kind == "flow":
            if start is None or not (340 <= (end - start).days <= 390):
                continue
        cur = out.get(end)
        if cur is None or filed > cur[1]:
            out[end] = (val, filed)
    return out


def build_history(facts, asof):
    """Annual table (one row per fiscal year) using only filings public on `asof`."""
    cols = {}
    for metric, (tags, kind, _u) in TAGS.items():
        merged = {}
        for tag in tags:                      # fill gaps from lower-priority tags
            for end, vf in _best_per_end(facts.get(tag, []), kind, asof).items():
                merged.setdefault(end, vf)
        cols[metric] = merged
    ends = sorted(set(cols["net_income"]) | set(cols["revenue"]) | set(cols["op_income"]))
    kept = []
    for e in ends:                            # collapse duplicate/shifted fiscal year-ends
        if kept and (e - kept[-1]).days < 300:
            kept[-1] = e
        else:
            kept.append(e)
    kept = kept[-MAX_YEARS:]
    if not kept:
        return None
    h = pd.DataFrame(index=pd.DatetimeIndex(kept))
    for metric in TAGS:
        h[metric] = [cols[metric].get(e, (np.nan, None))[0] for e in kept]
    h["shares_filed"] = [cols["shares"].get(e, (np.nan, pd.NaT))[1] for e in kept]
    return h.astype({m: float for m in TAGS})


def _split_factor(splits, after):
    """Product of stock splits that happened after `after` (to put old share counts on today's basis)."""
    if splits is None or after is None or pd.isna(after):
        return 1.0
    s = splits[(splits.index > after) & (splits > 0)]
    return float(np.prod(s.values)) if len(s) else 1.0


def evaluate(h, price, splits, is_fin):
    """Run the tests and valuation. Returns a dict, or None if there isn't enough data."""
    n = len(h)
    if n < MIN_YEARS:
        return None
    h = h.copy()
    # some filers report share counts in millions; no S&P 500 company has < 1 million shares
    h["shares"] = h["shares"].where(~(h["shares"] < 1e6), h["shares"] * 1e6)
    # --- returns on capital
    tax_rate = (h.tax / h.pretax).where(h.pretax > 0).clip(0.10, 0.35).fillna(0.21)
    nopat = h.op_income * (1 - tax_rate)
    debt = (h.debt_nc + h.debt_cur.fillna(0)).where(h.debt_nc.notna(), h.debt_total)
    # If a filer's debt tag wasn't found but it pays interest, estimate debt as interest / 5%
    # (treating "no debt data" as "no debt" would flatter companies like GM).
    debt_est = bool(pd.isna(debt.iloc[-1]) and h.interest.iloc[-1] > 0 and not is_fin)
    debt = debt.fillna(h.interest.where(h.interest > 0) / 0.05)
    invested = (h.equity + debt.fillna(0) - h.cash.fillna(0)).where(lambda s: s > 0)
    roic = nopat / invested
    roe = h.net_income / h.equity.where(h.equity > 0)
    ret, bar = (roe, ROE_MIN_FINANCIALS) if is_fin else (roic, ROIC_MIN)
    ret_ok = int((ret >= bar).sum())
    t1 = ret_ok / n >= ROIC_YEARS_FRAC
    # --- margins
    opm = h.op_income / h.revenue
    if is_fin:
        t2 = True
    else:
        o = opm.dropna()
        t2 = len(o) >= 0.8 * n and bool((o > 0).all()) and float(o.std(ddof=0)) <= OPM_STD_MAX
    # --- earnings consistency
    t3 = (h.net_income > 0).sum() / n >= NI_POS_FRAC
    # --- owner earnings
    oe = (h.net_income + h.da - h.capex).fillna(h.cfo - h.capex)
    k = min(3, n // 2)
    oe_first, oe_last = oe.iloc[:k].mean(), oe.iloc[-k:].mean()
    t4 = bool((oe > 0).sum() / n >= OE_POS_FRAC and oe_last >= oe_first and oe_last > 0)
    # --- debt
    debt_last = debt.iloc[-1]
    debt_last = 0.0 if pd.isna(debt_last) else float(debt_last)
    oe3 = oe.iloc[-3:].mean()
    if is_fin or not USE_DEBT_TEST:
        t5 = True
    else:
        t5 = bool(oe3 > 0 and debt_last <= DEBT_TO_OE_MAX * oe3) or (debt_last == 0)
    int_cov = (h.op_income.iloc[-1] / h.interest.iloc[-1]) if h.interest.iloc[-1] and h.interest.iloc[-1] > 0 else np.nan
    # --- valuation (DCF on owner earnings, then margin of safety)
    iv_ps = mos = buy_below = oe_yield = g = np.nan
    sh = h.shares.iloc[-1]
    if oe3 > 0 and sh and sh > 0 and price and price > 0:
        if n >= 6 and oe_first > 0 and oe_last > 0:
            g = (oe_last / oe_first) ** (1.0 / (n - k)) - 1
        else:
            g = DEFAULT_GROWTH
        g = float(np.clip(g, 0.0, GROWTH_CAP))
        r, tg = DISCOUNT_RATE, TERMINAL_GROWTH
        f, pv = oe3, 0.0
        for t in range(1, 11):
            f *= 1 + g
            pv += f / (1 + r) ** t
        pv += f * (1 + tg) / (r - tg) / (1 + r) ** 10
        shares_now = sh * _split_factor(splits, h.shares_filed.iloc[-1])
        iv_ps = pv / shares_now
        mos = 1 - price / iv_ps
        buy_below = iv_ps * (1 - MOS_REQUIRED)
        oe_yield = oe3 / (price * shares_now)
    tests = {"t1": t1, "t2": t2, "t3": t3, "t4": bool(t4), "t5": t5}
    failed = [TEST_NAMES[k_] for k_, v in tests.items() if not v]
    misses = len(failed)
    cheap = (not pd.isna(mos)) and mos >= MOS_REQUIRED
    if not pd.isna(oe_yield) and oe_yield > MAX_PLAUSIBLE_OE_YIELD:
        verdict = "DATA CHECK"   # a 30%+ owner-earnings yield on an S&P 500 stock means bad input data
    elif misses <= QUALITY_MAX_MISSES and cheap:
        verdict = "BUY ZONE"
    elif misses <= QUALITY_MAX_MISSES and not pd.isna(mos):
        verdict = "WATCH"
    elif misses == 1 and cheap:
        verdict = "CHEAP BUT FLAWED"
    else:
        verdict = "-"
    return {
        "years": n, "last_fy_end": h.index[-1].date(), "price": price,
        "ret_metric": "ROE" if is_fin else "ROIC",
        "ret_median": float(ret.median()) if ret.notna().any() else np.nan,
        "ret_years_ok": f"{ret_ok}/{n}",
        "op_margin": float(opm.mean()) if opm.notna().any() else np.nan,
        "margin_wobble": float(opm.std(ddof=0)) if opm.notna().sum() > 1 else np.nan,
        "owner_earnings_m": oe3 / 1e6, "oe_growth_used": g, "oe_yield": oe_yield,
        "debt_to_oe": (debt_last / oe3) if oe3 and oe3 > 0 else np.nan, "int_coverage": int_cov,
        "intrinsic_value": iv_ps, "margin_of_safety": mos, "buy_below": buy_below,
        "pct_above_buy_below": (price / buy_below - 1) if buy_below and not pd.isna(buy_below) else np.nan,
        "tests_passed": 5 - misses, "failed": ", ".join(failed), "debt_est": debt_est, "verdict": verdict,
    }


# ============================== SCREEN / BACKTEST ===========================
def prepare(limit=None):
    uni = get_universe()
    if "sub_industry" not in uni:
        uni["sub_industry"] = ""
    if not INCLUDE_FINANCIALS:
        uni = uni[~uni.apply(lambda r: is_balance_sheet_fin(r["sector"], r["sub_industry"]), axis=1)]
    if limit:
        uni = uni.iloc[:limit]
    ciks = get_cik_map()
    uni = uni[uni["ticker"].str.upper().isin(ciks)].copy()
    uni["cik"] = uni["ticker"].str.upper().map(ciks)
    uni = uni.drop_duplicates("cik").reset_index(drop=True)   # one row per company (e.g. GOOGL, not GOOG too)
    facts = {}
    for i, t in enumerate(uni["ticker"]):
        if i % 50 == 0:
            print(f"  loading filings {i}/{len(uni)} ...")
        f = load_facts(t, ciks[t.upper()])
        if f:
            facts[t] = f
    uni = uni[uni["ticker"].isin(facts)].reset_index(drop=True)
    return uni, facts


def screen(uni, facts, prices, asof):
    """Evaluate every company as of a date. Returns a DataFrame."""
    rows = []
    for _, u in uni.iterrows():
        t = u["ticker"]
        p = prices.get(t)
        if t not in facts or p is None:
            continue
        s = p["Close"].loc[:asof]
        if s.empty or (asof - s.index[-1]).days > 10:
            continue
        h = build_history(facts[t], asof)
        if h is None or (asof - h.index[-1]).days > 560:
            continue
        rec = evaluate(h, float(s.iloc[-1]), p["Splits"], is_balance_sheet_fin(u["sector"], u.get("sub_industry", "")))
        if rec:
            rows.append({"ticker": t, "name": u["name"], "sector": u["sector"], **rec})
    return pd.DataFrame(rows)


def _fmt(df):
    d = df.copy()
    for c in ["ret_median", "op_margin", "margin_wobble", "oe_growth_used", "oe_yield", "margin_of_safety", "pct_above_buy_below"]:
        if c in d:
            d[c] = (d[c] * 100).round(1)
    for c in ["price", "intrinsic_value", "buy_below", "owner_earnings_m", "debt_to_oe"]:
        if c in d:
            d[c] = d[c].round(1)
    return d


def run_live(uni, facts):
    today = pd.Timestamp.today().normalize()
    print(f"\nDownloading prices for {len(uni)} companies ...")
    prices = download_prices(uni["ticker"], (today - pd.Timedelta(days=900)).strftime("%Y-%m-%d"),
                             (today + pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
    res = screen(uni, facts, prices, today)
    if res.empty:
        print("No results - check the data downloads above.")
        return res
    order = {"BUY ZONE": 0, "WATCH": 1, "CHEAP BUT FLAWED": 2, "DATA CHECK": 3, "-": 4}
    res["_o"] = res["verdict"].map(order)
    res = res.sort_values(["_o", "pct_above_buy_below"], ascending=[True, True]).drop(columns="_o")
    path = os.path.join(OUTPUT_DIR, f"buffett_screen_{today.date()}.csv")
    prev = sorted(f for f in os.listdir(OUTPUT_DIR) if f.startswith("buffett_screen_") and f.endswith(".csv")
                  and f != os.path.basename(path))
    res.to_csv(path, index=False)
    cols = ["ticker", "name", "price", "buy_below", "intrinsic_value", "margin_of_safety", "pct_above_buy_below",
            "ret_metric", "ret_median", "ret_years_ok", "op_margin", "debt_to_oe", "debt_est", "oe_yield", "years"]
    print(f"\nEvaluated {len(res)} companies. Saved {path}")
    print("Counts:", res["verdict"].value_counts().to_dict())
    for v in ["BUY ZONE", "WATCH", "CHEAP BUT FLAWED", "DATA CHECK"]:
        sub = res[res["verdict"] == v]
        print(f"\n=== {v} ({len(sub)}) ===" + ("   [sorted by how close price is to the buy-below price]" if v == "WATCH" else ""))
        if len(sub):
            extra = ["failed"] if v == "CHEAP BUT FLAWED" else []
            print(_fmt(sub[cols + extra]).head(40).to_string(index=False))
    if prev:
        old = pd.read_csv(os.path.join(OUTPUT_DIR, prev[-1]))
        was = set(old.loc[old["verdict"] == "BUY ZONE", "ticker"])
        now = set(res.loc[res["verdict"] == "BUY ZONE", "ticker"])
        print(f"\nChange since {prev[-1]}: newly in BUY ZONE: {sorted(now - was) or 'none'};  dropped out: {sorted(was - now) or 'none'}")
    return res


def _px(p, col, when, tol=10):
    s = p[col].loc[:when]
    if s.empty or (when - s.index[-1]).days > tol:
        return np.nan
    return float(s.iloc[-1])


def run_backtest(uni, facts):
    print("\nDownloading price history for the backtest ...")
    start = pd.Timestamp(min(BACKTEST_YEARS) - 1, 12, 1)
    end = pd.Timestamp.today().normalize()
    prices = download_prices(list(uni["ticker"]) + ["SPY", "RSP"], start.strftime("%Y-%m-%d"), (end + pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
    last_day = max(p.index[-1] for p in prices.values())
    spy, rsp = prices.get("SPY"), prices.get("RSP")
    rows = []
    for y in BACKTEST_YEARS:
        asof = pd.Timestamp(y, 6, 30)
        res = screen(uni, facts, prices, asof)
        if res.empty:
            continue
        for h in HORIZONS:
            tgt = asof + pd.DateOffset(years=h)
            col = f"ret{h}"
            res[f"spy{h}"] = np.nan
            res[f"rsp{h}"] = np.nan
            if tgt > last_day:
                res[col] = np.nan
                continue
            r = []
            for t in res["ticker"]:
                a, b = _px(prices[t], "AdjClose", asof), _px(prices[t], "AdjClose", tgt)
                r.append(b / a - 1 if a == a and b == b and a > 0 else np.nan)
            res[col] = r
            for nm, bench in (("spy", spy), ("rsp", rsp)):
                if bench is not None:
                    a, b = _px(bench, "AdjClose", asof), _px(bench, "AdjClose", tgt)
                    res[f"{nm}{h}"] = b / a - 1 if a == a and b == b and a > 0 else np.nan
        res["year"] = y
        rows.append(res)
    if not rows:
        print("Backtest produced no data.")
        return None
    allr = pd.concat(rows, ignore_index=True)
    allr.to_csv(os.path.join(OUTPUT_DIR, "buffett_backtest_picks.csv"), index=False)
    baskets = {
        "POOL (all tested)": lambda d: d,
        "QUALITY (tests 1-5 pass)": lambda d: d[d["tests_passed"] == 5],
        "BUY ZONE (quality + 25% MoS)": lambda d: d[d["verdict"] == "BUY ZONE"],
        "CHEAP ONLY (25% MoS, any quality)": lambda d: d[d["margin_of_safety"] >= MOS_REQUIRED],
    }
    for h in HORIZONS:
        col = f"ret{h}"
        print(f"\n===== {h}-YEAR FORWARD RETURN, average per pick, picks made each June 30 =====")
        table = []
        for y, d in allr.groupby("year"):
            line = {"year": y, "SPY": d[f"spy{h}"].iloc[0], "RSP": d[f"rsp{h}"].iloc[0]}
            for name, fn in baskets.items():
                b = fn(d)[col].dropna()
                line[name] = b.mean() if len(b) else np.nan
                line[name + " #"] = len(b)
            table.append(line)
        tb = pd.DataFrame(table).dropna(subset=["POOL (all tested)"])
        if tb.empty:
            print("  (not enough elapsed time)")
            continue
        show = tb.copy()
        for c in show.columns:
            if c != "year" and not c.endswith("#"):
                show[c] = (show[c] * 100).round(1)
        print(show.to_string(index=False))
        print("\n  SUMMARY: average yearly return (%), and average gap vs things you can actually buy (percentage points).")
        print("  A positive gap means the basket beat that fund. 'beat' = number of years it did.")
        print(f"  {'':36s} {'avg %':>6s} {'vs SPY':>8s} {'vs RSP':>8s} {'beat SPY':>9s} {'beat RSP':>9s} {'picks/yr':>9s}")
        for name in baskets:
            v = tb[name].dropna()
            ix = v.index
            gs, gr = tb.loc[ix, name] - tb.loc[ix, "SPY"], tb.loc[ix, name] - tb.loc[ix, "RSP"]
            tag = "   <- reference only (can't be bought)" if name.startswith("POOL") else ""
            print(f"  {name:36s} {v.mean()*100:6.1f} {gs.mean()*100:+8.1f} {gr.mean()*100:+8.1f} "
                  f"{int((gs > 0).sum()):>6d}/{len(ix):<2d} {int((gr > 0).sum()):>6d}/{len(ix):<2d} {tb[name + ' #'].mean():9.1f}{tag}")
        print(f"  {'SPY (S&P 500, cap-weighted)':36s} {tb['SPY'].mean()*100:6.1f}")
        print(f"  {'RSP (S&P 500, equal-weighted)':36s} {tb['RSP'].mean()*100:6.1f}")
        print(f"  (Based on only {len(tb)} start years, and the {h}-year windows overlap, so the years are not independent tests.)")
    print("\nCAVEATS: the universe is TODAY's S&P 500 (companies that later failed or were dropped are missing, "
          "which flatters every basket), sectors are today's, and baskets can be tiny in some years. "
          "Treat this as a sanity check, not proof.")
    return allr


def main():
    if "your.email" in SEC_USER_AGENT:
        print("!! Edit SEC_USER_AGENT at the top with your name and email first (the SEC requires it).")
        return
    uni, facts = prepare(TEST_LIMIT)
    print(f"Universe ready: {len(uni)} companies with SEC data.")
    live = run_live(uni, facts) if RUN_LIVE else None
    bt = run_backtest(uni, facts) if RUN_BACKTEST else None
    return live, bt


if __name__ == "__main__":
    main()
