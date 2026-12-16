"""Dashboard smoke test against a fixture database (spec 11)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from trader_desk import store
from trader_desk.dashboard import render
from trader_desk.dashboard.view import build_page
from trader_desk.demo import build_demo


def test_page_builds_and_renders_from_demo_db(desk):
    build_demo(date(2026, 12, 16))
    with store.read() as con:
        page = build_page(con, today=date(2026, 12, 16))
    assert page.has_verdict and page.headline_phase.endswith("cycle")
    assert page.shadow_line == "Backtested version: after Phase 2"
    assert len(page.cards) == 10 and page.weekly is not None
    html = render.headline(page) + render.rule_tables(page.tables) + render.phase_strip(page.history, page.nber)
    html += render.card_grid(page.cards, "Classifier inputs")
    assert "Late cycle" in html or "Mid cycle" in html or "Recession" in html
    assert "data:image/svg+xml" in html


def test_streamlit_app_runs_without_errors(desk):
    from streamlit.testing.v1 import AppTest
    build_demo(date(2026, 12, 16))
    app = Path(__file__).parent.parent / "trader_desk" / "dashboard" / "app.py"
    at = AppTest.from_file(str(app), default_timeout=60).run()
    assert not at.exception
    at.toggle[0].set_value(True).run()   # show all 13 rules
    assert not at.exception


def test_empty_database_shows_setup_hint(desk):
    with store.read() as con:
        page = build_page(con)
    assert not page.has_verdict
    assert "desk backfill" in render.headline(page)
