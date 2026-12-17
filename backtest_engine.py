"""Small local backtesting engine for QuantLab's target-position strategy API."""

from pathlib import Path
import runpy

import pandas as pd


ALLOWED_POSITIONS = {-1, 0, 1}


def load_signals(strategy_path: Path, bars: pd.DataFrame) -> pd.Series:
    """Run a trusted local strategy file and validate its signal output."""
    namespace = runpy.run_path(str(strategy_path))
    strategy = namespace.get("generate_signals")
    if not callable(strategy):
        raise ValueError("策略檔必須定義 generate_signals(bars) 函式。")

    signals = strategy(bars.copy())
    if not isinstance(signals, pd.Series):
        raise ValueError("generate_signals 必須回傳 Pandas Series。")
    if len(signals) != len(bars) or not signals.index.equals(bars.index):
        raise ValueError("訊號 Series 必須與輸入 bars 的索引及列數完全對齊。")
    if signals.isna().any():
        raise ValueError("訊號不可包含空值。")
    try:
        numeric_signals = pd.to_numeric(signals, errors="raise")
    except (TypeError, ValueError) as exc:
        raise ValueError("訊號只能是 -1、0 或 1。") from exc
    if not set(numeric_signals.unique()).issubset(ALLOWED_POSITIONS):
        raise ValueError("訊號只能是 -1（做空）、0（空手）或 1（做多）。")
    return numeric_signals.astype("int8")


def load_signals_from_code(strategy_code: str, bars: pd.DataFrame) -> pd.Series:
    """Execute editor code locally and validate its target-position signals."""
    if not strategy_code.strip():
        raise ValueError("請先輸入策略程式碼。")
    namespace = {"__name__": "quantlab_user_strategy"}
    compiled = compile(strategy_code, "<quantlab_strategy>", "exec")
    exec(compiled, namespace)
    strategy = namespace.get("generate_signals")
    if not callable(strategy):
        raise ValueError("策略程式碼必須定義 generate_signals(bars) 函式。")

    signals = strategy(bars.copy())
    if not isinstance(signals, pd.Series):
        raise ValueError("generate_signals 必須回傳 Pandas Series。")
    if len(signals) != len(bars) or not signals.index.equals(bars.index):
        raise ValueError("訊號 Series 必須與輸入 bars 的索引及列數完全對齊。")
    if signals.isna().any():
        raise ValueError("訊號不可包含空值。")
    try:
        numeric_signals = pd.to_numeric(signals, errors="raise")
    except (TypeError, ValueError) as exc:
        raise ValueError("訊號只能是 -1、0 或 1。") from exc
    if not set(numeric_signals.unique()).issubset(ALLOWED_POSITIONS):
        raise ValueError("訊號只能是 -1（做空）、0（空手）或 1（做多）。")
    return numeric_signals.astype("int8")


def run_backtest(
    bars: pd.DataFrame,
    signals: pd.Series,
    commission_points_per_side: float = 0.0,
    slippage_points_per_side: float = 0.0,
) -> dict:
    """Simulate one-contract target positions with next-bar-open execution."""
    required = {"datetime", "open", "high", "low", "close", "volume"}
    missing = required.difference(bars.columns)
    if missing:
        raise ValueError(f"行情資料缺少必要欄位：{', '.join(sorted(missing))}")
    if len(bars) < 2:
        raise ValueError("至少需要兩根 K 線才能依下一根開盤成交規則回測。")
    if len(signals) != len(bars) or not signals.index.equals(bars.index):
        raise ValueError("訊號 Series 必須與行情資料列數及索引完全對齊。")
    if commission_points_per_side < 0 or slippage_points_per_side < 0:
        raise ValueError("手續費與滑價不可為負數。")

    ordered = bars.reset_index(drop=True).copy()
    target_signal = signals.reset_index(drop=True).astype("int8")
    position = pd.Series(0, index=ordered.index, dtype="int8")
    if len(position) > 1:
        position.iloc[1:] = target_signal.iloc[:-1].to_numpy()

    gross = pd.Series(0.0, index=ordered.index)
    net = pd.Series(0.0, index=ordered.index)
    event_rows = []
    one_side_cost = commission_points_per_side + slippage_points_per_side

    for i in range(1, len(ordered)):
        previous_position = int(position.iloc[i - 1])
        current_position = int(position.iloc[i])
        open_price = float(ordered.at[i, "open"])
        previous_close = float(ordered.at[i - 1, "close"])
        close_price = float(ordered.at[i, "close"])

        # The old position earns the overnight/session gap; the new position
        # earns the open-to-close move on its execution bar.
        gross.iloc[i] = (
            previous_position * (open_price - previous_close)
            + current_position * (close_price - open_price)
        )
        turnover = abs(current_position - previous_position)
        net.iloc[i] = gross.iloc[i] - turnover * one_side_cost

        if current_position != previous_position:
            fill_time = ordered.at[i, "datetime"]
            if previous_position == 1:
                event_rows.append(
                    {
                        "datetime": fill_time,
                        "event": "long_exit",
                        "label": "平多",
                        "price": open_price - slippage_points_per_side,
                    }
                )
            elif previous_position == -1:
                event_rows.append(
                    {
                        "datetime": fill_time,
                        "event": "short_exit",
                        "label": "平空",
                        "price": open_price + slippage_points_per_side,
                    }
                )
            if current_position == 1:
                event_rows.append(
                    {
                        "datetime": fill_time,
                        "event": "long_entry",
                        "label": "做多進場",
                        "price": open_price + slippage_points_per_side,
                    }
                )
            elif current_position == -1:
                event_rows.append(
                    {
                        "datetime": fill_time,
                        "event": "short_entry",
                        "label": "做空進場",
                        "price": open_price - slippage_points_per_side,
                    }
                )

    equity = net.cumsum()
    drawdown = equity.cummax() - equity
    events = pd.DataFrame(
        event_rows, columns=["datetime", "event", "label", "price"]
    )
    entries = int(events["event"].isin(["long_entry", "short_entry"]).sum())

    closed_trades = []
    open_trade = None
    for event in events.itertuples(index=False):
        if event.event in {"long_entry", "short_entry"}:
            open_trade = {
                "direction": 1 if event.event == "long_entry" else -1,
                "entry_time": event.datetime,
                "entry_price": float(event.price),
            }
        elif event.event in {"long_exit", "short_exit"} and open_trade is not None:
            gross_trade = open_trade["direction"] * (
                float(event.price) - open_trade["entry_price"]
            )
            net_trade = gross_trade - (2 * commission_points_per_side)
            closed_trades.append(
                {
                    "direction": "做多" if open_trade["direction"] == 1 else "做空",
                    "entry_time": open_trade["entry_time"],
                    "exit_time": event.datetime,
                    "entry_price": open_trade["entry_price"],
                    "exit_price": float(event.price),
                    "gross_pnl_points": gross_trade,
                    "net_pnl_points": net_trade,
                }
            )
            open_trade = None

    trade_frame = pd.DataFrame(
        closed_trades,
        columns=[
            "direction",
            "entry_time",
            "exit_time",
            "entry_price",
            "exit_price",
            "gross_pnl_points",
            "net_pnl_points",
        ],
    )
    if trade_frame.empty:
        win_rate = None
        average_winner = None
        average_loser = None
        profit_factor = None
    else:
        trade_net = trade_frame["net_pnl_points"]
        winners = trade_net[trade_net > 0]
        losers = trade_net[trade_net < 0]
        win_rate = float((trade_net > 0).mean() * 100)
        average_winner = float(winners.mean()) if not winners.empty else None
        average_loser = float(losers.mean()) if not losers.empty else None
        if losers.empty:
            profit_factor = float("inf") if not winners.empty else None
        else:
            profit_factor = float(winners.sum() / abs(losers.sum()))

    unrealized_open = None
    if open_trade is not None:
        unrealized_open = (
            open_trade["direction"]
            * (float(ordered.iloc[-1]["close"]) - open_trade["entry_price"])
            - commission_points_per_side
        )

    result = ordered.copy()
    result["target_signal"] = target_signal
    result["position"] = position
    result["gross_pnl_points"] = gross
    result["net_pnl_points"] = net
    result["equity_points"] = equity
    result["drawdown_points"] = drawdown
    return {
        "bars": result,
        "events": events,
        "trades": trade_frame,
        "summary": {
            "gross_points": float(gross.sum()),
            "net_points": float(net.sum()),
            "max_drawdown_points": float(drawdown.max()),
            "entry_count": entries,
            "fill_count": len(events),
            "ending_position": int(position.iloc[-1]),
            "closed_trade_count": len(trade_frame),
            "win_rate_percent": win_rate,
            "average_winning_trade_points": average_winner,
            "average_losing_trade_points": average_loser,
            "profit_factor": profit_factor,
            "open_trade_unrealized_points": unrealized_open,
        },
    }
