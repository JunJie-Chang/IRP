"""
Interest Rate Parity (IRP) verification framework.

Pairs analysed:
    USD/TWD, USD/JPY, EUR/USD

Data sources:
    - Spot rates  : yfinance daily close
    - US 3M T-Bill: FRED DTB3 (daily)
    - JP rate     : FRED IRSTCI01JPM156N (Call Money, monthly)
    - EUR rate    : FRED IR3TIB01EZM156N (3M Interbank, monthly)
    - TWD rate    : TEJ 初級 CP2 90D (monthly, supplied via tw_rate.xlsx)

CIP : F = S * (1 + i_d * t) / (1 + i_f * t),  t = 90/360
UIP : actual 90D %ΔS = α + β * (i_d - i_f) + ε
"""

from __future__ import annotations

import warnings
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pandas_datareader.data as web
import yfinance as yf
from scipy import stats

warnings.filterwarnings("ignore")

# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------
START = "2015-01-01"
END = "2026-05-10"
TENOR_DAYS = 90
T = TENOR_DAYS / 360.0
HORIZON_BD = 63                 # ≈ 90 calendar days in business days
PROJECT_ROOT = Path(__file__).resolve().parent
TW_RATE_XLSX = PROJECT_ROOT / "data" / "tw_rate.xlsx"
OUT_PNG = PROJECT_ROOT / "output" / "irp_results.png"
OUT_PNG.parent.mkdir(parents=True, exist_ok=True)

PAIRS = {
    "USD/TWD": dict(yf="TWD=X", fred_d="DTB3", fred_f="TW_CP2_90D",
                    quote="direct"),
    "USD/JPY": dict(yf="JPY=X", fred_d="DTB3", fred_f="IRSTCI01JPM156N",
                    quote="direct"),
    "EUR/USD": dict(yf="EURUSD=X", fred_d="IR3TIB01EZM156N", fred_f="DTB3",
                    quote="indirect"),
}

# ----------------------------------------------------------------------
# Loaders
# ----------------------------------------------------------------------
def load_spot(ticker: str) -> pd.Series:
    df = yf.download(ticker, start=START, end=END,
                     progress=False, auto_adjust=False)
    s = df["Close"]
    if isinstance(s, pd.DataFrame):
        s = s.iloc[:, 0]
    s.name = ticker
    return s.dropna()


def load_fred(series_id: str) -> pd.Series:
    df = web.DataReader(series_id, "fred", start=START, end=END)
    s = df.iloc[:, 0].dropna()
    s.name = series_id
    return s


def load_tw_cp2(path: Path) -> pd.Series:
    df = pd.read_excel(path, header=1)
    df["date"] = pd.to_datetime(df["日期"], format="%Y/%m/%d")
    s = df.set_index("date")["初級ＣＰ２－90天期"].astype(float).sort_index()
    s.name = "TW_CP2_90D"
    return s


def to_daily(monthly: pd.Series, target_index: pd.DatetimeIndex) -> pd.Series:
    """Linearly interpolate monthly series onto a daily business-day index."""
    s = monthly.copy()
    full = pd.date_range(s.index.min(), max(s.index.max(), target_index.max()),
                         freq="D")
    s = s.reindex(full).interpolate(method="time").ffill().bfill()
    return s.reindex(target_index).ffill().bfill()


# ----------------------------------------------------------------------
# Calculations
# ----------------------------------------------------------------------
def cip_frame(spot: pd.Series, i_d: pd.Series, i_f: pd.Series) -> pd.DataFrame:
    """All inputs aligned on the same daily index. i_d and i_f are annualised %."""
    df = pd.concat({"spot": spot, "i_d": i_d, "i_f": i_f}, axis=1).dropna()
    id_dec = df["i_d"] / 100.0
    if_dec = df["i_f"] / 100.0
    df["fwd_implied"] = df["spot"] * (1 + id_dec * T) / (1 + if_dec * T)
    df["fwd_premium_pct"] = (df["fwd_implied"] / df["spot"] - 1) * 100.0
    df["rate_diff_pct"] = (df["i_d"] - df["i_f"]) * T          # period rate diff in %
    df["cip_dev_pct"] = df["fwd_premium_pct"] - df["rate_diff_pct"]
    return df


def uip_regression(df: pd.DataFrame, horizon_bd: int = HORIZON_BD) -> dict:
    """%ΔS over horizon vs current period-rate-differential."""
    fut = df["spot"].shift(-horizon_bd)
    pct_change = (fut / df["spot"] - 1) * 100.0
    x = df["rate_diff_pct"]
    reg = pd.concat([x, pct_change], axis=1, keys=["x", "y"]).dropna()
    res = stats.linregress(reg["x"], reg["y"])
    return dict(
        alpha=res.intercept,
        beta=res.slope,
        r2=res.rvalue ** 2,
        pvalue=res.pvalue,
        stderr=res.stderr,
        n=len(reg),
        xy=reg,
    )


# ----------------------------------------------------------------------
# Pipeline
# ----------------------------------------------------------------------
def build_pair(label: str, cfg: dict, fred_cache: dict, tw_series: pd.Series):
    spot = load_spot(cfg["yf"])
    daily_idx = spot.index

    def get_rate(series_id):
        if series_id == "TW_CP2_90D":
            raw = tw_series
        else:
            raw = fred_cache[series_id]
        if raw.index.inferred_freq is None and len(raw) > len(daily_idx) * 0.5:
            # already daily-ish (e.g., DTB3) — just align + ffill
            return raw.reindex(daily_idx).ffill().bfill()
        return to_daily(raw, daily_idx)

    i_d = get_rate(cfg["fred_d"])
    i_f = get_rate(cfg["fred_f"])
    df = cip_frame(spot, i_d, i_f)
    uip = uip_regression(df)
    return dict(label=label, cfg=cfg, df=df, uip=uip)


def main():
    print("=" * 70)
    print("IRP analysis — fetching data...")
    print("=" * 70)

    fred_ids = {cfg["fred_d"] for cfg in PAIRS.values()} | \
               {cfg["fred_f"] for cfg in PAIRS.values()}
    fred_ids.discard("TW_CP2_90D")
    fred_cache = {}
    for sid in sorted(fred_ids):
        s = load_fred(sid)
        fred_cache[sid] = s
        print(f"  FRED  {sid:25s} {len(s):5d} pts "
              f"{s.index.min().date()}..{s.index.max().date()}")

    tw = load_tw_cp2(TW_RATE_XLSX)
    print(f"  TEJ   TW_CP2_90D                {len(tw):5d} pts "
          f"{tw.index.min().date()}..{tw.index.max().date()}")

    results = {}
    for label, cfg in PAIRS.items():
        r = build_pair(label, cfg, fred_cache, tw)
        results[label] = r
        df, uip = r["df"], r["uip"]
        print(f"\n[{label}] aligned rows: {len(df)}  "
              f"date range: {df.index.min().date()}..{df.index.max().date()}")
        print(f"  CIP deviation  mean = {df['cip_dev_pct'].mean():+.4f}%  "
              f"std = {df['cip_dev_pct'].std():.4f}%  "
              f"|abs|.med = {df['cip_dev_pct'].abs().median():.4f}%")
        print(f"  UIP  α={uip['alpha']:+.4f}  β={uip['beta']:+.4f}  "
              f"R²={uip['r2']:.4f}  p={uip['pvalue']:.4g}  n={uip['n']}")
        verdict = uip_verdict(uip["beta"], uip["pvalue"])
        print(f"  UIP verdict: {verdict}")

    plot_results(results)
    write_summary(results)
    print(f"\nFigure saved to: {OUT_PNG}")


def uip_verdict(beta: float, pvalue: float) -> str:
    if pvalue > 0.05:
        return "β not statistically significant — no support for or against UIP"
    if 0.5 <= beta <= 1.5:
        return "β close to 1 — UIP holds (within tolerance)"
    if beta < 0:
        return "β NEGATIVE — Forward Premium Puzzle, UIP fails"
    return "β significantly off 1 — UIP rejected"


# ----------------------------------------------------------------------
# Plotting
# ----------------------------------------------------------------------
EVENTS = [
    ("2008 GFC",      pd.Timestamp("2008-09-15")),   # outside our range; kept for completeness
    ("ECB neg rate",  pd.Timestamp("2014-06-05")),
    ("Brexit",        pd.Timestamp("2016-06-23")),
    ("US-CN trade",   pd.Timestamp("2018-07-06")),
    ("COVID-19",      pd.Timestamp("2020-03-16")),
    ("Fed hike start",pd.Timestamp("2022-03-16")),
    ("SVB crisis",    pd.Timestamp("2023-03-10")),
]


def plot_results(results: dict):
    fig, axes = plt.subplots(2, 2, figsize=(15, 10))
    colors = {"USD/TWD": "tab:red", "USD/JPY": "tab:blue", "EUR/USD": "tab:green"}

    # --- (1) Spot rates: dual-axis to show three pairs of different scales ---
    ax = axes[0, 0]
    ax2 = ax.twinx()
    for label, r in results.items():
        c = colors[label]
        target_ax = ax2 if label == "EUR/USD" else ax
        target_ax.plot(r["df"].index, r["df"]["spot"], color=c, lw=1.0,
                       label=f"{label} ({r['cfg']['yf']})")
    ax.set_title("(1) Spot exchange rates")
    ax.set_ylabel("USD/TWD, USD/JPY")
    ax2.set_ylabel("EUR/USD")
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=8)
    ax.grid(alpha=0.3)

    # --- (2) CIP deviation with key events ---
    ax = axes[0, 1]
    for label, r in results.items():
        c = colors[label]
        ax.plot(r["df"].index, r["df"]["cip_dev_pct"], color=c, lw=0.9,
                label=label, alpha=0.8)
    ax.axhline(0, color="k", lw=0.5, ls="--")
    earliest = min(r["df"].index.min() for r in results.values())
    latest = max(r["df"].index.max() for r in results.values())
    for name, dt in EVENTS:
        if earliest <= dt <= latest:
            ax.axvline(dt, color="grey", ls=":", lw=0.7, alpha=0.7)
            ax.text(dt, ax.get_ylim()[1] * 0.92, name, rotation=90,
                    fontsize=7, va="top", ha="right", alpha=0.7)
    ax.set_title("(2) CIP deviation = forward premium − rate differential (%)")
    ax.set_ylabel("CIP deviation (%, period)")
    ax.legend(loc="upper left", fontsize=8)
    ax.grid(alpha=0.3)

    # --- (3) UIP scatter ---
    ax = axes[1, 0]
    for label, r in results.items():
        c = colors[label]
        xy = r["uip"]["xy"]
        ax.scatter(xy["x"], xy["y"], s=4, color=c, alpha=0.25, label=None)
        # regression line
        xs = np.linspace(xy["x"].min(), xy["x"].max(), 50)
        ys = r["uip"]["alpha"] + r["uip"]["beta"] * xs
        ax.plot(xs, ys, color=c, lw=1.6,
                label=f"{label}: β={r['uip']['beta']:+.2f}, R²={r['uip']['r2']:.3f}")
    # β=1 reference line
    lim = ax.get_xlim()
    xs = np.linspace(lim[0], lim[1], 2)
    ax.plot(xs, xs, color="k", ls="--", lw=1.0, label="UIP theory: β=1")
    ax.axhline(0, color="grey", lw=0.4)
    ax.axvline(0, color="grey", lw=0.4)
    ax.set_xlabel("Period rate differential (i_d − i_f) × t  (%)")
    ax.set_ylabel("Realised 90BD %ΔS  (%)")
    ax.set_title("(3) UIP test: realised %ΔS vs rate differential")
    ax.legend(loc="best", fontsize=8)
    ax.grid(alpha=0.3)

    # --- (4) Rate differential time series ---
    ax = axes[1, 1]
    for label, r in results.items():
        c = colors[label]
        ax.plot(r["df"].index, r["df"]["i_d"] - r["df"]["i_f"],
                color=c, lw=0.9, label=label)
    ax.axhline(0, color="k", lw=0.5, ls="--")
    ax.set_title("(4) Annualised rate differential  i_d − i_f  (%)")
    ax.set_ylabel("Rate diff (%, annualised)")
    ax.legend(loc="best", fontsize=8)
    ax.grid(alpha=0.3)

    # Date axis only on time-series subplots (not the UIP scatter at [1,0])
    for ax in (axes[0, 0], axes[0, 1], axes[1, 1]):
        ax.xaxis.set_major_locator(mdates.YearLocator(2))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))

    fig.suptitle("Interest Rate Parity verification — 2015 to 2026", y=0.995,
                 fontsize=13, fontweight="bold")
    fig.tight_layout()
    fig.savefig(OUT_PNG, dpi=130, bbox_inches="tight")
    plt.close(fig)


def write_summary(results: dict):
    lines = ["=" * 70, "SUMMARY", "=" * 70]
    for label, r in results.items():
        df, u = r["df"], r["uip"]
        lines.append(f"\n[{label}]  (yf={r['cfg']['yf']}, "
                     f"i_d={r['cfg']['fred_d']}, i_f={r['cfg']['fred_f']})")
        lines.append(f"  rows={len(df)}, range="
                     f"{df.index.min().date()}..{df.index.max().date()}")
        lines.append("  CIP:  fwd_premium - rate_diff (period %)")
        lines.append(f"        mean={df['cip_dev_pct'].mean():+.4f}  "
                     f"std={df['cip_dev_pct'].std():.4f}  "
                     f"min={df['cip_dev_pct'].min():+.4f}  "
                     f"max={df['cip_dev_pct'].max():+.4f}")
        lines.append("  UIP regression: %ΔS_{t,t+90BD} = α + β · (i_d-i_f)·t + ε")
        lines.append(f"        α={u['alpha']:+.4f}   "
                     f"β={u['beta']:+.4f} ± {u['stderr']:.4f}")
        lines.append(f"        R²={u['r2']:.4f}   p={u['pvalue']:.4g}   "
                     f"n={u['n']}")
        lines.append(f"        verdict: {uip_verdict(u['beta'], u['pvalue'])}")
    print("\n" + "\n".join(lines))


if __name__ == "__main__":
    main()
