from pathlib import Path
import hashlib
import importlib
import os

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import backtest_engine

backtest_engine = importlib.reload(backtest_engine)

st.set_page_config(page_title="QuantLab", page_icon="📈", layout="wide")
PROJECT_DIR = Path(__file__).resolve().parent
STRATEGY_DIR = PROJECT_DIR / "strategies"
RAW_DIR = PROJECT_DIR / "data" / "raw"
EXPECTED_COLUMNS = [
    "datetime", "product_id", "open", "high", "low", "close",
    "volume", "trading_date", "is_synthetic",
]
BOOL_VALUES = {"true": True, "false": False, "t": True, "f": False}
PUBLIC_DEPLOYMENT = os.environ.get("QUANTLAB_PUBLIC_MODE") == "1"


def data_warnings(frame):
    """Return data-quality warnings for a frame or selected date slice."""
    warnings = []
    if frame.empty:
        return warnings
    early = frame["datetime"].dt.hour.lt(5)
    mismatch = (
        early
        & frame["datetime"].dt.date.ne(frame["trading_date"])
        & frame["datetime"].notna()
        & frame["trading_date"].notna()
    )
    if mismatch.any():
        warnings.append(
            f"有 {int(mismatch.sum())} 列的 00:00–04:59 時間戳日期與 trading_date 不同；"
            "請依交易日曆核對。來源值已保留，未自動修正。"
        )
    synthetic_count = int(frame["is_synthetic"].fillna(False).sum())
    if synthetic_count:
        warnings.append(f"資料包含 {synthetic_count} 列來源標記的合成 K 線。")
    return warnings


def inspect_csv(file):
    """Load and inspect a source-format CSV without changing the source file."""
    errors, warnings = [], []
    try:
        frame = pd.read_csv(file, encoding="utf-8-sig", dtype={"product_id": "string"})
    except Exception as exc:
        return None, [f"無法讀取 CSV：{exc}"], warnings

    if frame.columns.tolist() != EXPECTED_COLUMNS:
        return frame, ["欄位名稱或順序不符合正式規格。"], warnings
    if frame.empty:
        return frame, ["CSV 沒有資料列。"], warnings

    frame["datetime"] = pd.to_datetime(frame["datetime"], errors="coerce")
    frame["trading_date"] = pd.to_datetime(
        frame["trading_date"], errors="coerce"
    ).dt.date
    for column in ["open", "high", "low", "close", "volume"]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    raw_boolean = frame["is_synthetic"].astype("string").str.strip().str.lower()
    frame["is_synthetic"] = raw_boolean.map(BOOL_VALUES).astype("boolean")

    missing = frame[EXPECTED_COLUMNS].isna().any(axis=1)
    if missing.any():
        errors.append(f"有 {int(missing.sum())} 列含空值或無法解析的必要欄位。")
    if not frame["product_id"].eq("TXFR1").all():
        errors.append("product_id 含非 TXFR1 值。")
    volumes = frame["volume"].dropna()
    if (volumes < 0).any() or not (volumes % 1 == 0).all():
        errors.append("volume 必須是非負整數。")

    price_values = frame[["open", "high", "low", "close"]]
    if price_values.isin([float("inf"), float("-inf")]).any().any():
        errors.append("OHLC 含無限大數值。")
    invalid_ohlc = (
        (frame["high"] < frame[["open", "close"]].max(axis=1))
        | (frame["low"] > frame[["open", "close"]].min(axis=1))
        | (frame["high"] < frame["low"])
    )
    if invalid_ohlc.any():
        errors.append(f"有 {int(invalid_ohlc.sum())} 列違反 OHLC 價格關係。")
    duplicate_count = int(
        frame.duplicated(["product_id", "datetime"], keep=False).sum()
    )
    if duplicate_count:
        errors.append(f"有 {duplicate_count} 列涉及重複的 product_id + datetime。")

    warnings.extend(data_warnings(frame))
    return frame.sort_values(["product_id", "datetime"], kind="stable"), errors, warnings


def make_bars(frame, minutes):
    """Aggregate source minute bars without filling missing intervals."""
    if minutes == 1:
        return frame.copy()
    parts = []
    for _, group in frame.groupby(["product_id", "trading_date"], dropna=False):
        group = group.dropna(subset=["datetime"]).set_index("datetime").sort_index()
        bars = group.resample(
            f"{minutes}min", origin="start_day", label="left", closed="left"
        ).agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
            is_synthetic=("is_synthetic", "max"),
            product_id=("product_id", "first"),
            trading_date=("trading_date", "first"),
        )
        bars = bars.dropna(subset=["open", "high", "low", "close"])
        parts.append(bars.reset_index())
    if not parts:
        return frame.iloc[0:0].copy()
    return pd.concat(parts, ignore_index=True).sort_values("datetime", kind="stable")


def show_candlestick(frame, timeframe=None, trade_events=None, chart_id="market"):
    if timeframe is None:
        timeframe = st.selectbox(
            "K 線週期", [1, 5, 15, 30, 60], format_func=lambda n: f"{n} 分鐘"
        )
    bars = make_bars(frame, timeframe).reset_index(drop=True)
    if bars.empty:
        st.info("所選日期沒有可繪製的 K 線。")
        return

    x_positions = list(range(len(bars)))
    tick_step = max(1, (len(bars) + 9) // 10)
    tick_indices = list(range(0, len(bars), tick_step))
    if tick_indices[-1] != len(bars) - 1:
        tick_indices.append(len(bars) - 1)
    tick_labels = bars.loc[tick_indices, "datetime"].dt.strftime("%m-%d %H:%M").tolist()
    time_to_index = {
        pd.Timestamp(timestamp): index
        for index, timestamp in enumerate(bars["datetime"])
    }

    sma_periods = st.multiselect(
        "移動平均線（SMA）",
        options=[5, 10, 20, 60, 120],
        default=[20, 60],
        format_func=lambda n: f"SMA {n}",
        key=f"sma_periods_{chart_id}",
    )
    candle_hover = pd.DataFrame(
        {
            "datetime": bars["datetime"].dt.strftime("%Y-%m-%d %H:%M"),
            "volume": bars["volume"].astype(str),
            "trading_date": bars["trading_date"].astype(str),
            "is_synthetic": bars["is_synthetic"].astype(str),
        }
    )
    chart = go.Figure(
        data=[
            go.Candlestick(
                x=x_positions,
                open=bars["open"],
                high=bars["high"],
                low=bars["low"],
                close=bars["close"],
                name="TXFR1",
                customdata=candle_hover.to_numpy(),
                hovertemplate=(
                    "%{customdata[0]}<br>開：%{open}<br>高：%{high}"
                    "<br>低：%{low}<br>收：%{close}"
                    "<br>量：%{customdata[1]}<br>交易日：%{customdata[2]}"
                    "<br>含合成 K：%{customdata[3]}<extra></extra>"
                ),
            )
        ]
    )
    sma_colors = {5: "#f59e0b", 10: "#8b5cf6", 20: "#06b6d4", 60: "#ec4899", 120: "#22c55e"}
    for period in sma_periods:
        chart.add_trace(
            go.Scatter(
                x=x_positions,
                y=bars["close"].rolling(window=period, min_periods=period).mean(),
                mode="lines",
                name=f"SMA {period}",
                line=dict(color=sma_colors[period], width=1.5),
                connectgaps=False,
                hovertemplate=f"SMA {period}: %{{y:.2f}}<extra></extra>",
            )
        )

    event_styles = {
        "long_entry": ("做多進場", "triangle-up", "#16a34a"),
        "short_entry": ("做空進場", "triangle-down", "#dc2626"),
        "long_exit": ("平多", "x", "#f59e0b"),
        "short_exit": ("平空", "x", "#7c3aed"),
    }
    if trade_events is not None and not trade_events.empty:
        plotted_events = trade_events.copy()
        event_datetimes = pd.to_datetime(plotted_events["datetime"])
        plotted_events["actual_time"] = event_datetimes.dt.strftime("%Y-%m-%d %H:%M:%S")
        plotted_events["plot_x"] = event_datetimes.map(time_to_index)
        plotted_events = plotted_events.dropna(subset=["plot_x"])
        for _, same_time in plotted_events.groupby("datetime"):
            event_types = set(same_time["event"])
            has_entry = bool(event_types & {"long_entry", "short_entry"})
            has_exit = bool(event_types & {"long_exit", "short_exit"})
            if has_entry and has_exit:
                entry_mask = plotted_events.index.isin(same_time.index) & plotted_events[
                    "event"
                ].isin(["long_entry", "short_entry"])
                exit_mask = plotted_events.index.isin(same_time.index) & plotted_events[
                    "event"
                ].isin(["long_exit", "short_exit"])
                plotted_events.loc[entry_mask, "plot_x"] -= 0.1
                plotted_events.loc[exit_mask, "plot_x"] += 0.1
        for event_type, (label, symbol, color) in event_styles.items():
            points = plotted_events[plotted_events["event"] == event_type]
            if points.empty:
                continue
            chart.add_trace(
                go.Scatter(
                    x=points["plot_x"],
                    y=points["price"],
                    mode="markers",
                    name=label,
                    marker=dict(symbol=symbol, color=color, size=12, line=dict(width=1)),
                    customdata=points[["actual_time"]],
                    hovertemplate=f"{label}<br>成交時間：%{{customdata[0]}}<br>成交價：%{{y:.2f}}<extra></extra>",
                )
            )

    chart.update_layout(
        title=f"TXFR1 · {timeframe} 分鐘 K 線" + (" · 回測成交" if trade_events is not None else ""),
        xaxis=dict(
            title="交易時間（無 K 棒日期已略過）",
            type="linear",
            tickmode="array",
            tickvals=tick_indices,
            ticktext=tick_labels,
            rangeslider=dict(visible=False),
        ),
        yaxis_title="指數點數",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        height=620,
        margin=dict(l=20, r=20, t=55, b=20),
    )
    st.plotly_chart(chart, use_container_width=True)
    st.caption(
        f"圖表共 {len(bars):,} 根 K 線；週末、假日與無 K 棒時段已壓縮，"
        "滑鼠提示仍顯示實際時間。未補造缺漏分鐘。"
    )
    if trade_events is not None and not trade_events.empty:
        reversal_times = trade_events.groupby("datetime")["event"].agg(
            lambda values: values.str.contains("entry").any()
            and values.str.contains("exit").any()
        )
        if reversal_times.any():
            st.caption(
                "反手時平倉與進場在同一根 K 線成交；圖中標記左右微幅錯開以避免遮擋，"
                "滑鼠提示仍顯示實際成交時間與價格。"
            )


def show_equity_curve(backtest_bars):
    st.markdown("**累計損益曲線**")
    curve = go.Figure(
        go.Scatter(
            x=backtest_bars["datetime"],
            y=backtest_bars["equity_points"],
            mode="lines",
            name="累計淨損益",
            line=dict(color="#2563eb", width=2),
            fill="tozeroy",
            fillcolor="rgba(37, 99, 235, 0.10)",
            hovertemplate=(
                "時間：%{x|%Y-%m-%d %H:%M}<br>"
                "累計淨損益：%{y:.2f} 點<extra></extra>"
            ),
        )
    )
    curve.add_hline(y=0, line_color="#64748b", line_width=1, opacity=0.7)
    curve.update_layout(
        title="策略回測 · 累計淨損益",
        xaxis_title="時間（台灣本地時間）",
        yaxis_title="累計淨損益（指數點）",
        height=340,
        margin=dict(l=20, r=20, t=55, b=20),
        hovermode="x",
    )
    st.plotly_chart(curve, use_container_width=True)


def show_strategy_editor():
    st.divider()
    try:
        initial_code = (STRATEGY_DIR / "demo_sma_crossover.py").read_text(encoding="utf-8")
    except OSError:
        initial_code = """import pandas as pd


def generate_signals(bars: pd.DataFrame) -> pd.Series:
    return pd.Series(0, index=bars.index, dtype="int8")
"""

    if PUBLIC_DEPLOYMENT:
        st.subheader("公開示範策略")
        st.caption("公開版使用專案內的 SMA 示範策略，策略程式碼為唯讀。")
        st.code(initial_code, language="python")
        return initial_code

    st.subheader("Python 策略編輯器")
    st.write("直接輸入 Python 策略程式碼，設定回測週期與成本後按「執行回測」。不提供存檔功能。")
    st.caption(
        "策略必須定義 generate_signals(bars)，回傳與 bars 索引對齊、值為 -1、0 或 1 的 Pandas Series。"
        "程式碼只保留在目前頁面工作階段，不會寫入策略檔。"
    )
    return st.text_area(
        "策略程式碼",
        value=initial_code,
        height=420,
        key="strategy_editor_code",
        help="程式碼會在本機回測時執行，不會儲存成檔案。",
    )

def show_backtest(frame, warnings, source_label, strategy_code):
    st.divider()
    st.subheader("本機回測")
    timeframe = st.selectbox(
        "回測 K 線週期",
        [1, 5, 15, 30, 60],
        format_func=lambda n: f"{n} 分鐘",
    )
    cost_col1, cost_col2 = st.columns(2)
    commission = cost_col1.number_input(
        "手續費（指數點／口／單邊）",
        min_value=0.0,
        value=0.0,
        step=0.1,
        help="將每口單邊手續費折算成指數點；0 表示不計手續費。",
    )
    slippage = cost_col2.number_input(
        "滑價（指數點／口／單邊）",
        min_value=0.0,
        value=0.0,
        step=0.1,
        help="以成交價不利方向調整；0 表示不計滑價。",
    )
    acknowledge = True
    if warnings:
        acknowledge = st.checkbox(
            "我已檢視上方資料品質警示，仍要使用這份資料進行研究回測。"
        )
    st.caption(
        "以單口計算，損益與回撤以指數點呈現。預設手續費與滑價為 0；"
        "不設定初始資金、不強制平倉，期末未平倉部位以最後一根收盤價計入未實現損益。"
    )
    st.warning("回測會在本機直接執行編輯器中的 Python 程式碼；只執行你信任的程式碼。")
    if not strategy_code.strip():
        st.info("請在上方輸入策略程式碼後執行回測。")

    strategy_digest = hashlib.sha256(strategy_code.encode("utf-8")).hexdigest()
    context = (
        source_label,
        strategy_digest,
        timeframe,
        float(commission),
        float(slippage),
        len(frame),
        str(frame["datetime"].min()),
        str(frame["datetime"].max()),
    )
    if st.button(
        "執行回測",
        type="primary",
        disabled=not acknowledge or not strategy_code.strip(),
    ):
        try:
            bars = make_bars(frame, timeframe).reset_index(drop=True)
            signals = backtest_engine.load_signals_from_code(strategy_code, bars)
            result = backtest_engine.run_backtest(
                bars,
                signals,
                commission_points_per_side=float(commission),
                slippage_points_per_side=float(slippage),
            )
            st.session_state["quantlab_backtest_result_v4"] = {
                "context": context,
                "result": result,
            }
        except Exception as exc:
            st.session_state.pop("quantlab_backtest_result_v4", None)
            st.error(f"回測無法完成：{exc}")

    saved = st.session_state.get("quantlab_backtest_result_v4")
    if not saved or saved["context"] != context:
        return

    result = saved["result"]
    summary = result["summary"]
    required_summary_fields = {
        "win_rate_percent",
        "average_winning_trade_points",
        "average_losing_trade_points",
        "profit_factor",
        "open_trade_unrealized_points",
    }
    if not required_summary_fields.issubset(summary):
        st.warning("此回測結果是舊版格式，請重新執行回測以更新績效摘要。")
        return
    metric_cols = st.columns(4)
    metric_cols[0].metric("淨損益", f"{summary['net_points']:.2f} 點")
    metric_cols[1].metric("毛損益", f"{summary['gross_points']:.2f} 點")
    metric_cols[2].metric("最大回撤", f"{summary['max_drawdown_points']:.2f} 點")
    metric_cols[3].metric("進場次數", summary["entry_count"])
    performance_cols = st.columns(5)
    win_rate = summary["win_rate_percent"]
    average_winner = summary["average_winning_trade_points"]
    average_loser = summary["average_losing_trade_points"]
    profit_factor = summary["profit_factor"]
    performance_cols[0].metric("已平倉交易", summary["closed_trade_count"])
    performance_cols[1].metric(
        "已平倉勝率", f"{win_rate:.1f}%" if win_rate is not None else "—"
    )
    performance_cols[2].metric(
        "平均獲利交易",
        f"{average_winner:.2f} 點" if average_winner is not None else "—",
    )
    performance_cols[3].metric(
        "平均虧損交易",
        f"{average_loser:.2f} 點" if average_loser is not None else "—",
    )
    if profit_factor is None:
        profit_factor_display = "—"
    elif profit_factor == float("inf"):
        profit_factor_display = "∞"
    else:
        profit_factor_display = f"{profit_factor:.2f}"
    performance_cols[4].metric("獲利因子", profit_factor_display)

    ending_position = summary["ending_position"]
    position_label = {-1: "做空", 0: "空手", 1: "做多"}[ending_position]
    st.caption(f"期末持倉：{position_label}；未強制平倉。")
    open_unrealized = summary["open_trade_unrealized_points"]
    if open_unrealized is not None:
        st.caption(f"期末未平倉交易未實現損益：{open_unrealized:.2f} 點。")
    st.markdown("**含成交標記的回測圖表**")
    show_candlestick(
        frame,
        timeframe=timeframe,
        trade_events=result["events"],
        chart_id="backtest",
    )
    show_equity_curve(result["bars"])
    if result["events"].empty:
        st.info("此策略沒有產生實際成交。")
    else:
        st.markdown("**成交明細（含實際進出場價格）**")
        st.dataframe(result["events"], use_container_width=True, hide_index=True)
    if not result["trades"].empty:
        st.markdown("**已平倉交易績效**")
        st.dataframe(result["trades"], use_container_width=True, hide_index=True)


st.title("QuantLab")
st.caption(
    "QuantLab 公開示範版 · v1.0" if PUBLIC_DEPLOYMENT
    else "本機量化研究與回測工作台 · v1.0"
)
st.subheader("台指期行情與回測日期")
st.write("使用專案 data/raw 的 TXFR1 歷史資料；選擇交易日區間後，圖表與回測會套用相同日期。")

available_csvs = sorted(path for path in RAW_DIR.glob("*.csv") if path.is_file())
master_files = [
    path for path in available_csvs
    if "all_available_trading_days_2025-2026" in path.name
]
selected_file = master_files[0] if master_files else (
    max(available_csvs, key=lambda path: path.stat().st_size) if available_csvs else None
)
source_label = selected_file.name if selected_file is not None else None

data, errors, warnings = None, [], []
backtest_data = None
if selected_file is None:
    st.info("data/raw 資料夾目前沒有 CSV。請將 TXFR1 台指期 CSV 放入該資料夾後重新整理。")
else:
    st.caption(f"行情資料：{selected_file.name}；日期依 CSV 的 trading_date 篩選。")
    data, errors, _ = inspect_csv(selected_file)
    for error in errors:
        st.error(error)

    if data is not None and not errors:
        valid_dates = sorted(data["trading_date"].dropna().unique())
        if not valid_dates:
            st.error("資料中找不到有效的 trading_date，無法選擇回測日期。")
        else:
            min_day, max_day = valid_dates[0], valid_dates[-1]
            default_start = valid_dates[max(0, len(valid_dates) - 5)]
            st.subheader("回測日期")
            picked_range = st.date_input(
                "選擇回測日期區間",
                value=(default_start, max_day),
                min_value=min_day,
                max_value=max_day,
                help="日期依交易日欄位篩選；夜盤跨日資料會依 trading_date 一起納入。預設最近 5 個交易日。",
            )
            if isinstance(picked_range, (tuple, list)):
                start_day = picked_range[0] if len(picked_range) else default_start
                end_day = picked_range[1] if len(picked_range) > 1 else start_day
            else:
                start_day = end_day = picked_range
            if start_day > end_day:
                start_day, end_day = end_day, start_day

            backtest_data = data.loc[
                data["trading_date"].between(start_day, end_day)
            ].copy()
            if backtest_data.empty:
                st.warning("所選日期沒有行情資料，請改選有資料的交易日區間。")
            else:
                warnings = data_warnings(backtest_data)
                first, second, third, fourth = st.columns(4)
                first.metric("選取資料列數", f"{len(backtest_data):,}")
                products = ", ".join(backtest_data["product_id"].dropna().unique())
                second.metric("商品", products or "—")
                third.metric(
                    "合成 K 線",
                    int(backtest_data["is_synthetic"].fillna(False).sum()),
                )
                early = backtest_data["datetime"].dt.hour.lt(5)
                mismatch = (
                    early
                    & backtest_data["datetime"].dt.date.ne(backtest_data["trading_date"])
                    & backtest_data["datetime"].notna()
                    & backtest_data["trading_date"].notna()
                )
                fourth.metric("日期歸屬警示筆數", f"{int(mismatch.sum()):,}")
                times = backtest_data["datetime"].dropna()
                if not times.empty:
                    st.caption(
                        f"選取交易日：{start_day} 至 {end_day}；K 線時間："
                        f"{times.min()} 至 {times.max()}（台灣本地時間）"
                    )
                for warning in warnings:
                    st.warning(warning)
                if not warnings:
                    st.success("所選日期的欄位與基本資料檢查通過。")
                st.markdown("**資料預覽（前 20 列）**")
                st.dataframe(backtest_data.head(20), use_container_width=True, hide_index=True)
                st.subheader("互動式 K 線圖")
                show_candlestick(backtest_data)

strategy_code = show_strategy_editor()
if backtest_data is not None and not backtest_data.empty and not errors:
    show_backtest(backtest_data, warnings, source_label or "CSV", strategy_code)
