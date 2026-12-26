#!/usr/bin/env python3
"""Static, responsive dashboard renderer for NGX Watcher."""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from pathlib import Path

APP_VERSION = "1.0.0"


def money(value: float | None) -> str:
    if value is None:
        return "—"
    return f"₦{value:,.2f}".rstrip("0").rstrip(".")


def price_trend(change_pct: float | None) -> str:
    """Render a quiet prior-close direction marker with its one-decimal change."""
    if change_pct is None:
        return ""
    if abs(change_pct) < 0.0001:
        return '<span class="price-trend flat" role="img" aria-label="Unchanged, 0.0% versus prior close" title="Unchanged, 0.0% versus prior close">— 0.0%</span>'
    direction = "up" if change_pct > 0 else "down"
    symbol = "▲" if direction == "up" else "▼"
    label = f"{direction.title()} {abs(change_pct):.1f}% versus prior close"
    return f'<span class="price-trend {direction}" role="img" aria-label="{label}" title="{label}">{symbol} {abs(change_pct):.1f}%</span>'


def price_display(row: dict) -> str:
    return f'<span class="price-display">{money(row.get("close"))}{price_trend(row.get("price_change"))}</span>'


def index_value(value: float | None) -> str:
    """Format a market index level separately from naira-denominated securities."""
    return f"{value:,.2f}" if value is not None else "—"


def signed_percent(value: float | None) -> str:
    return f"{value:+.1f}%" if value is not None else "Not available"


def market_pulse_card(pulse: dict | None) -> str:
    """Render a source-backed NGX 30 regime snapshot, never a synthetic chart."""
    if not pulse or pulse.get("close") is None:
        return '''<div class="market-pulse unavailable-pulse"><div class="pulse-heading"><span>NGX 30 market pulse</span><small>Index feed unavailable</small></div><strong>—</strong><p>Market context will return when the verified index source recovers.</p></div>'''

    change = pulse.get("change_pct")
    daily_tone = "up" if isinstance(change, (int, float)) and change > 0 else "down" if isinstance(change, (int, float)) and change < 0 else "flat"
    daily_arrow = "▲" if daily_tone == "up" else "▼" if daily_tone == "down" else "—"
    distance = pulse.get("daily_distance")
    trend = "Above 200D" if isinstance(distance, (int, float)) and distance >= 0 else "Below 200D" if isinstance(distance, (int, float)) else "200D pending"
    trend_tone = "up" if isinstance(distance, (int, float)) and distance >= 0 else "down" if isinstance(distance, (int, float)) else "flat"
    month = pulse.get("month_change_pct")
    return f'''<div class="market-pulse">
      <div class="pulse-heading"><span>NGX 30 market pulse</span><small>Broad-market context</small></div>
      <div class="pulse-main"><div><strong>{index_value(pulse.get("close"))}</strong></div><span class="pulse-change {daily_tone}">{daily_arrow} {signed_percent(change)} <small>today</small></span></div>
      <div class="pulse-metrics"><span><b class="{trend_tone}">{trend}</b><small>{signed_percent(distance)} vs 200D</small></span><span><b>{signed_percent(month)}</b><small>1-month change</small></span></div>
    </div>'''


def distance(value: float | None) -> tuple[str, str]:
    """Return display text and a restrained graduated semantic colour tier."""
    if value is None:
        return "Not available", "muted"

    side = "Above" if value >= 0 else "Below"
    magnitude = abs(value)
    if magnitude <= 5:
        tone = "near"
    elif value > 0:
        tone = (
            "positive-1" if magnitude <= 25 else
            "positive-2" if magnitude <= 75 else
            "positive-3" if magnitude <= 150 else
            "positive-4"
        )
    else:
        tone = (
            "negative-1" if magnitude <= 10 else
            "negative-2" if magnitude <= 20 else
            "negative-3" if magnitude <= 30 else
            "negative-4"
        )
    return f"{side} {magnitude:.1f}%", tone


def badge(value: float | None) -> str:
    text, tone = distance(value)
    return f'<span class="badge {tone}"><span aria-hidden="true">●</span>{text}</span>'


def primary_signal(row: dict) -> tuple[str, str, str]:
    """Return the one compact signal that leads each row/card."""
    daily = row.get("daily_distance")
    weekly = row.get("weekly_distance")
    if daily is not None and abs(daily) <= 5:
        return "Near 200D", "near", "near"
    if weekly is not None and abs(weekly) <= 5:
        return "Near 200W", "near", "near"
    if daily is not None and daily < 0:
        return "Below 200D", "negative-2" if daily <= -10 else "negative-1", "below"
    if daily is not None and daily > 0:
        return "Above 200D", "positive-2" if daily > 25 else "positive-1", "above"
    return "Trend data pending", "muted", "unknown"


def number_attr(value: float | None, fallback: float = 999999.0) -> str:
    return str(value if value is not None else fallback)


def metric(label: str, value: str, percent: float | None) -> str:
    distance_badge = badge(percent) if percent is not None else ""
    return f'''<div class="metric"><span class="metric-label">{escape(label)}</span><strong>{value}</strong>{distance_badge}</div>'''


def target_state(target: dict) -> str:
    """Classify a target visually without changing its symmetric alert semantics."""
    distance = target.get("distance")
    near_pct = target.get("near_pct", 5.0)
    role = target.get("role", "entry")
    if distance is None:
        return "target-watch"
    if abs(distance) <= near_pct:
        return "target-near"
    reached = (role == "entry" and distance <= 0) or (role == "exit" and distance >= 0)
    return "target-ready" if reached else "target-watch"


def target_levels(targets: list[dict]) -> str:
    """Render each monitored level with a compact state cue."""
    if not targets:
        return "—"
    levels: list[str] = []
    for target in targets:
        state = target_state(target)
        label = f"Price target · {state.title()}"
        levels.append(
            f'<span class="target-level {state}" title="{escape(label)}">'
            f'<span class="target-dot" aria-hidden="true">●</span>'
            f'<span>{escape(target["label"])}</span></span>'
        )
    return "".join(levels)


def target_indicator(targets: list[dict]) -> str:
    """Show only actionable or nearby target cues next to a security name."""
    if not targets:
        return ""
    states = [target_state(target) for target in targets]
    if "target-ready" in states:
        state = "target-ready"
        description = "A monitored target is on its actionable side"
    elif "target-near" in states:
        state = "target-near"
        description = "A monitored target is nearby"
    else:
        return ""
    return (
        f'<span class="target-indicator {state}" title="{description}" aria-label="{description}">'
        '<span class="target-indicator-mark" aria-hidden="true">✱</span></span>'
    )


def has_near_target(targets: list[dict]) -> bool:
    """Return true only for a target inside its configured symmetric proximity band."""
    return any(
        target.get("distance") is not None
        and abs(target["distance"]) <= target.get("near_pct", 5.0)
        for target in targets
    )


def has_near_key_level(row: dict) -> bool:
    """A key level is the existing 200D or completed 200W proximity condition."""
    return any(
        value is not None and abs(value) <= 5
        for value in (row.get("daily_distance"), row.get("weekly_distance"))
    )


def community_liquidity(row: dict) -> str:
    """Render a supplied qualitative liquidity score using a range's lower bound."""
    score = row.get("community_liquidity")
    if not score:
        return ""
    display_score = str(score).strip().replace("–", "-").split("-", 1)[0].strip()
    if not display_score:
        return ""
    try:
        score_value = int(display_score)
    except ValueError:
        score_value = 0
    liquidity_tone = "high" if score_value >= 4 else "medium" if score_value in (2, 3) else "low" if score_value == 1 else "neutral"
    label = f"Community liquidity {display_score}/5, qualitative assessment"
    return f'<span class="liquidity liquidity-{liquidity_tone}" title="{escape(label)}">{escape(display_score)}/5</span>'


def row_attributes(row: dict, signal_state: str, has_target: bool, index: int) -> str:
    searchable = f"{row['name']} {row['symbol']}".lower()
    near_target = has_near_target(row.get("targets", []))
    near_key = has_near_key_level(row)
    return (
        f'data-key="{escape(row["symbol"])}-{index}" '
        f'data-search="{escape(searchable)}" '
        f'data-state="{signal_state}" data-target="{str(has_target).lower()}" '
        f'data-near-target="{str(near_target).lower()}" data-near-key="{str(near_key).lower()}" '
        f'data-order="{index}" data-daily="{number_attr(row.get("daily_distance"))}" '
        f'data-ath="{number_attr(row.get("ath_distance"), 0.0)}"'
    )


def write_report(
    path: Path,
    as_of: str,
    rows: list[dict],
    summary: dict,
    refreshed_at: datetime | None = None,
    source_label: str = "AFX",
    market_pulse: dict | None = None,
) -> None:
    """Atomically write a standalone, interactive watchlist dashboard."""
    refreshed_at = refreshed_at or datetime.now(timezone.utc)
    generated = refreshed_at.astimezone(timezone.utc).strftime("%d %b %Y · %H:%M UTC")
    table_rows: list[str] = []
    mobile_cards: list[str] = []

    for index, row in enumerate(rows):
        target_data = row["targets"]
        targets = target_levels(target_data)
        indicator = target_indicator(target_data)
        has_target = bool(target_data)
        signal_text, signal_tone, signal_state = primary_signal(row)
        attrs = row_attributes(row, signal_state, has_target, index)
        weekly_value = money(row.get("weekly_200"))
        if row.get("weekly_200") is None:
            weekly_value = '<span class="unavailable">Not available</span>'

        table_rows.append(f'''
          <tr class="watch-row" {attrs}>
            <td class="security"><strong>{escape(row['name'])}{indicator}</strong><div class="security-meta"><span class="ticker">{escape(row['symbol'])}</span>{community_liquidity(row)}</div></td>
            <td><span class="signal {signal_tone}"><span aria-hidden="true">●</span>{signal_text}</span></td>
            <td class="num">{price_display(row)}</td>
            <td class="num targets">{targets}</td>
            <td class="num">{money(row.get('all_time_high'))}{badge(row.get('ath_distance'))}</td>
            <td class="num">{money(row.get('daily_200'))}{badge(row.get('daily_distance'))}</td>
            <td class="num">{weekly_value}{badge(row.get('weekly_distance')) if row.get('weekly_200') is not None else ''}</td>
          </tr>''')

        mobile_cards.append(f'''
          <article class="watch-card watch-row" {attrs}>
            <div class="watch-card-top">
              <div><h2>{escape(row['name'])}{indicator}</h2><div class="security-meta"><span class="ticker">{escape(row['symbol'])}</span>{community_liquidity(row)}</div></div>
              <div class="close"><strong>{price_display(row)}</strong></div>
            </div>
            <div class="card-signal"><span class="signal {signal_tone}"><span aria-hidden="true">●</span>{signal_text}</span></div>
            <div class="metric-grid">
              {metric('All-time high', money(row.get('all_time_high')), row.get('ath_distance'))}
              {metric('200-day SMA', money(row.get('daily_200')), row.get('daily_distance'))}
              {metric('200-week SMA', weekly_value, row.get('weekly_distance'))}
              <div class="metric target-metric"><span class="metric-label">Tracked target</span><strong class="target-value">{targets}</strong></div>
            </div>
          </article>''')

    near_count = summary["daily_near"] + summary["weekly_near"]
    near_target_count = sum(has_near_target(row.get("targets", [])) for row in rows)
    near_key_count = sum(has_near_key_level(row) for row in rows)
    html = f'''<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0f172a"><meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"><meta name="apple-mobile-web-app-title" content="NGX Watcher"><title>NGX Watcher — {escape(as_of)} close</title>
<link rel="manifest" href="./manifest.webmanifest"><link rel="apple-touch-icon" href="./apple-touch-icon.png"><link rel="icon" href="./icon-192.png" type="image/png">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<script defer src="/_vercel/insights/script.js"></script>
<style>
:root {{ --canvas:#eef2f6; --paper:#fff; --surface:#f7f9fb; --surface-raised:#fff; --line:#dfe6ed; --line-strong:#ccd7e1; --ink:#10253e; --muted:#65758a; --faint:#8796a8; --accent:#008f6b; --accent-dark:#00694f; --accent-soft:#e9f7f1; --amber:#9a6700; --amber-soft:#fff5df; --green:#087a59; --green-soft:#eaf7f1; --red:#b4233d; --red-soft:#fff0f2; }}
* {{ box-sizing:border-box }} html {{ background:var(--canvas) }} body {{ max-width:100%; min-height:100vh; margin:0; overflow-x:hidden; background:radial-gradient(900px 480px at 8% -8%,#d9eee8 0%,transparent 68%),var(--canvas); color:var(--ink); font-family:"Manrope",ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; font-size:15px; line-height:1.48; font-variant-numeric:tabular-nums }} button,input,select {{ font:inherit }} .sr-only {{ position:absolute; width:1px; height:1px; padding:0; margin:-1px; overflow:hidden; clip:rect(0,0,0,0); white-space:nowrap; border:0 }} .page {{ width:min(1520px,calc(100% - 40px)); margin:28px auto 48px; padding:clamp(24px,3vw,42px); background:var(--paper); border:1px solid rgba(203,215,225,.65); box-shadow:0 20px 54px rgba(21,45,72,.10) }}
.header {{ margin-bottom:26px; padding-bottom:27px; border-bottom:1px solid var(--line) }} .eyebrow {{ margin:0 0 10px; color:var(--accent); font-size:.72rem; font-weight:800; letter-spacing:.13em; text-transform:uppercase }} h1 {{ max-width:850px; margin:0; color:#071d34; font-size:clamp(2.2rem,5.1vw,4.55rem); font-weight:800; letter-spacing:-.065em; line-height:.93 }} .header-meta {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:17px; color:var(--muted); font-size:.78rem; font-weight:600 }} .header-meta span {{ padding:7px 10px; border:1px solid var(--line); border-radius:999px; background:var(--surface) }}
.signal-overview {{ display:grid; grid-template-columns:minmax(205px,.9fr) minmax(330px,1.65fr) repeat(3,minmax(120px,.52fr)); gap:10px; margin-bottom:12px }} .overview-primary,.overview-stat,.market-pulse {{ min-height:116px; border:1px solid var(--line); border-radius:10px; background:var(--paper); padding:18px }} .overview-primary {{ border-left:5px solid var(--accent); background:linear-gradient(120deg,var(--accent-soft),#f9fcfb 72%) }} .overview-label,.overview-stat span,.pulse-heading span {{ display:block; color:var(--muted); font-size:.67rem; font-weight:800; letter-spacing:.075em; text-transform:uppercase }} .overview-primary strong {{ display:block; margin:8px 0 4px; color:var(--accent-dark); font-size:1.72rem; letter-spacing:-.05em }} .overview-primary p,.overview-stat small {{ margin:0; color:var(--muted); font-size:.79rem }} .overview-stat strong {{ display:block; margin:12px 0 2px; font-size:1.5rem; letter-spacing:-.045em }} .market-pulse {{ position:relative; overflow:hidden; background:linear-gradient(125deg,#f1faf6 0%,#fff 68%); border-color:#cce5da }} .market-pulse::after {{ position:absolute; inset:auto -12px -42px auto; width:155px; height:155px; border:22px solid rgba(0,143,107,.07); border-radius:50%; content:"" }} .pulse-heading {{ display:flex; align-items:center; justify-content:space-between; gap:12px }} .pulse-heading small {{ color:#678078; font-size:.64rem; font-weight:800; white-space:nowrap }} .pulse-main {{ position:relative; z-index:1; display:flex; align-items:flex-end; justify-content:space-between; gap:12px; margin-top:8px }} .pulse-main strong {{ display:block; color:#073125; font-size:1.85rem; letter-spacing:-.055em; line-height:1 }} .pulse-change {{ align-self:flex-start; margin-top:2px; font-size:.77rem; font-weight:800; text-align:right; white-space:nowrap }} .pulse-change small {{ display:block; margin-top:2px; color:var(--muted); font-size:.66rem; font-weight:700; text-transform:uppercase }} .up {{ color:var(--green) }} .down {{ color:var(--red) }} .flat {{ color:var(--muted) }} .pulse-metrics {{ position:relative; z-index:1; display:flex; gap:22px; margin-top:15px }} .pulse-metrics span {{ display:grid; gap:2px }} .pulse-metrics b {{ font-size:.78rem; font-weight:800 }} .pulse-metrics small {{ color:var(--muted); font-size:.66rem; font-weight:700 }} .unavailable-pulse {{ background:#f8fafb; border-color:var(--line) }} .unavailable-pulse strong {{ display:block; margin-top:8px; font-size:1.85rem }} .unavailable-pulse p {{ margin:4px 0 0; color:var(--muted); font-size:.75rem }} .insight {{ margin:0 0 24px; padding:13px 15px; border-left:3px solid #87cbb6; color:var(--muted); background:#f8fbfa; font-size:.83rem }} .insight strong {{ color:var(--ink); font-weight:800 }}
.toolbar {{ display:flex; align-items:center; gap:9px; margin-bottom:12px; padding:9px; border:1px solid var(--line); border-radius:10px; background:var(--surface) }} @media(min-width:761px) {{ .toolbar {{ position:sticky; top:12px; z-index:6; box-shadow:0 10px 24px rgba(13,39,61,.10) }} }} .search {{ position:relative; flex:1; min-width:180px }} .search svg {{ position:absolute; top:50%; left:13px; width:17px; height:17px; color:var(--faint); transform:translateY(-50%) }} input,select {{ width:100%; min-height:42px; border:1px solid var(--line-strong); border-radius:7px; outline:0; background:var(--surface-raised); color:var(--ink) }} input {{ padding:0 13px 0 38px }} select {{ width:auto; min-width:148px; padding:0 44px 0 12px; appearance:none; -webkit-appearance:none; background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='8' viewBox='0 0 14 8' fill='none'%3E%3Cpath d='m1 1 6 6 6-6' stroke='%23008f6b' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E"); background-repeat:no-repeat; background-position:right 18px center; background-size:14px 8px }} input::placeholder {{ color:#98a4b1 }} input:focus,select:focus,.filter-choice:focus-visible {{ border-color:var(--accent); box-shadow:0 0 0 3px rgba(0,143,107,.12) }} .quick-filters {{ display:flex; align-items:center; gap:6px; flex-wrap:wrap }} .filter-choice {{ display:inline-flex; align-items:center; gap:6px; min-height:36px; padding:0 10px; border:1px solid #cad7df; border-radius:8px; background:#fff; color:#52657a; cursor:pointer; font-size:.72rem; font-weight:800; white-space:nowrap }} .filter-choice:hover:not(.is-active) {{ border-color:#b7c5d0; color:#40566b; background:#f8fafb }} .filter-choice.is-active {{ border-color:var(--accent); background:var(--accent-soft); color:var(--accent-dark) }} .filter-choice strong {{ color:var(--accent); font-size:.68rem }}
.table-shell {{ overflow-x:auto; overflow-y:hidden; border:1px solid var(--line); border-radius:10px; background:var(--paper) }} table {{ width:100%; min-width:1080px; border-collapse:collapse; table-layout:fixed }} thead {{ position:sticky; top:0; z-index:2 }} th {{ padding:12px 10px; border-bottom:1px solid var(--line-strong); background:#f5f8fa; color:var(--muted); font-size:.64rem; font-weight:800; letter-spacing:.07em; text-align:left; text-transform:uppercase }} th.num {{ text-align:right }} td {{ padding:14px 10px; border-bottom:1px solid var(--line); vertical-align:middle }} .price-display {{ display:inline-flex; align-items:center; gap:5px; color:#0b2139; font-size:1.08rem; font-weight:800; letter-spacing:-.032em; line-height:1.18 }} td.num .price-display {{ justify-content:flex-end }} .price-trend {{ display:inline-block; font-size:.62em; font-weight:800; line-height:1 }} .price-trend.up {{ color:var(--green) }} .price-trend.down {{ color:var(--red) }} .price-trend.flat {{ color:var(--muted); background:#eef2f5 }} tbody tr {{ transition:background .15s ease }} tbody tr:hover {{ background:#f4faf7 }} tbody tr:last-child td {{ border-bottom:0 }} td:nth-child(4) {{ background:#f7f9fb }} th:nth-child(4) {{ background:#eef2f5 }} tbody tr:hover td:nth-child(4) {{ background:#f1f5f7 }} .security strong {{ display:block; color:#0b2139; font-size:1.08rem; font-weight:800; letter-spacing:-.032em; line-height:1.18 }} .security-meta {{ display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin-top:4px }} .security-meta .ticker {{ display:inline; margin:0; color:var(--accent); font-size:.69rem; font-weight:800; letter-spacing:.065em }} .num {{ text-align:right }} .targets {{ color:#34465a; font-size:.78rem; font-weight:600; line-height:1.65 }}
.badge,.signal {{ display:inline-flex; align-items:center; gap:5px; width:max-content; border-radius:999px; font-size:.68rem; font-weight:800; white-space:nowrap }} .badge {{ margin-top:5px; padding:3px 7px; border:1px solid transparent }} td.num .badge {{ display:flex; margin-left:auto }} td.num .unavailable {{ display:block }} .signal {{ padding:5px 8px; border:1px solid transparent }} .liquidity {{ display:inline-block; margin:0; padding:2px 6px; border:1px solid transparent; border-radius:999px; font-size:.61rem; font-weight:800; letter-spacing:.02em; line-height:1.35; white-space:nowrap }} .liquidity-high {{ color:#086c4e; border-color:#9ed8c1; background:#dff3ea }} .liquidity-medium {{ color:#8a5a00; border-color:#efd08b; background:#fff3d6 }} .liquidity-low {{ color:#a12b42; border-color:#edb5c1; background:#ffeaee }} .liquidity-neutral {{ color:#667789; border-color:#d9e0e6; background:#f4f6f8 }} .near {{ color:var(--amber); border-color:#efd798; background:var(--amber-soft) }} .positive-1,.positive-2,.positive-3,.positive-4 {{ color:var(--green); border-color:#bde3d4; background:var(--green-soft) }} .positive-3,.positive-4 {{ background:#dff2ea }} .negative-1,.negative-2,.negative-3,.negative-4 {{ color:var(--red); border-color:#f0bec7; background:var(--red-soft) }} .negative-3,.negative-4 {{ background:#ffe5e9 }} .muted {{ color:var(--muted); border-color:var(--line); background:#f4f6f8 }} .unavailable {{ color:var(--faint); font-size:.76rem; font-style:italic }}
.security strong,.watch-card h2 {{ display:flex; align-items:center; gap:6px }} .target-indicator {{ display:inline-flex; align-items:center; justify-content:center; width:13px; height:13px; border-radius:50%; font-size:.61rem; font-weight:800; line-height:1; transform:translateY(-1px) }} .target-indicator-mark {{ display:block }} .target-indicator.target-ready {{ color:var(--green); background:var(--green-soft) }} .target-indicator.target-near {{ color:#778596; background:#edf1f4 }} .target-level {{ display:flex; align-items:center; gap:5px; min-width:0; padding:2px 0; white-space:nowrap }} .target-dot {{ font-size:.48rem; line-height:1 }} .target-level.target-ready .target-dot {{ color:var(--green) }} .target-level.target-near .target-dot {{ color:#8a97a4 }} .target-level.target-watch .target-dot {{ color:#b0bac4 }} .targets .target-level + .target-level {{ margin-top:3px; border-top:1px solid #dce4ea }} .mobile-list {{ display:none }} .watch-card {{ position:relative; overflow:hidden; border:1px solid #dbe4ec; border-radius:14px; background:linear-gradient(145deg,#fff 0%,#fbfcfd 100%); padding:18px; margin-bottom:13px; box-shadow:0 10px 24px rgba(21,45,72,.055),0 1px 2px rgba(21,45,72,.045) }} .watch-card::before {{ position:absolute; inset:0 auto 0 0; width:3px; background:linear-gradient(#b9ded1,#edf7f3 58%,transparent); content:"" }} .watch-card-top {{ display:flex; justify-content:space-between; gap:14px; align-items:flex-start }} .watch-card h2 {{ margin:0; color:#0b2139; font-size:1.08rem; font-weight:800; letter-spacing:-.032em; line-height:1.18 }} .close {{ min-width:80px; padding-left:12px; border-left:1px solid var(--line); text-align:right; white-space:nowrap }} .close strong {{ display:block; color:#0b2139; font-size:1.08rem; font-weight:800; letter-spacing:-.032em; line-height:1.18 }} .close .price-display {{ gap:6px }} .close .price-trend {{ display:inline-flex; align-items:center; border-radius:999px; font-size:.48rem; line-height:1; vertical-align:1px; white-space:nowrap }} .close .price-trend.up {{ background:var(--green-soft) }} .close .price-trend.down {{ background:var(--red-soft) }} .close .price-trend.flat {{ background:#eef2f5 }} .card-signal {{ margin:16px 0 16px }} .card-signal .signal {{ padding:6px 10px; box-shadow:inset 0 0 0 1px rgba(255,255,255,.42) }} .metric-grid {{ display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); overflow:hidden; border:1px solid #dce5ec; border-radius:10px; background:var(--line) }} .metric {{ min-height:98px; padding:13px 12px 11px; border-right:1px solid var(--line); border-bottom:1px solid var(--line); background:rgba(255,255,255,.94) }} .metric.target-metric {{ position:relative; background:linear-gradient(135deg,#f3f6f8,#fafcfd) }} .metric.target-metric::after {{ position:absolute; top:13px; bottom:13px; left:0; width:2px; background:#cbd5dd; content:"" }} .metric:nth-child(2n) {{ border-right:0 }} .metric:nth-last-child(-n+2) {{ border-bottom:0 }} .metric-label {{ display:block; color:#718096; font-size:.61rem; font-weight:800; letter-spacing:.08em; text-transform:uppercase }} .metric strong {{ display:block; margin-top:6px; color:#132b46; font-size:.94rem; letter-spacing:-.02em; line-height:1.28 }} .metric .badge {{ margin-top:7px; font-size:.62rem }} .target-value {{ margin-top:7px !important; color:#506073 !important; font-size:.74rem !important; font-weight:700 !important; letter-spacing:0 !important; line-height:1.55 !important }} .target-value .target-level {{ padding:2px 0 }} .target-value .target-level + .target-level {{ margin-top:3px; border-top:1px solid #dce4ea }}
.empty {{ padding:32px 16px; color:var(--muted); text-align:center }} .is-hidden {{ display:none !important }} footer {{ display:grid; gap:4px; margin:28px 0 0; padding-top:18px; border-top:1px solid var(--line); color:#98a4b1; font-size:.74rem; font-weight:600; line-height:1.5 }} .footer-row {{ display:grid; grid-template-columns:minmax(0,1fr) auto; gap:14px }} .footer-row span:last-child {{ text-align:right }} .footer-labels {{ color:#708197; font-size:.64rem; font-weight:800; letter-spacing:.075em; text-transform:uppercase }} .footer-values {{ color:#98a4b1 }}
@media(max-width:1180px) {{ .signal-overview {{ grid-template-columns:minmax(220px,1fr) minmax(290px,1.45fr) repeat(2,minmax(120px,.55fr)) }} .overview-stat:last-child {{ display:none }} .overview-primary,.overview-stat,.market-pulse {{ padding:14px }} th,td {{ padding-left:12px; padding-right:12px }} }}
@media(max-width:760px) {{ body {{ background:linear-gradient(180deg,#f4f8f8 0,#fff 25rem) }} .page {{ width:100%; min-height:100vh; margin:0; padding:calc(20px + env(safe-area-inset-top)) 14px 38px; border:0; background:transparent; box-shadow:none }} .header {{ margin-bottom:20px; padding-bottom:22px }} h1 {{ font-size:clamp(2.3rem,11vw,3.3rem); line-height:.95 }} .header-meta {{ display:block; margin-top:15px; font-size:.75rem }} .header-meta span {{ display:table; margin-top:5px }} .signal-overview {{ grid-template-columns:1fr 1fr; gap:8px }} .market-pulse,.overview-primary {{ grid-column:1 / -1; min-height:106px }} .market-pulse {{ order:-1 }} .overview-stat {{ min-height:90px; padding:13px }} .overview-stat:last-child {{ display:none }} .overview-stat strong {{ margin-top:8px; font-size:1.23rem }} .pulse-main strong {{ font-size:1.65rem }} .pulse-metrics {{ margin-top:13px; gap:18px }} .insight {{ margin-bottom:17px; font-size:.79rem }} .toolbar {{ position:sticky; top:calc(env(safe-area-inset-top) + 8px); z-index:5; flex-wrap:wrap; gap:8px; padding:9px; margin:0 -1px 13px; border-color:#d7e2e8; border-radius:12px; background:rgba(247,250,251,.94); box-shadow:0 12px 24px rgba(30,57,77,.09); backdrop-filter:blur(12px) }} .search {{ flex-basis:100% }} .search input {{ min-height:46px; border-radius:9px; background:#fff; font-weight:600 }} .quick-filters {{ width:100%; flex-wrap:nowrap }} .filter-choice {{ flex:1; min-width:0; justify-content:center; min-height:40px; padding:0 7px; font-size:.67rem }} select {{ flex:1; min-width:0; min-height:40px; border-radius:8px; font-size:.78rem; font-weight:700 }} .table-shell {{ display:none }} .mobile-list {{ display:block }} footer {{ font-size:.7rem }} }}
@media(max-width:340px) {{ .overview-primary strong {{ font-size:1.45rem }} .overview-stat span,.metric-label {{ font-size:.59rem }} .metric {{ padding:9px }} }}
</style></head><body><main class="page">
<header class="header"><p class="eyebrow">NGX Research</p><h1>NGX Watcher</h1><div class="header-meta"><span>Updated {escape(generated)}</span><span>Version {APP_VERSION}</span></div></header>
<section class="signal-overview" aria-label="Watchlist summary">
  <div class="overview-primary"><span class="overview-label">Today’s setup</span><strong>{near_count} near key level{'' if near_count == 1 else 's'}</strong><p>{summary['daily_near']} near 200D · {summary['weekly_near']} near 200W</p></div>
  {market_pulse_card(market_pulse)}
  <div class="overview-stat"><span>Tracked target zone</span><strong>{summary['pt_count']}</strong><small>at or near a configured level</small></div>
  <div class="overview-stat"><span>Weekly trend coverage</span><strong>{len(rows) - summary['weekly_unavailable']}/{len(rows)}</strong><small>with a completed 200W SMA</small></div>
  <div class="overview-stat"><span>Watchlist</span><strong>{len(rows)}</strong><small>securities monitored</small></div>
</section>
<section class="toolbar" aria-label="Watchlist controls">
  <label class="search"><span class="sr-only">Search securities</span><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="6"></circle><path d="m20 20-4.35-4.35"></path></svg><input id="search" type="search" placeholder="Search company or ticker" autocomplete="off"></label>
  <select id="filter" aria-label="Filter watchlist"><option value="all">All signals</option><option value="near-key">Near key levels</option><option value="near-target">Near targets</option><option value="below">Below 200D</option><option value="above">Above 200D</option><option value="target">Has tracked target</option></select>
  <select id="sort" aria-label="Sort watchlist"><option value="daily">200D rank</option><option value="ath">ATH drop</option><option value="name">Name</option><option value="order">Watchlist order</option></select>
  <div class="quick-filters" aria-label="Priority filters"><button class="filter-choice" type="button" data-filter-choice="near-target" aria-pressed="false">Near target <strong>{near_target_count}</strong></button><button class="filter-choice" type="button" data-filter-choice="near-key" aria-pressed="false">Near key levels <strong>{near_key_count}</strong></button></div>
</section>
<div class="table-shell"><table><colgroup><col style="width:12%"><col style="width:13%"><col style="width:12%"><col style="width:15%"><col style="width:16%"><col style="width:16%"><col style="width:17%"></colgroup><thead><tr><th>Security</th><th>Primary signal</th><th class="num">Close</th><th class="num">Price target(s)</th><th class="num">All-time high</th><th class="num">200-day SMA</th><th class="num">200-week SMA</th></tr></thead><tbody id="table-body">{''.join(table_rows)}</tbody></table></div>
<div id="mobile-list" class="mobile-list">{''.join(mobile_cards)}<p id="empty" class="empty is-hidden">No securities match this view.</p></div>
<footer><div class="footer-row footer-labels"><span>Sources</span><span>Last updated</span></div><div class="footer-row footer-values"><span>{escape(source_label)}</span><span>{escape(generated)}</span></div></footer>
</main><script>
if ('serviceWorker' in navigator) {{
  window.addEventListener('load', () => navigator.serviceWorker.register('./service-worker.js', {{ scope: './', updateViaCache: 'none' }}).then(reg => reg.update()).catch(() => {{}}));
}}
(() => {{
  let wasHidden = false;
  document.addEventListener('visibilitychange', () => {{
    if (document.hidden) {{ wasHidden = true; return; }}
    if (wasHidden) location.reload();
  }});
  window.addEventListener('pageshow', event => {{ if (event.persisted) location.reload(); }});
}})();
(() => {{
  const search = document.getElementById('search');
  const filter = document.getElementById('filter');
  const sort = document.getElementById('sort');
  const filterChoices = [...document.querySelectorAll('[data-filter-choice]')];
  const empty = document.getElementById('empty');
  const groups = [document.getElementById('table-body'), document.getElementById('mobile-list')];
  const value = (row, key) => Number(row.dataset[key]);
  const sortRows = (container, mode) => {{
    const rows = [...container.querySelectorAll('.watch-row')];
    rows.sort((a, b) => {{
      if (mode === 'name') return a.dataset.search.localeCompare(b.dataset.search);
      if (mode === 'order') return value(a, 'order') - value(b, 'order');
      if (mode === 'ath') return value(a, 'ath') - value(b, 'ath');
      return value(a, 'daily') - value(b, 'daily');
    }}).forEach(row => container.appendChild(row));
  }};
  const apply = () => {{
    const term = search.value.trim().toLowerCase();
    const mode = filter.value;
    const tableRows = [...document.querySelectorAll('#table-body .watch-row')];
    tableRows.forEach(row => {{
      const matchesSearch = !term || row.dataset.search.includes(term);
      const matchesFilter = mode === 'all' || row.dataset.state === mode ||
        (mode === 'target' && row.dataset.target === 'true') ||
        (mode === 'near-target' && row.dataset.nearTarget === 'true') ||
        (mode === 'near-key' && row.dataset.nearKey === 'true');
      document.querySelectorAll(`.watch-row[data-key="${{row.dataset.key}}"]`).forEach(match => match.classList.toggle('is-hidden', !(matchesSearch && matchesFilter)));
    }});
    groups.forEach(group => sortRows(group, sort.value));
    const visible = tableRows.filter(row => !row.classList.contains('is-hidden')).length;
    empty.classList.toggle('is-hidden', visible !== 0);
    filterChoices.forEach(choice => {{
      const active = choice.dataset.filterChoice === mode;
      choice.classList.toggle('is-active', active);
      choice.setAttribute('aria-pressed', String(active));
    }});
  }};
  [search, filter, sort].forEach(control => control.addEventListener(control === search ? 'input' : 'change', apply));
  filterChoices.forEach(choice => choice.addEventListener('click', () => {{
    const choiceMode = choice.dataset.filterChoice;
    filter.value = filter.value === choiceMode ? 'all' : choiceMode;
    apply();
  }}));
  apply();
}})();
</script></body></html>'''
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(html, encoding="utf-8")
    temporary.replace(path)
