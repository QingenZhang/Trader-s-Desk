"""Market page, M1 half (design 6.8). Run with `desk dashboard`.

Reads the store through one short read-only connection per refresh and
caches the result keyed by the latest ingest run and verdict, so most views
never touch the database file and jobs can always write (design 4.1).
"""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from trader_desk.clock import fred_today
from trader_desk import config, store
from trader_desk.dashboard import render
from trader_desk.dashboard.view import Page, build_page

st.set_page_config(page_title="Trader's Desk · Market", layout="wide")


def _cache_key() -> tuple:
    try:
        with store.read() as con:
            a = store.latest_ingest_run(con)
            b = con.execute("SELECT max(created_at) FROM verdicts").fetchone()[0]
            c = con.execute("SELECT count(*), max(acknowledged_at) FROM alerts").fetchone()
        return (a, str(b), str(c), fred_today().isoformat())
    except FileNotFoundError:
        return ("missing",)
    except store.StoreBusy:
        return ("busy",)


@st.cache_data(show_spinner=False)
def load(key: tuple) -> Page | None:
    if key in (("missing",), ("busy",)):
        return None
    with store.read() as con:
        return build_page(con)


def ism_form(page: Page) -> None:
    label = f"Enter {page.ism_due} ISM PMI" if page.ism_due else "Enter or correct ISM PMI"
    with st.expander(label, expanded=bool(page.ism_due)):
        with st.form("ism"):
            cols = st.columns(4)
            default_month = (pd.Timestamp(fred_today()) - pd.DateOffset(months=1)).strftime("%Y-%m")
            month = cols[0].text_input("Month (YYYY-MM)", value=default_month)
            value = cols[1].number_input("PMI", min_value=25.0, max_value=75.0, value=50.0, step=0.1)
            released = cols[2].date_input("Official release date", value=fred_today())
            correct = cols[3].checkbox("Correction")
            if st.form_submit_button("Save"):
                from trader_desk.engines.m1_macro.runner import run_m1
                from trader_desk.ingest.manual import EntryError, enter_value
                try:
                    with store.write() as con:
                        enter_value(con, "ism_mfg", date.fromisoformat(f"{month}-01"), float(value), released,
                                    correct=correct)
                    rep = run_m1(mode="if_needed", fetch=False)
                    st.success(" ".join(rep.messages) or "Saved.")
                    st.cache_data.clear()
                except (EntryError, ValueError) as exc:
                    st.error(str(exc))
                except store.StoreBusy as exc:
                    st.error(str(exc))


def alert_banners(page: Page) -> None:
    for a in page.alerts:
        retracted = a.get("retracted_at") is not None and not pd.isna(a.get("retracted_at"))
        text = f"**{a['message']}**"
        if a.get("m5_impact"):
            text += f"  \nWhat M5 would change: {a['m5_impact']}"
        if retracted:
            text = f"~~{a['message']}~~  \n{a['retracted_reason']}"
        cols = st.columns([12, 1])
        (cols[0].info if retracted else cols[0].warning)(text)
        if cols[1].button("Dismiss", key=f"ack_{a['alert_id']}"):
            with store.write() as con:
                con.execute("UPDATE alerts SET acknowledged_at = ? WHERE alert_id = ?", [datetime.now(), a["alert_id"]])
            st.cache_data.clear()
            st.rerun()


def full_chart(page: Page) -> None:
    cards = [c for c in page.cards + page.other_cards if c.full is not None and len(c.full)]
    if not cards:
        return
    names = {f"{c.title}": c for c in cards}
    choice = st.selectbox("Open the full chart for", ["(choose a card)"] + list(names))
    if choice not in names:
        return
    c = names[choice]
    s = c.full
    fig = go.Figure(go.Scatter(x=s.index, y=s.values, mode="lines", line=dict(color="#1F3A5F", width=1.6), name=c.title))
    if page.nber is not None and not page.nber.empty:
        rec = page.nber[page.nber == 1]
        if not rec.empty:
            groups = (rec.index.to_series().diff() > pd.Timedelta(days=40)).cumsum()
            for _, g in rec.groupby(groups.values):
                fig.add_vrect(x0=g.index[0], x1=g.index[-1] + pd.DateOffset(months=1), fillcolor="#A3A8B0",
                              opacity=0.25, line_width=0)
    if c.threshold is not None:
        fig.add_hline(y=c.threshold, line_dash="dash", line_color="#8A909A", annotation_text=c.threshold_label)
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=30, b=10), plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF",
                      title=c.title, xaxis=dict(rangeslider=dict(visible=True)))
    st.plotly_chart(fig, use_container_width=True)


def main() -> None:
    st.html(render.CSS)
    page = load(_cache_key())
    if page is None:
        st.info(f"No desk database yet at {store.db_path()}. Run `desk backfill` then `desk run m1` "
                "(or `desk demo-db` for synthetic data).")
        return
    st.html(render.status_strip(page))
    alert_banners(page)
    if page.checks is not None and not page.checks.empty:
        with st.expander(f"Data checks ({len(page.checks)} open)"):
            st.dataframe(page.checks[["severity", "check_name", "series_key", "message"]], hide_index=True)
    ism_form(page)
    left, right = st.columns([3, 1], gap="medium")
    with left:
        st.html(render.headline(page))
    with right:
        st.html(render.side_boxes(page))
    if page.has_verdict:
        head = st.columns([6, 1])
        head[0].markdown("#### Rule evidence")
        show_all = head[1].toggle("Show all 13 rules")
        st.html(render.rule_tables(page.all_tables if show_all else page.tables))
        st.html(render.phase_strip(page.history, page.nber))
    st.html(render.card_grid(page.cards, "Classifier inputs",
                             "5-year sparklines · percentile vs 20 years · choose a card below for the full chart"))
    full_chart(page)
    with st.expander("More indicators"):
        st.html(render.card_grid(page.other_cards, "Growth, labor, inflation, rates, liquidity and other"))
    st.caption(f"Rules: config/rules/m1_classifier.yaml v{config.load_rules().get('version')} · "
               "Sentiment and valuation (M2) will sit below this section.")


main()
