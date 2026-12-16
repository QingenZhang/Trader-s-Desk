"""HTML for the Market page, following docs/demo/m1-macro-preview.html."""

from __future__ import annotations

import base64
from html import escape

import numpy as np
import pandas as pd

from trader_desk.dashboard.view import PHASE_COLORS, Card, Page, RuleTable, fmt_num

INK, MUTED, BODY, LINE = "#16181D", "#5B616B", "#3D424B", "#E4E5E8"
DISPLAY = "'Space Grotesk', sans-serif"

CSS = """
<style>
@import url("https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=Space+Grotesk:wght@500;600&display=swap");
.stApp{background:#F6F6F4}
.desk{font-family:Inter,system-ui,sans-serif;color:#16181D}
.num{font-variant-numeric:tabular-nums}
.panel{background:#FFFFFF;border:1px solid #E4E5E8;border-radius:10px;padding:18px 20px}
.eyebrow{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:#5B616B}
.desk h1{margin:0;font-family:'Space Grotesk',sans-serif;font-weight:500;font-size:52px;line-height:1.05;letter-spacing:-.02em}
.desk h2{margin:0;font-family:'Space Grotesk',sans-serif;font-size:20px;font-weight:500}
.desk table.t{border-collapse:separate;border-spacing:0;width:100%;font-size:13px}
.desk .t th,.desk .t td{padding:10px 12px;border-bottom:1px solid #ECEDEF;text-align:left}
.desk .t thead th{font-size:11px;font-weight:500;letter-spacing:.06em;text-transform:uppercase;color:#5B616B;padding-top:0}
.desk .t td.r,.desk .t th.r{text-align:right;white-space:nowrap}
.desk .t tbody tr:last-child td{border-bottom:0}
.pill{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:999px;font-size:12px;white-space:nowrap}
.dot{width:7px;height:7px;border-radius:50%;display:inline-block}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:16px}
</style>
"""

STATUS_PILL = {
    "met": ("#E6F0EA", "#1E5B3A", "#2E7D55", "Met"),
    "not_met": ("#F1F2F4", "#4A4F58", "#A3A8B0", "Not met"),
    "no_data": ("#FBF0DC", "#7A4B05", "#D08A16", "No data"),
}


def svg_img(svg: str, height: int, alt: str = "") -> str:
    """Streamlit's HTML sanitizer drops inline <svg>, so SVG goes in as an image."""
    if "xmlns" not in svg[:80]:
        svg = svg.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ', 1)
    data = base64.b64encode(svg.encode()).decode()
    return f'<img src="data:image/svg+xml;base64,{data}" alt="{escape(alt)}" style="width:100%;height:{height}px;display:block">'


def pill(bg: str, fg: str, dot: str, text: str) -> str:
    return (f'<span class="pill" style="background:{bg};color:{fg}"><span class="dot" style="background:{dot}"></span>'
            f"{escape(text)}</span>")


def status_strip(p: Page) -> str:
    parts = [f'<span style="display:inline-flex;align-items:center;gap:6px"><span class="dot" style="background:#2E7D55"></span>{escape(p.freshness)}</span>']
    if p.checks is not None and not p.checks.empty:
        n = len(p.checks)
        fails = int((p.checks["severity"] == "fail").sum())
        parts.append(pill("#FBF0DC", "#7A4B05", "#D08A16" if not fails else "#B3261E",
                          f"{n} data warning{'s' if n > 1 else ''}" + (f", {fails} failing" if fails else "")))
    if p.ism_due:
        parts.append(pill("#FBF0DC", "#7A4B05", "#D08A16", f"Enter {p.ism_due} ISM PMI"))
    return (f'<div class="desk" style="display:flex;justify-content:space-between;align-items:center;gap:16px;'
            f'flex-wrap:wrap;padding:6px 0 14px;border-bottom:1px solid {LINE}">'
            f'<span style="font-family:{DISPLAY};font-weight:600;font-size:17px">Trader\'s Desk · Market</span>'
            f'<div style="display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:{BODY}">{"".join(parts)}</div></div>')


def headline(p: Page) -> str:
    if not p.has_verdict:
        return ('<div class="desk panel"><h2>No verdict yet</h2><p style="color:#3D424B">Load data with '
                '<code>desk backfill</code>, then run <code>desk run m1</code>. The first run seeds 24 months.</p></div>')
    eyebrow = f"Macro cycle · monthly run {p.as_of:%b %-d}, after the {pd.Timestamp(p.run_month) - pd.DateOffset(months=1):%B} jobs report"
    conf = "".join(f'<span><strong style="color:{INK};font-weight:600">{escape(a)}</strong> {escape(b)}</span>'
                   for a, b in p.confidence_line)
    conf += f"<span>Next run about {p.next_run:%b %-d}</span>"
    tags = ""
    if p.provisional:
        missing = ", ".join(p.missing_inputs) or "an input"
        tags += pill("#FBF0DC", "#7A4B05", "#D08A16", f"Provisional: {missing} missing")
    shadow = pill("#FBF0DC", "#7A4B05", "#D08A16", p.shadow_line) if p.shadow_disagrees else \
        f'<span style="font-size:13px;color:#8A909A">{escape(p.shadow_line)}</span>'
    if p.note:
        note = (f'<p style="margin:0;font-size:15px;line-height:1.6;color:#24272D;max-width:760px">{escape(p.note)}</p>'
                f'<div style="font-size:12px;color:{MUTED}">Written by Claude from this run\'s rule evidence. '
                f"It explains the verdict and never changes it.</div>")
    else:
        note = f'<div style="font-size:13px;color:{MUTED}">No Claude note for this run; the rule checklist below is the explanation.</div>'
    return f"""<div class="desk" style="display:flex;flex-direction:column;gap:14px">
<div class="eyebrow" style="font-size:12px">{escape(eyebrow)}</div>
<h1>{escape(p.headline_phase)} <span style="color:#A3A8B0">·</span> {escape(p.headline_regime)}</h1>
<div class="num" style="display:flex;gap:18px;flex-wrap:wrap;font-size:15px;color:{BODY}">{conf}</div>
<div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">{tags}{shadow}</div>
<div class="panel" style="display:flex;flex-direction:column;gap:8px">{note}</div></div>"""


def side_boxes(p: Page) -> str:
    if not p.has_verdict:
        return ""
    r = p.regime
    regime = f"""<div class="panel" style="display:flex;flex-direction:column;gap:10px">
<div class="eyebrow">Rate regime</div>
<div style="font-family:{DISPLAY};font-size:24px;font-weight:500">{escape(r['name'])}</div>
<div class="num" style="display:flex;flex-direction:column;gap:6px;font-size:13px;color:{BODY}">
<div style="display:flex;justify-content:space-between"><span>Fed funds, {r['window']}m change</span><span style="color:{INK}">{fmt_num(r['fed_change'], 2, True)}</span></div>
<div style="display:flex;justify-content:space-between"><span>2y minus fed funds</span><span style="color:{INK}">{fmt_num(r['market_spread'], 2, True)}</span></div>
<div style="display:flex;justify-content:space-between"><span>Easing / tightening at</span><span style="color:{INK}">±{r['move']:.2f}</span></div>
</div></div>"""
    weekly = ""
    if p.weekly:
        w = p.weekly
        items = "".join(f"<li>{escape(x)}</li>" for x in w["lines"])
        weekly = f"""<div class="panel" style="display:flex;flex-direction:column;gap:10px;margin-top:16px">
<div class="eyebrow">Weekly check · {w['as_of']:%b %-d}</div>
<div style="display:flex;align-items:baseline;gap:8px"><span class="num" style="font-family:{DISPLAY};font-size:24px;font-weight:500">{w['met']} of {w['total']}</span><span style="font-size:13px;color:{BODY}">Recession rules</span></div>
<ul style="margin:0;padding-left:18px;font-size:13px;line-height:1.55;color:{BODY}">{items}</ul></div>"""
    return f'<div class="desk">{regime}{weekly}</div>'


def rule_table(t: RuleTable) -> str:
    rows = "".join(
        f'<tr><td><span style="color:{MUTED}">{r.rule_id}</span>&nbsp; {escape(r.text)}</td>'
        f'<td class="r num">{escape(r.now)}</td><td class="r num" style="color:{MUTED}">{escape(r.needs)}</td>'
        f'<td class="r">{pill(*STATUS_PILL[r.status])}</td></tr>'
        for r in t.rows)
    needs = t.needs if t.needs != "unknown" else "n/a"
    return f"""<div style="flex:1 1 420px;min-width:0">
<div style="display:flex;justify-content:space-between;align-items:baseline;margin-bottom:8px">
<span style="font-weight:600;font-size:15px">{escape(t.title)}</span>
<span class="num" style="font-size:13px;color:{BODY}">{t.met} of {t.total} met · needs {needs}</span></div>
<table class="t"><thead><tr><th>Rule</th><th class="r">Now</th><th class="r">Needs</th><th class="r">Status</th></tr></thead>
<tbody>{rows}</tbody></table></div>"""


def rule_tables(tables: list[RuleTable]) -> str:
    return (f'<div class="desk panel" style="display:flex;flex-wrap:wrap;gap:32px">'
            f'{"".join(rule_table(t) for t in tables)}</div>')


def phase_strip(hist: pd.DataFrame, nber: pd.Series | None, width: int = 1100) -> str:
    if hist is None or hist.empty:
        return ""
    months = pd.PeriodIndex(pd.to_datetime(hist["run_month"]), freq="M")
    start, end = months.min(), months.max()
    n = (end - start).n + 1
    w = width / n
    rects = []
    for m, phase, kind in zip(months, hist["confirmed_phase"], hist["run_kind"]):
        x = (m - start).n * w
        op = "0.55" if kind == "seed" else "1"
        rects.append(f'<rect x="{x:.2f}" y="0" width="{w:.2f}" height="36" fill="{PHASE_COLORS[phase]}" fill-opacity="{op}" shape-rendering="crispEdges">'
                     f'<title>{m.strftime("%b %Y")}: {phase}{" (replayed)" if kind == "seed" else ""}</title></rect>')
    if nber is not None and not nber.empty:
        rec = nber[(nber == 1)]
        for ts in rec.index:
            m = pd.Period(ts, "M")
            if start <= m <= end:
                rects.append(f'<rect x="{(m - start).n * w:.2f}" y="44" width="{w + 0.5:.2f}" height="4" fill="#A3A8B0"/>')
    years = sorted({m.year for m in months})
    step = max(1, len(years) // 8)
    ticks = "".join(
        f'<text x="{(pd.Period(f"{y}-01", "M") - start).n * w:.1f}" y="68" font-size="12" fill="{MUTED}">{y}</text>'
        for y in years[::step] if pd.Period(f"{y}-01", "M") >= start)
    legend = "".join(
        f'<span style="display:inline-flex;align-items:center;gap:6px"><span style="width:10px;height:10px;background:{c};display:inline-block"></span>{name}</span>'
        for name, c in (("Early", PHASE_COLORS["early"]), ("Mid", PHASE_COLORS["mid"]), ("Late", PHASE_COLORS["late"]),
                        ("Recession", PHASE_COLORS["recession"])))
    legend += '<span style="display:inline-flex;align-items:center;gap:6px"><span style="width:14px;height:4px;background:#A3A8B0;display:inline-block"></span>NBER recession</span>'
    first = hist["run_kind"].iloc[0]
    sub = "faded months were replayed at first run" if (hist["run_kind"] == "seed").any() else ""
    return f"""<div class="desk panel" style="display:flex;flex-direction:column;gap:14px">
<div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:12px;align-items:center">
<h2>Phase history since {start.strftime('%b %Y')}</h2>
<div style="display:flex;gap:14px;flex-wrap:wrap;font-size:13px;color:{BODY}">{legend}</div></div>
{svg_img(f'<svg viewBox="0 0 {width} 76" width="{width}" height="76" preserveAspectRatio="none" font-family="Inter, sans-serif">{"".join(rects)}{ticks}</svg>', 76, "Confirmed phase by month")}
<div style="font-size:12px;color:{MUTED}">{sub}</div></div>"""


def sparkline(values: list[float], threshold: float | None, w: int = 220, h: int = 44) -> str:
    if len(values) < 2:
        return f'<div style="height:{h}px"></div>'
    lo, hi = min(values), max(values)
    if threshold is not None:
        lo, hi = min(lo, threshold), max(hi, threshold)
    rng = (hi - lo) or 1.0
    xs = np.linspace(0, w, len(values))
    ys = [h - 4 - (v - lo) / rng * (h - 8) for v in values]
    path = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(zip(xs, ys)))
    extra = ""
    if threshold is not None:
        ty = h - 4 - (threshold - lo) / rng * (h - 8)
        extra = f'<line x1="0" x2="{w}" y1="{ty:.1f}" y2="{ty:.1f}" stroke="#A3A8B0" stroke-dasharray="4 3"/>'
    svg = (f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" preserveAspectRatio="none">{extra}'
           f'<path d="{path}" fill="none" stroke="#1F3A5F" stroke-width="1.6" vector-effect="non-scaling-stroke"/>'
           f'<circle cx="{xs[-1]:.1f}" cy="{ys[-1]:.1f}" r="2.6" fill="#1F3A5F"/></svg>')
    return svg_img(svg, h, "5-year sparkline")


def _value(c: Card) -> str:
    if c.value is None:
        return "—"
    v = c.value
    digits = 0 if abs(v) >= 1000 or c.key == "claims_4wk" else 1 if c.units in ("%",) and c.key in ("unrate", "core_pce", "indpro") else 2
    if c.key in ("ism_mfg",):
        digits = 1
    return fmt_num(v, digits) + ("k" if c.units == "k" else "")


def card(c: Card) -> str:
    unit = "" if c.units in ("k", "index", "") else c.units
    pct = f"{c.percentile:.0f}th pct · 20y" if c.percentile is not None else ""
    foot = c.threshold_label or c.footnote or ""
    return f"""<div class="panel" style="display:flex;flex-direction:column;gap:8px;padding:16px 18px">
<div style="display:flex;justify-content:space-between" class="eyebrow"><span>{escape(c.group)}</span><span style="text-transform:none;letter-spacing:0">{escape(c.tag)}</span></div>
<div style="font-weight:500;font-size:15px">{escape(c.title)}</div>
<div style="display:flex;align-items:baseline;gap:6px"><span class="num" style="font-family:{DISPLAY};font-size:30px;font-weight:500">{_value(c)}</span><span style="color:{BODY};font-size:15px">{escape(unit)}</span><span style="font-size:13px;color:{MUTED};margin-left:4px">{escape(c.date_label)}</span></div>
{sparkline(c.spark, c.threshold)}
<div class="num" style="display:flex;justify-content:space-between;font-size:13px;color:{BODY}"><span>{escape(c.change_label)}</span><span>{pct}</span></div>
<div style="font-size:12px;color:{MUTED};min-height:14px">{escape(foot)}</div></div>"""


def card_grid(cards: list[Card], title: str, subtitle: str = "") -> str:
    return f"""<div class="desk" style="display:flex;flex-direction:column;gap:14px">
<div style="display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px"><h2>{escape(title)}</h2>
<span style="font-size:13px;color:{MUTED}">{escape(subtitle)}</span></div>
<div class="cards">{''.join(card(c) for c in cards)}</div></div>"""
