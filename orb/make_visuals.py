"""Draws the two ORB rule examples on real ES days (PNG images) and an animated explainer (MP4)."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation, FFMpegWriter
from matplotlib.patches import Rectangle
import pandas as pd

from orb_backtest import load, build_days, SPECS, run_breakout, run_fade

plt.rcParams["font.family"] = "DejaVu Sans"
BG, FG, MUTED, GRID = "#0f151c", "#e6ecf2", "#93a2b2", "#223040"
UP, DN, AMBER, BLUE = "#4cc88b", "#f07272", "#f0a54a", "#6aa8ff"


def he(s):
    return s  # this matplotlib version lays out Hebrew right-to-left itself


def day_data(date):
    days = {str(d["date"]): d for d in build_days(load("data/ES_5m_yahoo.csv"), SPECS["ES"])}
    return days[date]


def window(d):
    b = d["bars"]
    b = b[(b.index.time >= pd.Timestamp("09:30").time()) & (b.index.time <= pd.Timestamp("14:00").time())]
    il = b.index.tz_convert("Asia/Jerusalem")
    return b, [t.strftime("%H:%M") for t in il]


def setup_ax(fig):
    ax = fig.add_axes([0.07, 0.1, 0.9, 0.66])
    ax.set_facecolor(BG)
    for s in ax.spines.values():
        s.set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=11)
    ax.grid(axis="y", color=GRID, lw=0.6)
    return ax


def candles(ax, b, n):
    for i in range(n):
        o, h, l, c = b.open.iloc[i], b.high.iloc[i], b.low.iloc[i], b.close.iloc[i]
        col = UP if c >= o else DN
        ax.plot([i, i], [l, h], color=col, lw=1.2, zorder=3)
        ax.add_patch(Rectangle((i - 0.33, min(o, c)), 0.66, max(abs(c - o), 0.25), color=col, zorder=4))


def hline(ax, y, x0, x1, color, text, ls="-", side="right", lw=1.6):
    ax.plot([x0, x1], [y, y], color=color, ls=ls, lw=lw, zorder=2)
    ax.text(x1 + 0.4 if side == "right" else x0 - 0.4, y, he(text), color=color, fontsize=11,
            va="center", ha="left" if side == "right" else "right", zorder=6,
            bbox=dict(facecolor=BG, edgecolor="none", pad=1))


def scene(ax, d, b, labels, n, trade, show):
    """Draw state of the chart with first n bars and the elements listed in `show`."""
    ax.clear()
    ax.set_facecolor(BG)
    ax.grid(axis="y", color=GRID, lw=0.6)
    N = len(b)
    lo = min(b.low.min(), d["pdc"], trade["stop"]) - 4
    hi = max(b.high.max(), d["pdc"], trade["target"]) + 4
    ax.set_xlim(-1, N + 9)
    ax.set_ylim(lo, hi)
    step = 6
    ax.set_xticks(range(0, N, step))
    ax.set_xticklabels(labels[::step])
    ax.tick_params(colors=MUTED, labelsize=11)
    orh, orl = d["orh"], d["orl"]
    if "pdc" in show:
        hline(ax, d["pdc"], -1, N, MUTED, "סגירה אתמול 23:00", ls="--")
    if "or" in show:
        ax.add_patch(Rectangle((-0.5, orl), 3, orh - orl, color=BLUE, alpha=0.18, zorder=1))
        hline(ax, orh, -0.5, N, BLUE, "גבוה הטווח")
        hline(ax, orl, -0.5, N, BLUE, "נמוך הטווח")
    if "mid" in show:
        hline(ax, (orh + orl) / 2, -0.5, N, BLUE, "אמצע", ls=":", lw=1)
    candles(ax, b, n)
    if "brk" in show and trade.get("brk_i") is not None:
        i = trade["brk_i"]
        y = b.close.iloc[i]
        ax.annotate(he(trade["brk_text"]), xy=(i, y), xytext=trade["brk_xy"], textcoords="axes fraction",
                    color=trade["brk_col"], fontsize=12, ha="left",
                    bbox=dict(facecolor=BG, edgecolor=trade["brk_col"], boxstyle="round,pad=0.3"),
                    arrowprops=dict(arrowstyle="->", color=trade["brk_col"]), zorder=7)
    if "back" in show and trade.get("back_i") is not None and n > trade["back_i"]:
        j = trade["back_i"]
        ax.annotate(he("נסגר חזרה בתוך הטווח ← לונג"), xy=(j, b.close.iloc[j]), xytext=(0.06, 0.88),
                    textcoords="axes fraction", color=AMBER, fontsize=12,
                    bbox=dict(facecolor=BG, edgecolor=AMBER, boxstyle="round,pad=0.3"),
                    arrowprops=dict(arrowstyle="->", color=AMBER), zorder=7)
    if "entry" in show:
        ei = trade["entry_i"]
        hline(ax, trade["entry"], ei, N, FG, f"כניסה {trade['entry']:.2f}")
        hline(ax, trade["stop"], ei, N, DN, f"סטופ {trade['stop']:.2f}")
        hline(ax, trade["target"], ei, N, UP, f"יעד {trade['target']:.2f}")
        ax.scatter([ei], [trade["entry"]], s=90, color=AMBER, zorder=8, edgecolor=BG)


def header(fig, title, sub, step=None):
    fig.texts.clear()
    fig.text(0.97, 0.93, he(title), color=FG, fontsize=20, ha="right", weight="bold")
    fig.text(0.97, 0.86, he(sub), color=AMBER, fontsize=14, ha="right")
    fig.text(0.03, 0.02, he("ES · גרף 5 דקות · שעון ישראל · יום אמיתי מהנתונים"), color=MUTED, fontsize=9)


def trade_info(d, kind):
    b, labels = window(d)
    if kind == "brk":
        t = run_breakout(d, SPECS["ES"], "mid", 2.0, {"gap": 1})
    else:
        t = run_fade(d, SPECS["ES"], 6, "inside", "rr", 2.0, {"gap": -1})
    risk = abs(t["entry"] - t["stop"])
    side = 1 if t["side"] == "L" else -1
    target = t["entry"] + side * 2 * risk
    # find indices
    idx = list(b.index)
    from orb_backtest import first_breakout
    fi, fside = first_breakout(d)
    brk_time = d["bars"].index[fi]
    brk_i = idx.index(brk_time)
    if kind == "brk":
        entry_i = brk_i + 1
        exit_i = next((j for j in range(entry_i, len(b)) if b.high.iloc[j] >= target), len(b) - 1)
        brk_text, brk_col, dy = "נר נסגר מעל הטווח, עם הכיוון", UP, (0.36, 0.62)
    else:
        back_i = next(j for j in range(brk_i + 1, len(b)) if b.close.iloc[j] > d["orl"])
        entry_i = back_i + 1
        exit_i = next((j for j in range(entry_i, len(b)) if b.high.iloc[j] >= target), len(b) - 1)
        brk_text, brk_col, dy = "פריצה למטה, נגד הכיוון: לא נוגעים", DN, (0.27, 0.12)
    return b, labels, dict(entry=t["entry"], stop=t["stop"], target=target, brk_i=brk_i,
                            entry_i=entry_i, exit_i=exit_i, brk_text=brk_text, brk_col=brk_col,
                            brk_xy=dy, back_i=None if kind == "brk" else back_i)


EX = {
    "brk": dict(date="2026-11-02", title="מקרה 1: פריצה עם הכיוון"),
    "fade": dict(date="2026-10-21", title="מקרה 2: פריצה נגד הכיוון שנכשלה"),
}


def bias_text(d):
    up = d["rth_open"] > d["pdc"]
    return (f"גאפ {'למעלה' if up else 'למטה'}: פתיחה {d['rth_open']:g}, סגירה אתמול {d['pdc']:g}"
            f" ← כיוון: {'לונג' if up else 'שורט'}")


for _k, _e in EX.items():
    _e["bias"] = None


def still(kind, path):
    e = EX[kind]
    d = day_data(e["date"])
    e["bias"] = bias_text(d)
    b, labels, t = trade_info(d, kind)
    fig = plt.figure(figsize=(12, 7), facecolor=BG)
    ax = setup_ax(fig)
    n = min(t["exit_i"] + 4, len(b))
    scene(ax, d, b, labels, n, t, {"pdc", "or", "mid", "brk", "back", "entry"})
    header(fig, e["title"], e["bias"])
    fig.text(0.97, 0.80, he(f"תאריך {e['date']} · הגיע ליעד (פי 2 מהסיכון)"), color=UP, fontsize=12, ha="right")
    fig.savefig(path, dpi=110, facecolor=BG)
    plt.close(fig)


def video(path, fps=4):
    fig = plt.figure(figsize=(12, 7), facecolor=BG)
    ax = setup_ax(fig)
    frames = []  # (kind, n_bars, show, title, sub)

    def hold(item, sec):
        frames.extend([item] * int(sec * fps))

    # intro
    hold(("intro", 0, set(), "ORB עם כיוון", "שלב 1 ב-16:25: מחיר עכשיו מול הסגירה של אתמול ב-23:00"), 4)
    hold(("intro2", 0, set(), "מעל הסגירה = לונג · מתחת = שורט",
          "פריצה בכיוון ← נכנסים · פריצה נגד ← מחכים לחזרה לטווח"), 4)
    for kind in ("brk", "fade"):
        e = EX[kind]
        d = day_data(e["date"])
        e["bias"] = bias_text(d)
        b, labels, t = trade_info(d, kind)
        ctx = (kind, d, b, labels, t)
        hold((ctx, 0, {"pdc"}, e["title"], e["bias"]), 3.5)
        for n in range(1, 4):
            hold((ctx, n, {"pdc", "or"}, e["title"], "16:30–16:45: מסמנים גבוה ונמוך של הטווח"), 0.5)
        hold((ctx, 3, {"pdc", "or", "mid"}, e["title"], "הטווח מסומן. מחכים לנר 5 דקות שנסגר מחוץ לו"), 2.5)
        for n in range(4, t["brk_i"] + 2):
            hold((ctx, n, {"pdc", "or", "mid"}, e["title"], "מחכים..."), 0.3)
        if kind == "brk":
            hold((ctx, t["brk_i"] + 1, {"pdc", "or", "mid", "brk"}, e["title"],
                  "נר נסגר מעל הטווח, בכיוון שלנו ← נכנסים לונג"), 3)
            hold((ctx, t["entry_i"] + 1, {"pdc", "or", "mid", "brk", "back", "entry"}, e["title"],
                  "סטופ באמצע הטווח · יעד פי 2 מהסיכון"), 3.5)
        else:
            hold((ctx, t["brk_i"] + 1, {"pdc", "or", "mid", "brk"}, e["title"],
                  "פריצה למטה, נגד הכיוון. לא נכנסים שורט!"), 3.5)
            for n in range(t["brk_i"] + 2, t["back_i"] + 2):
                hold((ctx, n, {"pdc", "or", "mid", "brk"}, e["title"], "מחכים עד 30 דקות לחזרה לטווח..."), 0.4)
            hold((ctx, t["back_i"] + 1, {"pdc", "or", "mid", "brk", "back"}, e["title"],
                  "נר נסגר חזרה בתוך הטווח = פריצת שווא"), 3)
            hold((ctx, t["entry_i"] + 1, {"pdc", "or", "mid", "brk", "back", "entry"}, e["title"],
                  "נכנסים לונג · סטופ מתחת לשפל של הפריצה · יעד פי 2"), 4)
        for n in range(t["entry_i"] + 2, t["exit_i"] + 2):
            hold((ctx, n, {"pdc", "or", "mid", "brk", "back", "entry"}, e["title"], "מנהלים: לא זזים מהתוכנית"), 0.3)
        hold((ctx, t["exit_i"] + 1, {"pdc", "or", "mid", "brk", "back", "entry"}, e["title"], "הגיע ליעד ✓"), 3)
    hold(("outro", 0, set(), "חוקי ברזל", "עסקה אחת ביום · MES חוזה אחד · אף פעם לא נגד הכיוון"), 4)

    def draw(f):
        ctx, n, show, title, sub = f
        if isinstance(ctx, str):
            ax.clear(); ax.set_axis_off()
            fig.texts.clear()
            fig.text(0.5, 0.58, he(title), color=FG, fontsize=30, ha="center", weight="bold")
            fig.text(0.5, 0.45, he(sub), color=AMBER, fontsize=17, ha="center")
            fig.text(0.5, 0.1, he("לימודי בלבד · לא ייעוץ השקעות"), color=MUTED, fontsize=10, ha="center")
            return
        ax.set_axis_on()
        kind, d, b, labels, t = ctx
        scene(ax, d, b, labels, n, t, show)
        header(fig, title, sub)

    anim = FuncAnimation(fig, lambda i: draw(frames[i]), frames=len(frames))
    anim.save(path, writer=FFMpegWriter(fps=fps, bitrate=1800, extra_args=["-pix_fmt", "yuv420p"]),
              dpi=90, savefig_kwargs={"facecolor": BG})
    plt.close(fig)
    return len(frames) / fps


if __name__ == "__main__":
    import os
    os.makedirs("media", exist_ok=True)
    still("brk", "media/case1_breakout_with_gap.png")
    still("fade", "media/case2_failed_breakout.png")
    print("video seconds:", video("media/orb_explainer.mp4"))
