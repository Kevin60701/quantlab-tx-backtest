"""QuantLab backtest demo: 5/20 SMA crossover.

This file is for testing the local editor and backtest workflow only.
It is not an investment recommendation.
"""

import pandas as pd


def generate_signals(bars: pd.DataFrame) -> pd.Series:
    """Return target positions after each bar closes: -1 short, 0 flat, 1 long."""
    close = pd.to_numeric(bars["close"], errors="coerce")
    fast_sma = close.rolling(window=5, min_periods=5).mean()
    slow_sma = close.rolling(window=20, min_periods=20).mean()

    signals = pd.Series(0, index=bars.index, dtype="int8")
    valid = fast_sma.notna() & slow_sma.notna()
    signals.loc[valid & (fast_sma > slow_sma)] = 1
    signals.loc[valid & (fast_sma < slow_sma)] = -1
    return signals
