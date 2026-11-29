"""
ORB backtester - Opening Range Breakout on futures, 5-minute bars, 15-minute opening range.

Usage:
    python3 orb_backtest.py data/ES_5m_yahoo.csv --symbol ES
    python3 orb_backtest.py my_tradingview_export.csv --symbol ES   (any CSV with time,open,high,low,close[,volume])

Strategies tested:
  BRK   - classic breakout: 5m candle CLOSES beyond the range -> enter next candle open.
  RTST  - breakout, then wait for a pullback that touches the range edge -> enter at the edge.
  FADE  - failed breakout: after a breakout close, price CLOSES back inside the range
          within N candles -> enter the opposite direction (stop above/below the failed extreme).
All results include slippage + commission.
"""
import argparse
import sys

import numpy as np
import pandas as pd

SPECS = {  # tick size, $ per point, session open (NY time)
    "ES": dict(tick=0.25, pv=50, open="09:30"),
    "MES": dict(tick=0.25, pv=5, open="09:30"),
    "NQ": dict(tick=0.25, pv=20, open="09:30"),
    "YM": dict(tick=1.0, pv=5, open="09:30"),
    "RTY": dict(tick=0.1, pv=50, open="09:30"),
    "GC": dict(tick=0.1, pv=100, open="08:20"),
    "CL": dict(tick=0.01, pv=1000, open="09:00"),
}
COMMISSION = 4.5      # $ round trip per contract
SLIP_TICKS = 1        # ticks of slippage on entry and on exit (each)
LAST_ENTRY = "11:00"  # no new entries after this time (NY)
EOD_EXIT = "15:55"    # flat by this bar


def load(path):
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    tcol = next(c for c in df.columns if c in ("datetime", "time", "date", "timestamp"))
    ts = df[tcol]
    if pd.api.types.is_numeric_dtype(ts):
        idx = pd.to_datetime(ts, unit="s", utc=True)
    else:
        idx = pd.to_datetime(ts, utc=True)
    df.index = idx.dt.tz_convert("America/New_York")
    df = df[["open", "high", "low", "close"] + (["volume"] if "volume" in df.columns else [])]
    if "volume" not in df.columns:
        df["volume"] = np.nan
    return df.sort_index().dropna(subset=["open", "high", "low", "close"])


def build_days(df, spec, or_minutes=15):
    """Split into sessions and compute the levels a trader would see that morning."""
    open_t = pd.Timestamp(spec["open"]).time()
    days = []
    dates = sorted(set(df.index.date))
    prev_rth = None
    for d in dates:
        day = df[df.index.date == d]
        o = pd.Timestamp.combine(d, open_t).tz_localize("America/New_York")
        rth = day[(day.index >= o) & (day.index.time <= pd.Timestamp("16:00").time())]
        if len(rth) < 40 or rth.index[-1].time() < pd.Timestamp("15:30").time():
            continue  # skip holidays / half days
        or_end = o + pd.Timedelta(minutes=or_minutes)
        orb = rth[rth.index < or_end]
        if len(orb) != or_minutes // 5:
            continue
        overnight = df[(df.index < o) & (df.index >= o - pd.Timedelta(hours=15, minutes=30))]
        rec = dict(
            date=d, bars=rth, or_end=or_end,
            orh=orb.high.max(), orl=orb.low.min(), or_vol=orb.volume.mean(),
            onh=overnight.high.max() if len(overnight) else np.nan,
            onl=overnight.low.min() if len(overnight) else np.nan,
            pdh=prev_rth.high.max() if prev_rth is not None else np.nan,
            pdl=prev_rth.low.min() if prev_rth is not None else np.nan,
            pdc=prev_rth.close.iloc[-1] if prev_rth is not None else np.nan,
            rth_open=rth.open.iloc[0],
            day_range=rth.high.max() - rth.low.min(),
        )
        tp = (rth.high + rth.low + rth.close) / 3
        v = rth.volume.fillna(1).replace(0, 1)
        rec["vwap"] = (tp * v).cumsum() / v.cumsum()
        days.append(rec)
        prev_rth = rth
    # average daily range of the previous 10 sessions (known before the open)
    rngs = pd.Series([r["day_range"] for r in days])
    adr = rngs.shift(1).rolling(10, min_periods=5).mean()
    for r, a in zip(days, adr):
        r["adr"] = a
    return days


def simulate(bars, i_entry, side, entry, stop, target, spec):
    """Walk bars from i_entry. Stop is checked before target (conservative). Returns exit price, reason."""
    eod = pd.Timestamp(EOD_EXIT).time()
    for j in range(i_entry, len(bars)):
        b = bars.iloc[j]
        if side == 1:
            if b.low <= stop:
                return min(stop, b.open), "stop"
            if target is not None and b.high >= target:
                return max(target, b.open) if j > i_entry else target, "target"
        else:
            if b.high >= stop:
                return max(stop, b.open), "stop"
            if target is not None and b.low <= target:
                return min(target, b.open) if j > i_entry else target, "target"
        if bars.index[j].time() >= eod:
            return b.close, "eod"
    return bars.close.iloc[-1], "eod"


def trade_record(day, side, entry, stop, exit_px, reason, spec, strat, extra=None):
    slip = SLIP_TICKS * spec["tick"]
    risk = abs(entry - stop)
    gross = (exit_px - entry) * side
    net_pts = gross - 2 * slip - COMMISSION / spec["pv"]
    r = dict(date=day["date"], strat=strat, side="L" if side == 1 else "S", entry=entry, stop=stop,
             exit=exit_px, reason=reason, risk_pts=risk, net_pts=net_pts,
             R=net_pts / (risk + 2 * slip) if risk > 0 else 0.0, usd=net_pts * spec["pv"])
    if extra:
        r.update(extra)
    return r


def first_breakout(day):
    """Index & side of the first 5m candle that CLOSES outside the opening range."""
    bars = day["bars"]
    last = pd.Timestamp(LAST_ENTRY).time()
    for i in range(len(bars)):
        t = bars.index[i]
        if t < day["or_end"]:
            continue
        if t.time() > last:
            return None
        c = bars.close.iloc[i]
        if c > day["orh"]:
            return i, 1
        if c < day["orl"]:
            return i, -1
    return None


def passes_filters(day, side, i, f):
    bars = day["bars"]
    width = day["orh"] - day["orl"]
    if f.get("vwap"):
        c, vw = bars.close.iloc[i], day["vwap"].iloc[i]
        if (side == 1 and c < vw) or (side == -1 and c > vw):
            return False
    if f.get("max_or_adr") and day["adr"] == day["adr"]:
        if width > f["max_or_adr"] * day["adr"]:
            return False
    if f.get("min_or_adr") and day["adr"] == day["adr"]:
        if width < f["min_or_adr"] * day["adr"]:
            return False
    if f.get("gap") and day["pdc"] == day["pdc"]:
        # gap=+1: only breakouts in the direction of the opening gap; gap=-1: only against it
        g = np.sign(day["rth_open"] - day["pdc"]) * side
        if g != f["gap"]:
            return False
    if f.get("weak"):  # breakout candle closed barely outside the range or with a big rejection wick
        b = bars.iloc[i]
        edge = day["orh"] if side == 1 else day["orl"]
        beyond = (b.close - edge) * side / width
        wick = ((b.high - b.close) if side == 1 else (b.close - b.low)) / max(b.high - b.low, 1e-9)
        is_weak = beyond < 0.15 or wick > 0.3
        if is_weak != (f["weak"] == 1):
            return False
    if f.get("room"):  # need room to the next level (prior-day / overnight extreme)
        lvls = [day["pdh"], day["onh"]] if side == 1 else [day["pdl"], day["onl"]]
        edge = day["orh"] if side == 1 else day["orl"]
        dists = [(l - edge) * side for l in lvls if l == l and (l - edge) * side > 0]
        if dists and min(dists) < f["room"] * width:
            return False
    return True


def run_breakout(day, spec, stop_mode="mid", rr=2.0, filters=None, retest=False):
    fb = first_breakout(day)
    if not fb:
        return None
    i, side = fb
    if not passes_filters(day, side, i, filters or {}):
        return None
    bars = day["bars"]
    slip = SLIP_TICKS * spec["tick"]
    edge = day["orh"] if side == 1 else day["orl"]
    mid = (day["orh"] + day["orl"]) / 2
    stop = mid if stop_mode == "mid" else (day["orl"] if side == 1 else day["orh"])
    if retest:
        last = pd.Timestamp(LAST_ENTRY).time()
        for j in range(i + 1, len(bars)):
            b = bars.iloc[j]
            if bars.index[j].time() > last:
                return None
            if (side == 1 and b.low <= stop) or (side == -1 and b.high >= stop):
                return None  # blew through to the stop before a clean retest
            if (side == 1 and b.low <= edge) or (side == -1 and b.high >= edge):
                entry = edge + side * slip
                i_entry, strat = j, "RTST"
                break
        else:
            return None
    else:
        if i + 1 >= len(bars):
            return None
        entry = bars.open.iloc[i + 1] + side * slip
        i_entry, strat = i + 1, "BRK"
    risk = abs(entry - stop)
    if risk <= 0 or (side == 1 and entry <= stop) or (side == -1 and entry >= stop):
        return None
    target = entry + side * rr * risk if rr else None
    # on retest entry candle, stop/target checks start on the same bar
    exit_px, reason = simulate(bars, i_entry, side, entry, stop, target, spec)
    return trade_record(day, side, entry, stop, exit_px, reason, spec, strat)


def run_fade(day, spec, window=6, back="inside", target_mode="opp", rr=2.0, filters=None):
    """Failed breakout: breakout close, then a close back inside (or past mid) within `window` bars."""
    fb = first_breakout(day)
    if not fb:
        return None
    i, bside = fb
    if not passes_filters(day, bside, i, filters or {}):
        return None
    bars = day["bars"]
    slip = SLIP_TICKS * spec["tick"]
    mid = (day["orh"] + day["orl"]) / 2
    ext = bars.high.iloc[i] if bside == 1 else bars.low.iloc[i]
    for j in range(i + 1, min(i + 1 + window, len(bars))):
        b = bars.iloc[j]
        ext = max(ext, b.high) if bside == 1 else min(ext, b.low)
        lvl = (day["orh"] if bside == 1 else day["orl"]) if back == "inside" else mid
        failed = b.close < lvl if bside == 1 else b.close > lvl
        if failed and j + 1 < len(bars):
            side = -bside
            entry = bars.open.iloc[j + 1] + side * slip
            stop = ext + bside * spec["tick"]
            risk = abs(entry - stop)
            if risk <= 0:
                return None
            if target_mode == "opp":
                target = day["orl"] if side == -1 else day["orh"]
                if (target - entry) * side <= 0:
                    target = entry + side * risk
            elif target_mode == "rr":
                target = entry + side * rr * risk
            else:
                target = None
            exit_px, reason = simulate(bars, j + 1, side, entry, stop, target, spec)
            return trade_record(day, side, entry, stop, exit_px, reason, spec,
                                f"FADE", dict(fail_minutes=(j - i) * 5))
    return None


def stats(trades):
    if not trades:
        return dict(n=0)
    t = pd.DataFrame(trades)
    wins = t[t.R > 0]
    gp, gl = t[t.usd > 0].usd.sum(), -t[t.usd < 0].usd.sum()
    eq = t.R.cumsum()
    return dict(n=len(t), win=len(wins) / len(t) * 100, avgR=t.R.mean(), totR=t.R.sum(),
                pf=gp / gl if gl > 0 else np.inf, maxDD_R=(eq.cummax() - eq).max(),
                usd=t.usd.sum(), usd_per_trade=t.usd.mean())


def breakout_failure_study(days, spec, window=6):
    """What distinguishes breakouts that fail (close back inside within 30 min) from ones that run?"""
    rows = []
    for d in days:
        fb = first_breakout(d)
        if not fb:
            continue
        i, side = fb
        bars = d["bars"]
        width = d["orh"] - d["orl"]
        edge = d["orh"] if side == 1 else d["orl"]
        nxt = bars.iloc[i + 1:i + 1 + window]
        back_in = ((nxt.close < d["orh"]) if side == 1 else (nxt.close > d["orl"])).any()
        rest = bars.iloc[i + 1:]
        opp_hit = ((rest.low <= d["orl"]) if side == 1 else (rest.high >= d["orh"])).any()
        b = bars.iloc[i]
        lvls = [d["pdh"], d["onh"]] if side == 1 else [d["pdl"], d["onl"]]
        dists = [(l - edge) * side for l in lvls if l == l and (l - edge) * side > 0]
        room = min(dists) / width if dists else np.nan
        gap = (d["rth_open"] - d["pdc"]) * side if d["pdc"] == d["pdc"] else np.nan
        rows.append(dict(
            date=d["date"], side="UP" if side == 1 else "DN", failed=back_in, opp_side_hit=opp_hit,
            minutes_after_or=int((bars.index[i] - d["or_end"]).total_seconds() // 60),
            or_vs_adr=width / d["adr"] if d["adr"] == d["adr"] else np.nan,
            close_beyond_pct=(b.close - edge) * side / width * 100,
            wick_ratio=((b.high - b.close) if side == 1 else (b.close - b.low)) / max(b.high - b.low, 1e-9),
            vol_vs_or=b.volume / d["or_vol"] if d["or_vol"] else np.nan,
            with_vwap=(b.close - d["vwap"].iloc[i]) * side > 0,
            room_to_level=room,
            gap_with_break=gap > 0 if gap == gap else np.nan,
        ))
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--symbol", default="ES")
    ap.add_argument("--trades-out", default=None)
    a = ap.parse_args()
    spec = SPECS[a.symbol]
    days = build_days(load(a.csv), spec)
    print(f"\n=== {a.symbol}: {len(days)} sessions  {days[0]['date']} -> {days[-1]['date']} ===")
    print(f"cost per trade: {SLIP_TICKS} tick slip each side + ${COMMISSION} commission\n")

    variants = {
        "BRK  stop=mid  target 1R": lambda d: run_breakout(d, spec, "mid", 1.0),
        "BRK  stop=mid  target 2R": lambda d: run_breakout(d, spec, "mid", 2.0),
        "BRK  stop=mid  hold EOD": lambda d: run_breakout(d, spec, "mid", None),
        "BRK  stop=opp  target 2R": lambda d: run_breakout(d, spec, "opp", 2.0),
        "BRK  +VWAP     target 2R": lambda d: run_breakout(d, spec, "mid", 2.0, {"vwap": True}),
        "BRK  +room>=0.5 target 2R": lambda d: run_breakout(d, spec, "mid", 2.0, {"room": 0.5}),
        "BRK  +OR<35%ADR target 2R": lambda d: run_breakout(d, spec, "mid", 2.0, {"max_or_adr": 0.35}),
        "BRK  +VWAP+room target 2R": lambda d: run_breakout(d, spec, "mid", 2.0, {"vwap": True, "room": 0.5}),
        "RTST stop=mid  target 2R": lambda d: run_breakout(d, spec, "mid", 2.0, retest=True),
        "FADE 30m back-inside ->opp side": lambda d: run_fade(d, spec, 6, "inside", "opp"),
        "FADE 30m back-inside ->2R": lambda d: run_fade(d, spec, 6, "inside", "rr", 2.0),
        "FADE 30m back-inside ->EOD": lambda d: run_fade(d, spec, 6, "inside", "eod"),
        "FADE 30m past-mid    ->opp side": lambda d: run_fade(d, spec, 6, "mid", "opp"),
        "FADE 60m back-inside ->opp side": lambda d: run_fade(d, spec, 12, "inside", "opp"),
        "BRK  WITH gap   target 2R": lambda d: run_breakout(d, spec, "mid", 2.0, {"gap": 1}),
        "BRK  AGAINST gap target 2R": lambda d: run_breakout(d, spec, "mid", 2.0, {"gap": -1}),
        "BRK  strong candle target 2R": lambda d: run_breakout(d, spec, "mid", 2.0, {"weak": -1}),
        "FADE 30m, break was AGAINST gap ->2R": lambda d: run_fade(d, spec, 6, "inside", "rr", 2.0, {"gap": -1}),
        "FADE 30m, break was WITH gap ->2R": lambda d: run_fade(d, spec, 6, "inside", "rr", 2.0, {"gap": 1}),
        "FADE 30m, weak break candle ->2R": lambda d: run_fade(d, spec, 6, "inside", "rr", 2.0, {"weak": 1}),
    }
    rows, all_trades = [], []
    for name, fn in variants.items():
        tr = [t for t in (fn(d) for d in days) if t]
        for t in tr:
            t["variant"] = name
        all_trades += tr
        rows.append(dict(variant=name, **stats(tr)))
    res = pd.DataFrame(rows).set_index("variant")
    pd.set_option("display.width", 200)
    print(res.round(2).to_string())

    st = breakout_failure_study(days, spec)
    if len(st):
        print(f"\n--- First-breakout study ({len(st)} days with a breakout before {LAST_ENTRY}) ---")
        print(f"failed (closed back inside within 30m): {st.failed.mean()*100:.0f}%   "
              f"| price later reached the OTHER side of the range: {st.opp_side_hit.mean()*100:.0f}%")
        print(f"of the failed ones, reached other side: "
              f"{st[st.failed].opp_side_hit.mean()*100:.0f}%")
        cols = ["minutes_after_or", "or_vs_adr", "close_beyond_pct", "wick_ratio", "vol_vs_or",
                "room_to_level"]
        print("\nmedian feature, failed vs held:")
        print(st.groupby("failed")[cols].median().round(2).T.to_string())
        for c in ["with_vwap", "gap_with_break"]:
            g = st.dropna(subset=[c]).groupby(c).failed.agg(["mean", "count"])
            g["mean"] = (g["mean"] * 100).round(0)
            print(f"\nfailure rate % by {c}:\n{g.rename(columns={'mean': 'fail%', 'count': 'n'}).to_string()}")
        st["late"] = st.minutes_after_or >= 15
        g = st.groupby("late").failed.agg(["mean", "count"])
        print(f"\nfailure rate % by breakout >=15 min after the range:\n{(g.assign(mean=g['mean']*100).round(0)).to_string()}")
        st["tight_room"] = st.room_to_level < 0.5
        g = st.dropna(subset=["room_to_level"]).groupby("tight_room").failed.agg(["mean", "count"])
        print(f"\nfailure rate % when a prior-day/overnight level is < 0.5 range-widths away:\n"
              f"{(g.assign(mean=g['mean']*100).round(0)).to_string()}")
        st.to_csv(f"breakout_study_{a.symbol}.csv", index=False)

    if a.trades_out:
        pd.DataFrame(all_trades).to_csv(a.trades_out, index=False)
    return res


if __name__ == "__main__":
    main()
