"""Streamlit control room for the Ultimate Flipper.

The dashboard is a read-only view of ``state.json`` plus a dispatch panel that
triggers the GitHub Actions workflow.  MT5 credentials entered in the UI are
sent as workflow inputs (which GitHub exposes in run metadata), so repository
secrets are the recommended path for anything other than a demo account.
"""

from __future__ import annotations

import html
import os
import time
from datetime import datetime, timezone
from typing import Any

import plotly.graph_objects as go
import requests
import streamlit as st
from plotly.subplots import make_subplots

from core.github_api import GitHubClient, GitHubConfig, GitHubError
from core.indicators import rsi_series

st.set_page_config(
    page_title="Ultimate Flipper",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="expanded",
)

ACCENT = "#4ade80"
RED = "#f87171"
AMBER = "#fbbf24"
BLUE = "#60a5fa"
MUTED = "#94a3b8"
CARD = "#111820"
BORDER = "#1f2937"

CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;600&display=swap');
html, body, [class*="css"] {{
    font-family: 'Inter', sans-serif;
}}
.stApp {{
    background:
        radial-gradient(1100px 600px at 8% -10%, rgba(74, 222, 128, 0.08), transparent 60%),
        radial-gradient(900px 500px at 100% 0%, rgba(96, 165, 250, 0.08), transparent 55%),
        #080b10;
}}
.block-container {{
    padding-top: 2.2rem;
    padding-bottom: 3rem;
    max-width: 1500px;
}}
h1, h2, h3 {{
    letter-spacing: -0.02em;
}}
.hero {{
    border: 1px solid {BORDER};
    background: linear-gradient(135deg, rgba(17, 24, 32, 0.96), rgba(10, 14, 20, 0.96));
    border-radius: 18px;
    padding: 26px 30px;
    margin-bottom: 18px;
    position: relative;
    overflow: hidden;
}}
.hero:after {{
    content: "";
    position: absolute;
    inset: 0;
    background: radial-gradient(600px 180px at 90% 0%, rgba(74, 222, 128, 0.10), transparent 70%);
    pointer-events: none;
}}
.eyebrow {{
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.72rem;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    color: {ACCENT};
    margin-bottom: 8px;
}}
.hero h1 {{
    margin: 0;
    font-size: 2.15rem;
    color: #f8fafc;
}}
.hero p {{
    margin: 8px 0 0 0;
    color: {MUTED};
    font-size: 0.98rem;
    max-width: 780px;
}}
.pill-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 14px;
}}
.pill {{
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.72rem;
    letter-spacing: 0.04em;
    padding: 5px 10px;
    border-radius: 999px;
    border: 1px solid {BORDER};
    background: rgba(15, 23, 42, 0.75);
    color: #cbd5e1;
}}
.pill.green {{ color: {ACCENT}; border-color: rgba(74, 222, 128, 0.35); }}
.pill.red {{ color: {RED}; border-color: rgba(248, 113, 113, 0.35); }}
.pill.amber {{ color: {AMBER}; border-color: rgba(251, 191, 36, 0.35); }}
.pill.blue {{ color: {BLUE}; border-color: rgba(96, 165, 250, 0.35); }}
[data-testid="stMetric"] {{
    background: linear-gradient(180deg, rgba(17, 24, 32, 0.95), rgba(11, 16, 22, 0.95));
    border: 1px solid {BORDER};
    border-radius: 14px;
    padding: 14px 16px;
}}
[data-testid="stMetricLabel"] {{
    color: {MUTED};
    font-size: 0.78rem;
    letter-spacing: 0.04em;
    text-transform: uppercase;
}}
[data-testid="stMetricValue"] {{
    font-family: 'JetBrains Mono', monospace;
    font-size: 1.55rem;
}}
.section-title {{
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.76rem;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: {MUTED};
    margin: 22px 0 8px 0;
}}
.card {{
    border: 1px solid {BORDER};
    background: linear-gradient(180deg, rgba(17, 24, 32, 0.92), rgba(10, 14, 20, 0.92));
    border-radius: 14px;
    padding: 16px 18px;
}}
.basket-head {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 12px;
    margin-bottom: 8px;
}}
.basket-title {{
    font-weight: 600;
    color: #f8fafc;
    font-size: 1.02rem;
}}
.basket-meta {{
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.76rem;
    color: {MUTED};
}}
.note {{
    color: {MUTED};
    font-size: 0.86rem;
}}
.small-mono {{
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.76rem;
    color: {MUTED};
}}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def to_plain(value: Any) -> Any:
    if hasattr(value, "items"):
        return {key: to_plain(item) for key, item in value.items()}
    return value


def secret_section(name: str) -> dict:
    try:
        section = st.secrets[name]
    except Exception:
        return {}
    plain = to_plain(section)
    return plain if isinstance(plain, dict) else {}


def parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def age_minutes(value: Any) -> float | None:
    moment = parse_time(value)
    if moment is None:
        return None
    return (datetime.now(timezone.utc) - moment).total_seconds() / 60.0


def money(value: Any, currency: str = "USD") -> str:
    try:
        return f"{float(value):,.2f} {currency}"
    except (TypeError, ValueError):
        return "-"


def number(value: Any, digits: int = 2) -> str:
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return "-"


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def status_pills(state: dict) -> str:
    mode = str(state.get("mode") or "unknown")
    last_run = state.get("last_run") or {}
    daily = state.get("daily") or {}
    updated_age = age_minutes(state.get("updated_at"))

    if daily.get("halted"):
        mode_class, mode_text = "red", "HALTED"
    elif mode == "live":
        mode_class, mode_text = "green", "LIVE"
    elif mode == "dry_run":
        mode_class, mode_text = "blue", "DRY RUN"
    elif mode == "simulate":
        mode_class, mode_text = "amber", "SIMULATE"
    else:
        mode_class, mode_text = "", mode.upper()

    run_status = str(last_run.get("status") or "never").upper()
    run_class = "green" if run_status == "OK" else "red" if run_status == "ERROR" else "amber"

    stale_class = "red" if updated_age is not None and updated_age > 30 else "green"
    stale_text = (
        f"STALE {updated_age:.0f}m"
        if updated_age is not None and updated_age > 30
        else "FRESH"
    )

    pills = [
        f'<span class="pill {mode_class}">{esc(mode_text)}</span>',
        f'<span class="pill {run_class}">RUN {esc(run_status)}</span>',
        f'<span class="pill {stale_class}">{esc(stale_text)}</span>',
    ]
    if daily.get("halted"):
        pills.append(
            f'<span class="pill red">DRAWDOWN {number(daily.get("drawdown_pct"))}%</span>'
        )
    return '<div class="pill-row">' + "".join(pills) + "</div>"


@st.cache_data(ttl=10, show_spinner=False)
def fetch_state(
    token: str, owner: str, repo: str, workflow: str, ref: str
) -> tuple[dict | None, str | None]:
    try:
        client = GitHubClient(
            GitHubConfig(
                token=token,
                owner=owner,
                repo=repo,
                workflow=workflow,
                ref=ref,
            )
        )
        return client.get_state(), None
    except Exception as exc:  # noqa: BLE001 - surfaced in the UI
        return None, str(exc)


@st.cache_data(ttl=15, show_spinner=False)
def fetch_runs(
    token: str, owner: str, repo: str, workflow: str, ref: str, limit: int = 10
) -> tuple[list[dict], str | None]:
    try:
        client = GitHubClient(
            GitHubConfig(
                token=token,
                owner=owner,
                repo=repo,
                workflow=workflow,
                ref=ref,
            )
        )
        return client.list_runs(limit=limit), None
    except Exception as exc:  # noqa: BLE001
        return [], str(exc)


def auth_gate() -> Any:
    dev_bypass = os.getenv("FLIPPER_DEV_NO_AUTH", "").lower() in {
        "1",
        "true",
        "yes",
    }
    auth = secret_section("auth")

    if dev_bypass:
        st.sidebar.error("Auth bypass active. Development only.")
        return None

    if not auth:
        st.markdown(
            """
            <div class="card">
              <div class="eyebrow">Setup required</div>
              <h2 style="margin-top:0;color:#f8fafc;">Lock the control room</h2>
              <p class="note">
                No <code>[auth]</code> section found in Streamlit secrets. Generate a
                master password and write the secrets file before deploying.
              </p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.code(
            "python scripts/generate_auth.py --write\n"
            "streamlit run dashboard.py",
            language="bash",
        )
        st.caption(
            "The generated file goes to .streamlit/secrets.toml. Add the [github] "
            "section with a fine-grained PAT that can read contents and dispatch workflows."
        )
        st.stop()

    cookie = auth.get("cookie") or {}
    credentials = auth.get("credentials")
    if not credentials and auth.get("usernames"):
        credentials = {"usernames": auth.get("usernames")}

    if not credentials or not cookie.get("name") or not cookie.get("key"):
        st.error(
            "Auth secrets are incomplete. Need credentials.usernames plus "
            "cookie.name, cookie.key and cookie.expiry_days."
        )
        st.stop()

    try:
        import streamlit_authenticator as stauth
    except ImportError:
        st.error("streamlit-authenticator is not installed. Run pip install -r requirements.txt")
        st.stop()

    try:
        authenticator = stauth.Authenticate(
            credentials,
            str(cookie["name"]),
            str(cookie["key"]),
            int(cookie.get("expiry_days", 1)),
        )
    except TypeError:
        authenticator = stauth.Authenticate(
            auth,
            str(cookie["name"]),
            str(cookie["key"]),
            int(cookie.get("expiry_days", 1)),
        )

    try:
        authenticator.login(location="main")
    except TypeError:
        authenticator.login()

    status = st.session_state.get("authentication_status")
    if status is False:
        st.error("Incorrect username or password.")
        st.stop()
    if status is None:
        st.info("Enter the master password to open the control room.")
        st.stop()

    name = st.session_state.get("name") or st.session_state.get("username") or "operator"
    st.sidebar.caption(f"Signed in as {name}")
    try:
        authenticator.logout(location="sidebar")
    except TypeError:
        authenticator.logout("Logout", "sidebar")
    return authenticator


# ----------------------------------------------------------------------
# Auth and GitHub configuration
# ----------------------------------------------------------------------
auth_gate()

github = secret_section("github")
try:
    github_config = GitHubConfig.from_mapping(github)
except ValueError as exc:
    st.error(str(exc))
    st.markdown(
        """
        <div class="card">
          <div class="eyebrow">GitHub secrets</div>
          <p class="note">
            Add a <code>[github]</code> section to Streamlit secrets:
          </p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.code(
        '[github]\n'
        'token = "github_pat_..."\n'
        'owner = "your-name"\n'
        'repo = "ultimate-flipper-bot"\n'
        'workflow = "mt5_bot.yml"\n'
        'ref = "main"\n',
        language="toml",
    )
    st.stop()

github_client = GitHubClient(github_config)

state, state_error = fetch_state(
    github_config.token,
    github_config.owner,
    github_config.repo,
    github_config.workflow,
    github_config.ref,
)
runs, runs_error = fetch_runs(
    github_config.token,
    github_config.owner,
    github_config.repo,
    github_config.workflow,
    github_config.ref,
)

if state is None:
    state = {}

account = state.get("account") or {}
daily = state.get("daily") or {}
baskets = state.get("baskets") or []
symbols_state = state.get("symbols") or {}
config = state.get("config") or {}
last_run = state.get("last_run") or {}
history = state.get("history") or []
currency = account.get("currency") or "USD"


# ----------------------------------------------------------------------
# Sidebar controls
# ----------------------------------------------------------------------
st.sidebar.markdown(
    '<div class="eyebrow">Ultimate Flipper</div>'
    '<div style="font-size:1.2rem;font-weight:600;color:#f8fafc;margin-bottom:6px;">'
    "Control room</div>",
    unsafe_allow_html=True,
)

if st.sidebar.button("Refresh state", use_container_width=True):
    st.cache_data.clear()
    st.rerun()

st.sidebar.markdown(
    f'<div class="small-mono">State updated: {esc(state.get("updated_at") or "never")}</div>',
    unsafe_allow_html=True,
)
if runs:
    latest = runs[0]
    latest_url = github_client.run_url(latest)
    st.sidebar.markdown(
        f'<div class="small-mono">Latest run: '
        f'{esc(latest.get("status"))} / {esc(latest.get("conclusion") or "-")}</div>',
        unsafe_allow_html=True,
    )
    st.sidebar.markdown(f"[Open latest run]({latest_url})")
elif runs_error:
    st.sidebar.caption(f"Run history unavailable: {runs_error}")

st.sidebar.divider()
st.sidebar.markdown('<div class="eyebrow">Dispatch</div>', unsafe_allow_html=True)

credential_source = st.sidebar.radio(
    "Credential source",
    ["Repository secrets (recommended)", "Enter credentials"],
    index=0,
)
enter_credentials = credential_source == "Enter credentials"

if enter_credentials:
    st.sidebar.warning(
        "Workflow inputs are visible in GitHub run metadata. Use a demo account "
        "or switch to repository secrets for a funded account."
    )

with st.sidebar.form("dispatch_form", clear_on_submit=False):
    if enter_credentials:
        login = st.text_input("MT5 login", key="dispatch_login")
        password = st.text_input("MT5 password", type="password", key="dispatch_password")
        server = st.text_input("MT5 server", key="dispatch_server")
    else:
        login = password = server = ""

    symbols_input = st.text_input(
        "Symbols",
        value=",".join(config.get("symbols") or ["BTCUSD"]),
    )
    dry_run = st.toggle("Dry run", value=True)
    submitted = st.form_submit_button("Dispatch workflow", use_container_width=True)

if submitted:
    inputs: dict[str, str] = {
        "symbols": symbols_input.strip() or "BTCUSD",
        "dry_run": "true" if dry_run else "false",
    }
    if enter_credentials:
        if not login.strip() or not password or not server.strip():
            st.sidebar.error("Login, password and server are required.")
        else:
            inputs["mt5_login"] = login.strip()
            inputs["mt5_password"] = password
            inputs["mt5_server"] = server.strip()

    if not (enter_credentials and (not login.strip() or not password or not server.strip())):
        try:
            github_client.dispatch(inputs)
            st.sidebar.success("Workflow dispatched.")
            st.session_state["last_dispatch"] = datetime.now(timezone.utc).isoformat(
                timespec="seconds"
            )
            st.cache_data.clear()
            time.sleep(1.0)
            st.rerun()
        except GitHubError as exc:
            st.sidebar.error(f"Dispatch failed: {exc}")
        except requests.RequestException as exc:
            st.sidebar.error(f"Network error: {exc}")

st.sidebar.divider()
st.sidebar.markdown(
    f"[Workflow page]({github_config.workflow_url})  \n"
    f"[Repository](https://github.com/{github_config.repo_slug})"
)
if st.session_state.get("last_dispatch"):
    st.sidebar.caption(f"Last dispatch: {st.session_state['last_dispatch']}")

st.sidebar.divider()
st.sidebar.markdown('<div class="eyebrow">Config</div>', unsafe_allow_html=True)
st.sidebar.caption(
    f"Symbols: {', '.join(config.get('symbols') or ['BTCUSD'])}  \n"
    f"Timeframe: {config.get('timeframe', 'M15')}  \n"
    f"Base lot: {config.get('base_lot', '-')}  \n"
    f"Max levels: {config.get('max_levels', '-')}  \n"
    f"Drawdown limit: {config.get('max_daily_drawdown', '-')}%"
)


# ----------------------------------------------------------------------
# Header
# ----------------------------------------------------------------------
st.markdown(
    f"""
    <div class="hero">
      <div class="eyebrow">MT5 automation / martingale basket</div>
      <h1>Ultimate Flipper</h1>
      <p>
        M15 RSI(7) entries, ATR-spaced grid adds, one take profit for the whole
        basket, and a daily drawdown circuit breaker.
      </p>
      {status_pills(state)}
    </div>
    """,
    unsafe_allow_html=True,
)

if state_error:
    st.error(f"Could not read state.json: {state_error}")
if last_run.get("status") == "error":
    st.error(f"Last run failed: {last_run.get('error')}")
if daily.get("halted"):
    st.warning(
        f"Circuit breaker active: {daily.get('halt_reason') or 'trading halted'} "
        f"on {daily.get('date') or 'today'}."
    )
if not state:
    st.info("No state yet. Dispatch the workflow to create state.json.")
    st.stop()

if last_run.get("status") == "partial":
    errors = last_run.get("errors") or []
    if errors:
        st.warning("Partial run: " + "; ".join(str(item) for item in errors))


# ----------------------------------------------------------------------
# Metrics
# ----------------------------------------------------------------------
equity = account.get("equity")
balance = account.get("balance")
profit = account.get("profit")
drawdown = daily.get("drawdown_pct")
limit = config.get("max_daily_drawdown", 30)
levels = sum(int(basket.get("levels") or 0) for basket in baskets)
volume = sum(float(basket.get("volume") or 0) for basket in baskets)

columns = st.columns(6)
columns[0].metric("Equity", money(equity, currency))
columns[1].metric("Balance", money(balance, currency))
columns[2].metric(
    "Floating P/L",
    money(profit, currency),
    delta=f"{number(profit)} {currency}",
    delta_color="normal" if (profit or 0) >= 0 else "inverse",
)
columns[3].metric(
    "Daily drawdown",
    f"{number(drawdown)}%",
    delta=f"limit {number(limit, 0)}%",
    delta_color="off",
)
columns[4].metric("Active baskets", str(len(baskets)))
columns[5].metric("Open volume", f"{number(volume, 2)} lots / {levels} levels")

stale_age = age_minutes(state.get("updated_at"))
if stale_age is not None and stale_age > 30:
    st.caption(
        f"State has not changed in {stale_age:.0f} minutes. Check the schedule, "
        "the workflow run, or the MT5 login."
    )


# ----------------------------------------------------------------------
# Equity curve
# ----------------------------------------------------------------------
if history:
    points = [item for item in history if item.get("equity") is not None]
    if points:
        times = [parse_time(item.get("time")) for item in points]
        equities = [float(item.get("equity") or 0) for item in points]
        balances = [float(item.get("balance") or 0) for item in points]
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=times,
                y=equities,
                mode="lines",
                name="Equity",
                line={"color": ACCENT, "width": 2},
                fill="tozeroy",
                fillcolor="rgba(74, 222, 128, 0.08)",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=times,
                y=balances,
                mode="lines",
                name="Balance",
                line={"color": BLUE, "width": 1.4, "dash": "dot"},
            )
        )
        fig.update_layout(
            template="plotly_dark",
            height=280,
            margin={"l": 10, "r": 10, "t": 30, "b": 10},
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            legend={"orientation": "h", "y": 1.12, "x": 0},
            xaxis={"showgrid": False},
            yaxis={"gridcolor": "rgba(148, 163, 184, 0.12)"},
        )
        st.markdown('<div class="section-title">Equity curve</div>', unsafe_allow_html=True)
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})


# ----------------------------------------------------------------------
# Price chart
# ----------------------------------------------------------------------
st.markdown('<div class="section-title">Market</div>', unsafe_allow_html=True)

if not symbols_state:
    st.info("No symbol data in state.json yet.")
else:
    symbol_names = list(symbols_state.keys())
    selected = symbol_names[0]
    if len(symbol_names) > 1:
        selected = st.selectbox("Symbol", symbol_names, index=0)

    payload = symbols_state.get(selected) or {}
    chart = payload.get("chart") or []
    basket = payload.get("basket")

    if payload.get("error"):
        st.error(f"{selected}: {payload['error']}")

    if chart:
        times = [
            datetime.fromtimestamp(int(candle["time"]), tz=timezone.utc)
            for candle in chart
            if candle.get("time")
        ]
        closes = [float(candle.get("close") or 0) for candle in chart]
        rsi_values = rsi_series(closes, int(config.get("rsi_period") or 7))

        fig = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            row_heights=[0.72, 0.28],
            vertical_spacing=0.04,
        )
        fig.add_trace(
            go.Candlestick(
                x=times,
                open=[float(c.get("open") or 0) for c in chart],
                high=[float(c.get("high") or 0) for c in chart],
                low=[float(c.get("low") or 0) for c in chart],
                close=closes,
                name=selected,
                increasing_line_color=ACCENT,
                decreasing_line_color=RED,
                increasing_fillcolor="rgba(74, 222, 128, 0.35)",
                decreasing_fillcolor="rgba(248, 113, 113, 0.35)",
            ),
            row=1,
            col=1,
        )

        if basket:
            avg = basket.get("avg_entry")
            tp = basket.get("tp")
            if avg:
                fig.add_hline(
                    y=float(avg),
                    line_dash="dot",
                    line_color=BLUE,
                    line_width=1.2,
                    row=1,
                    col=1,
                    annotation_text="Avg entry",
                    annotation_position="bottom right",
                )
            if tp:
                fig.add_hline(
                    y=float(tp),
                    line_dash="dash",
                    line_color=ACCENT,
                    line_width=1.2,
                    row=1,
                    col=1,
                    annotation_text="Basket TP",
                    annotation_position="top right",
                )

        rsi_x = times[-len(rsi_values) :] if rsi_values else []
        rsi_y = rsi_values[-len(rsi_x) :] if rsi_x else []
        fig.add_trace(
            go.Scatter(
                x=rsi_x,
                y=rsi_y,
                mode="lines",
                name="RSI",
                line={"color": AMBER, "width": 1.4},
            ),
            row=2,
            col=1,
        )
        fig.add_hline(
            y=float(config.get("rsi_oversold") or 30),
            line_dash="dot",
            line_color=RED,
            line_width=1,
            row=2,
            col=1,
        )
        fig.add_hline(
            y=float(config.get("rsi_overbought") or 70),
            line_dash="dot",
            line_color=ACCENT,
            line_width=1,
            row=2,
            col=1,
        )
        fig.update_layout(
            template="plotly_dark",
            height=560,
            margin={"l": 10, "r": 10, "t": 30, "b": 10},
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            xaxis_rangeslider_visible=False,
            showlegend=False,
        )
        fig.update_xaxes(showgrid=False)
        fig.update_yaxes(gridcolor="rgba(148, 163, 184, 0.12)")
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

        info_cols = st.columns(5)
        info_cols[0].metric("Price", number(payload.get("price"), 2))
        info_cols[1].metric("RSI", number(payload.get("rsi"), 2))
        info_cols[2].metric("ATR", number(payload.get("atr"), 2))
        info_cols[3].metric("Spread", f"{number(payload.get('spread_points'), 0)} pts")
        signal = (payload.get("signal") or {}).get("direction") or "NEUTRAL"
        info_cols[4].metric("Signal", signal)
    else:
        st.info(f"No candles stored for {selected}.")


# ----------------------------------------------------------------------
# Baskets and positions
# ----------------------------------------------------------------------
st.markdown('<div class="section-title">Active baskets</div>', unsafe_allow_html=True)

if not baskets:
    st.info("No active baskets. The bot is flat.")
else:
    for basket in baskets:
        direction = basket.get("direction") or "-"
        symbol = basket.get("symbol") or "-"
        side_class = "green" if direction == "BUY" else "red"
        st.markdown(
            f"""
            <div class="card">
              <div class="basket-head">
                <div class="basket-title">{esc(symbol)} / {esc(direction)}</div>
                <div class="basket-meta">
                  {esc(basket.get("levels"))} levels /
                  {number(basket.get("volume"), 2)} lots /
                  P/L {money(basket.get("profit"), currency)}
                </div>
              </div>
              <div class="pill-row">
                <span class="pill {side_class}">{esc(direction)}</span>
                <span class="pill">AVG {number(basket.get("avg_entry"), 2)}</span>
                <span class="pill blue">TP {number(basket.get("tp"), 2)}</span>
                <span class="pill">LAST {number(basket.get("last_entry"), 2)}</span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        positions = basket.get("positions") or []
        if positions:
            rows = [
                {
                    "Ticket": position.get("ticket"),
                    "Side": position.get("side"),
                    "Volume": position.get("volume"),
                    "Open": position.get("price_open"),
                    "Current": position.get("price_current"),
                    "TP": position.get("tp"),
                    "P/L": position.get("profit"),
                    "Comment": position.get("comment"),
                }
                for position in positions
            ]
            st.dataframe(rows, hide_index=True, use_container_width=True)
        st.write("")


# ----------------------------------------------------------------------
# Actions
# ----------------------------------------------------------------------
st.markdown('<div class="section-title">Recent actions</div>', unsafe_allow_html=True)
actions = state.get("actions") or []
if not actions:
    st.info("No actions recorded yet.")
else:
    rows = []
    for action in reversed(actions[-30:]):
        rows.append(
            {
                "Time": action.get("time"),
                "Action": action.get("action"),
                "Symbol": action.get("symbol"),
                "Side": action.get("side"),
                "Volume": action.get("volume"),
                "TP": action.get("tp"),
                "OK": "yes" if action.get("ok") is True else ("no" if action.get("ok") is False else ""),
                "Detail": action.get("reason")
                or action.get("error")
                or action.get("comment")
                or "",
            }
        )
    st.dataframe(rows, hide_index=True, use_container_width=True)


# ----------------------------------------------------------------------
# Run history
# ----------------------------------------------------------------------
st.markdown('<div class="section-title">Workflow runs</div>', unsafe_allow_html=True)
if runs_error:
    st.caption(f"Run history unavailable: {runs_error}")
elif not runs:
    st.info("No workflow runs found.")
else:
    rows = []
    for run in runs[:10]:
        rows.append(
            {
                "Created": run.get("created_at"),
                "Event": run.get("event"),
                "Status": run.get("status"),
                "Conclusion": run.get("conclusion"),
                "Run": github_client.run_url(run),
            }
        )
    st.dataframe(
        rows,
        hide_index=True,
        use_container_width=True,
        column_config={
            "Run": st.column_config.LinkColumn("Run", display_text="open"),
        },
    )

st.caption(
    "Credentials entered in the dispatch form are sent as workflow inputs and are "
    "visible in GitHub run metadata. Repository secrets are the safer default."
)
