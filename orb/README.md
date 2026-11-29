# ORB backtest (15-minute range, 5-minute chart)

```
pip install pandas numpy yfinance
python3 orb_backtest.py data/ES_5m_yahoo.csv --symbol ES --trades-out trades_ES.csv
```

- `orb_backtest.py` – backtester: classic breakout (BRK), retest (RTST), failed breakout (FADE), with filters (gap, VWAP, range size, room to level, candle strength).
- `results_*.txt` – results for each market (ES, NQ, YM, RTY, GC, CL).
- `breakout_study_*.csv` – every breakout day with its features (failed or held).
- `data/` – 5-minute data from Yahoo, only about 48 trading days (Sep–Nov 2026). **The sample is small**: the results are leads to check, not proof.

You can export more data from TradingView (Export chart data) and run the same script on that file.
Includes 1 tick of slippage each side and $4.5 commission per round trip.
