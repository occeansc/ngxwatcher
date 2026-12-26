#!/usr/bin/env python3
"""Static, responsive dashboard renderer for NGX Watcher."""
from __future__ import annotations

from datetime import date, datetime, timezone
from html import escape
from pathlib import Path

APP_VERSION = "1.1.2"
UNKNOWN = 999999.0
MINUS = "\u2212"

FILTERS = (
    ("all", "All securities"),
    ("near-target", "Near target"),
    ("near-key", "Near 200D or 200W"),
    ("below", "Below 200D"),
    ("above", "Above 200D"),
    ("target", "Has price target"),
    ("starred", "Starred"),
)
SORTS = (
    ("daily", "200D position"),
    ("target", "Nearest target"),
    ("change", "Session change"),
    ("ath", "All-time high gap"),
    ("name", "Name"),
    ("order", "Default order"),
)
ICONS = {
    "all": '<path d="M4 7h16M4 12h16M4 17h16"/>',
    "near-target": '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/>',
    "near-key": '<path d="M3 12h18"/><path d="m4 17 5-7 4 4 7-9"/>',
    "starred": '<path d="m12 3.5 2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/>',
}


def money(value: float | None) -> str:
    """Whole naira without decimals, otherwise always two."""
    if value is None:
        return "Not available"
    text = f"₦{value:,.2f}"
    return text[:-3] if text.endswith(".00") else text


def signed_percent(value: float | None) -> str:
    if value is None:
        return "Not available"
    return f"{value:+.1f}%".replace("-", MINUS)


def direction_of(value: float | None) -> str:
    if value is None or abs(value) < 0.05:
        return "flat"
    return "up" if value > 0 else "down"


def price_trend(change_pct: float | None) -> str:
    """Prior-close movement with its one-decimal change."""
    if change_pct is None:
        return ""
    tone = direction_of(change_pct)
    if tone == "flat":
        return '<span class="chg flat" title="Unchanged versus prior close">0.0%</span>'
    symbol = "▲" if tone == "up" else "▼"
    label = f"{tone.title()} {abs(change_pct):.1f}% versus prior close"
    return (
        f'<span class="chg {tone}" title="{label}"><span aria-hidden="true">{symbol}</span>'
        f'<span class="sr-only">{tone.title()}</span> {abs(change_pct):.1f}%</span>'
    )


def distance(value: float | None) -> tuple[str, str]:
    """Return display text and a restrained graduated semantic colour tier."""
    if value is None:
        return "Not available", "muted"
    side = "above" if value >= 0 else "below"
    magnitude = abs(value)
    if magnitude <= 5:
        tone = "near"
    elif value > 0:
        tone = "positive-1" if magnitude <= 75 else "positive-2"
    else:
        tone = "negative-1" if magnitude <= 20 else "negative-2"
    return f"{magnitude:.1f}% {side}", tone


def primary_signal(row: dict) -> tuple[str, str, str]:
    """Return the one compact signal that leads each row."""
    daily = row.get("daily_distance")
    weekly = row.get("weekly_distance")
    if daily is not None and abs(daily) <= 5:
        return "Near 200D", "near", "near"
    if weekly is not None and abs(weekly) <= 5:
        return "Near 200W", "near", "near"
    if daily is not None and daily < 0:
        return "Below 200D", "negative-1", "below"
    if daily is not None and daily > 0:
        return "Above 200D", "positive-1", "above"
    return "Trend not available", "muted", "unknown"


def target_state(target: dict) -> str:
    """Classify a target visually without changing its symmetric alert semantics."""
    gap = target.get("distance")
    if gap is None:
        return "watch"
    if abs(gap) <= target.get("near_pct", 5.0):
        return "near"
    role = target.get("role", "entry")
    reached = (role == "entry" and gap <= 0) or (role == "exit" and gap >= 0)
    return "ready" if reached else "watch"


def target_list(targets: list[dict]) -> str:
    """Each monitored level with the price position relative to it."""
    if not targets:
        return '<p class="no-target">Monitoring only</p>'
    items = []
    for target in targets:
        gap = target.get("distance")
        position = distance(gap)[0] if gap is not None else "Not available"
        items.append(
            f'<li class="{target_state(target)}"><span>{money(target["value"])}</span>'
            f"<b>{position}</b></li>"
        )
    return f'<ul class="targets">{"".join(items)}</ul>'


def target_tag(targets: list[dict]) -> str:
    """One plain-language tag for an actionable or nearby target."""
    states = {target_state(target): target for target in reversed(targets)}
    if "near" in states:
        return '<span class="tag near">Near target</span>'
    if "ready" in states:
        side = "Above" if states["ready"].get("role") == "exit" else "Below"
        return f'<span class="tag ready">{side} target</span>'
    return ""


def has_near_target(targets: list[dict]) -> bool:
    """True only for a target inside its configured symmetric proximity band."""
    return any(
        target.get("distance") is not None
        and abs(target["distance"]) <= target.get("near_pct", 5.0)
        for target in targets
    )


def has_near_key_level(row: dict) -> bool:
    """A key level is the 200D or completed 200W proximity condition."""
    return any(
        value is not None and abs(value) <= 5
        for value in (row.get("daily_distance"), row.get("weekly_distance"))
    )


def community_liquidity(row: dict) -> str:
    """Supplied qualitative liquidity score, using a range's lower bound."""
    score = row.get("community_liquidity")
    if not score:
        return ""
    lower = str(score).strip().replace("–", "-").split("-", 1)[0].strip()
    if not lower:
        return ""
    return (
        f'<span class="liquidity" title="Qualitative community assessment">'
        f"Liquidity {escape(lower)}/5</span>"
    )


def star_button(row: dict) -> str:
    return (
        f'<button class="star" type="button" data-star="{escape(row["symbol"])}" aria-pressed="false" '
        f'aria-label="Star {escape(row["name"])}"><svg aria-hidden="true" viewBox="0 0 24 24">'
        f'{ICONS["starred"]}</svg></button>'
    )


def row_attributes(row: dict, signal_state: str, index: int) -> str:
    targets = row.get("targets", [])
    gaps = [abs(t["distance"]) for t in targets if t.get("distance") is not None]

    def number(value: float | None) -> str:
        return str(value if value is not None else UNKNOWN)

    close = row.get("close")
    return (
        f'data-key="{escape(row["symbol"])}-{index}" data-symbol="{escape(row["symbol"])}" '
        f'data-close="{"" if close is None else close}" '
        f'data-search="{escape((row["name"] + " " + row["symbol"]).lower())}" '
        f'data-state="{signal_state}" data-target="{str(bool(targets)).lower()}" '
        f'data-near-target="{str(has_near_target(targets)).lower()}" '
        f'data-near-key="{str(has_near_key_level(row)).lower()}" '
        f'data-order="{row.get("watchlist_order", index)}" '
        f'data-daily="{number(row.get("daily_distance"))}" '
        f'data-ath="{number(row.get("ath_distance"))}" '
        f'data-gap="{number(min(gaps) if gaps else None)}" '
        f'data-change="{number(row.get("price_change"))}"'
    )


def level(value: float | None, gap: float | None, neutral: bool = False) -> str:
    if value is None:
        return '<span class="na">Not available</span>'
    text, tone = distance(gap)
    if neutral:
        tone = "muted"
    return f'<span class="level">{money(value)}</span><span class="gap {tone}">{text}</span>'


def table_row(row: dict, index: int) -> str:
    signal_text, signal_tone, signal_state = primary_signal(row)
    return f'''<tr class="watch-row" {row_attributes(row, signal_state, index)}>
<th scope="row"><div class="security">{star_button(row)}<div><strong>{escape(row["name"])}</strong><div class="sub"><span class="ticker">{escape(row["symbol"])}</span>{community_liquidity(row)}</div></div></div></th>
<td><span class="tag {signal_tone}">{signal_text}</span>{target_tag(row["targets"])}</td>
<td class="num"><span class="price">{money(row.get("close"))}</span>{price_trend(row.get("price_change"))}</td>
<td>{target_list(row["targets"])}</td>
<td class="num">{level(row.get("daily_200"), row.get("daily_distance"))}</td>
<td class="num">{level(row.get("weekly_200"), row.get("weekly_distance"))}</td>
<td class="num">{level(row.get("all_time_high"), row.get("ath_distance"), True)}</td>
</tr>'''


def card(row: dict, index: int) -> str:
    signal_text, signal_tone, signal_state = primary_signal(row)
    return f'''<article class="watch-card watch-row" {row_attributes(row, signal_state, index)}>
<div class="card-head">{star_button(row)}<div class="identity"><h2>{escape(row["name"])}</h2><div class="sub"><span class="ticker">{escape(row["symbol"])}</span>{community_liquidity(row)}</div></div>
<div class="quote"><span class="price">{money(row.get("close"))}</span>{price_trend(row.get("price_change"))}</div></div>
<div class="tags"><span class="tag {signal_tone}">{signal_text}</span>{target_tag(row["targets"])}</div>
<div class="block"><span class="label">Price target</span>{target_list(row["targets"])}</div>
<dl class="levels"><div><dt>200-day SMA</dt><dd>{level(row.get("daily_200"), row.get("daily_distance"))}</dd></div>
<div><dt>200-week SMA</dt><dd>{level(row.get("weekly_200"), row.get("weekly_distance"))}</dd></div>
<div><dt>All-time high</dt><dd>{level(row.get("all_time_high"), row.get("ath_distance"), True)}</dd></div></dl>
</article>'''


def market_pulse_panel(pulse: dict | None) -> str:
    """Source-backed NGX 30 snapshot."""
    if not pulse or pulse.get("close") is None:
        return (
            '<section class="pulse" aria-label="NGX 30"><div class="pulse-head"><span class="label">NGX 30</span></div>'
            '<p class="pulse-missing">Index data not available</p></section>'
        )
    change = pulse.get("change_pct")
    gap = pulse.get("daily_distance")
    month = pulse.get("month_change_pct")
    return f'''<section class="pulse" aria-label="NGX 30">
<div class="pulse-head"><span class="label">NGX 30</span><strong>{pulse["close"]:,.2f}</strong><span class="move {direction_of(change)}">{signed_percent(change)}</span></div>
<dl><div><dt>Versus 200D</dt><dd class="{direction_of(gap)}">{signed_percent(gap)}</dd></div><div><dt>1 month</dt><dd class="{direction_of(month)}">{signed_percent(month)}</dd></div></dl>
</section>'''


def breadth_panel(rows: list[dict]) -> str:
    gaps = [row["daily_distance"] for row in rows if row.get("daily_distance") is not None]
    if not gaps:
        return ""
    below = sum(gap < 0 for gap in gaps)
    above = len(gaps) - below
    return f'''<section class="breadth" aria-label="Watchlist against the 200-day average">
<div class="breadth-labels"><span><b>{below}</b> below 200D</span><span><b>{above}</b> above 200D</span></div>
<div class="bar" aria-hidden="true"><i style="flex:{below}"></i><i style="flex:{above}"></i></div>
</section>'''


def nav_button(mode: str, label: str, count: int) -> str:
    return (
        f'<button type="button" data-view="{mode}" aria-pressed="false">'
        f'<svg aria-hidden="true" viewBox="0 0 24 24">{ICONS[mode]}</svg>'
        f'<span>{label} <b data-count="{mode}">{count}</b></span></button>'
    )


STYLE = """
@font-face{font-family:Inter;src:url(/fonts/inter.woff2) format("woff2");font-weight:100 900;font-display:optional}
@font-face{font-family:Inter;src:url(/fonts/inter-naira.woff2) format("woff2");font-weight:100 900;font-display:optional;unicode-range:U+20A6}
@font-face{font-family:"Source Serif";src:url(/fonts/source-serif.woff2) format("woff2");font-weight:200 900;font-display:optional}
:root{color-scheme:light dark;--navy:#0b1f33;--canvas:#f2f4f6;--paper:#fff;--line:#e2e7ec;--ink:#0f2236;--muted:#55677a;--accent:#00694f;--accent-soft:#e6f4ee;--green:#096b4f;--green-soft:#e7f5ee;--red:#a81f38;--red-soft:#fcedef;--amber:#7d5300;--amber-soft:#fdf1d8;--neutral-soft:#eef1f4}
@media(prefers-color-scheme:dark){:root{--canvas:#07121f;--paper:#0e1c2c;--line:#213347;--ink:#e8eef5;--muted:#9db0c3;--accent:#57d0a9;--accent-soft:#12332e;--green:#62d3a8;--green-soft:#11322b;--red:#ff8fa0;--red-soft:#37202b;--amber:#f0c36a;--amber-soft:#352c17;--neutral-soft:#17283a}}
*{box-sizing:border-box}
html{background:var(--canvas);-webkit-text-size-adjust:100%}
body{margin:0;background:var(--canvas);color:var(--ink);font:15px/1.45 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;font-variant-numeric:tabular-nums;padding-bottom:calc(58px + env(safe-area-inset-bottom))}
button,input,select{font:inherit;color:inherit}
h1,h2,p,dl,dd,ul{margin:0;padding:0}
ul{list-style:none}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.is-hidden{display:none!important}
.safe-top{position:fixed;inset:0 0 auto;height:env(safe-area-inset-top);background:var(--navy);z-index:20}
.masthead{background:var(--navy);color:#fff;padding:calc(env(safe-area-inset-top) + 18px) max(16px,env(safe-area-inset-right)) 18px max(16px,env(safe-area-inset-left))}
.wrap{max-width:1360px;margin:0 auto}
.title{display:flex;justify-content:space-between;align-items:flex-end;gap:12px}
.eyebrow{font-size:11px;font-weight:600;letter-spacing:.14em;text-transform:uppercase;color:#8fd8c0}
h1{font:600 30px/1.1 "Source Serif",Georgia,serif;letter-spacing:-.01em;margin-top:4px}
.session{text-align:right;font-size:12px;color:#a9bbce;white-space:nowrap}
.session b{display:block;color:#fff;font-size:14px;font-weight:600}
.pulse{margin-top:16px;padding-top:14px;border-top:1px solid #24405c}
.pulse .label{color:#a9bbce}
.pulse-head{display:flex;align-items:baseline;gap:10px}
.pulse-head strong{font:600 26px/1 "Source Serif",Georgia,serif}
.pulse .move{font-weight:600;font-size:14px}
.pulse dl{display:flex;gap:26px;margin-top:9px}
.pulse dl div{display:flex;gap:7px;font-size:13px}
.pulse dt{color:#a9bbce}
.pulse dd{font-weight:600}
.pulse .up{color:#6fdcb2}.pulse .down{color:#ff9aaa}
.pulse-missing{color:#a9bbce;margin-top:6px}
.breadth{margin-top:14px}
.breadth-labels{display:flex;justify-content:space-between;font-size:12px;color:#a9bbce}
.breadth-labels b{color:#fff}
.bar{display:flex;gap:2px;height:4px;margin-top:6px}
.bar i{border-radius:2px;background:#ff9aaa}.bar i+i{background:#6fdcb2}
.label{font-size:10.5px;font-weight:600;letter-spacing:.09em;text-transform:uppercase;color:var(--muted)}
main{padding:0 max(12px,env(safe-area-inset-right)) 0 max(12px,env(safe-area-inset-left))}
.notice{margin-top:12px;padding:10px 12px;border-radius:10px;background:var(--amber-soft);color:var(--amber);font-size:13px;font-weight:600}
.toolbar{display:contents}
.search{display:block;position:sticky;top:env(safe-area-inset-top);z-index:10;padding:10px 0 8px;background:var(--canvas)}
.selects{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}
.selects label{flex:1;min-width:150px}
input,select{width:100%;height:42px;border:1px solid var(--line);border-radius:10px;background:var(--paper);font-size:16px}
input{padding:0 12px;-webkit-appearance:none;appearance:none}
select{padding:0 30px 0 12px;font-size:16px;font-weight:500;-webkit-appearance:none;appearance:none;background-image:linear-gradient(45deg,transparent 50%,var(--muted) 50%),linear-gradient(135deg,var(--muted) 50%,transparent 50%);background-position:calc(100% - 17px) 18px,calc(100% - 12px) 18px;background-size:5px 5px;background-repeat:no-repeat}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.views{position:fixed;inset:auto 0 0;z-index:15;display:grid;grid-template-columns:repeat(4,1fr);background:var(--paper);border-top:1px solid var(--line);padding:0 env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left)}
.views button{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;height:56px;border:0;background:none;color:var(--muted);font-size:11px;font-weight:600;cursor:pointer}
.views svg,.star svg{width:21px;height:21px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.views button[aria-pressed=true]{color:var(--accent)}
.views b{font-weight:700}
.cards{display:grid;grid-template-columns:minmax(0,1fr);gap:10px}
.watch-card{background:var(--paper);border:1px solid var(--line);border-radius:14px;padding:14px}
.card-head{display:flex;align-items:flex-start;gap:8px}
.identity{flex:1;min-width:0}
h2,.security strong{font-size:16px;font-weight:650;letter-spacing:-.01em;line-height:1.3}
.sub{display:flex;flex-wrap:wrap;gap:2px 9px;margin-top:2px;font-size:12px;color:var(--muted)}
.ticker{font-weight:700;letter-spacing:.04em;color:var(--accent)}
.star{flex:none;width:32px;height:32px;margin:-5px 0 0 -7px;display:grid;place-items:center;border:0;background:none;color:var(--muted);cursor:pointer;padding:0}
.star svg{width:18px;height:18px}
.star[aria-pressed=true]{color:#b98200}.star[aria-pressed=true] svg{fill:currentColor}
.quote{text-align:right;white-space:nowrap}
.price{display:block;font-size:18px;font-weight:700;letter-spacing:-.02em}
.chg{display:block;font-size:12.5px;font-weight:600}
.up{color:var(--green)}.down{color:var(--red)}.flat{color:var(--muted)}
.tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}
.tag{display:inline-block;padding:2px 9px;border-radius:6px;font-size:12px;font-weight:600;white-space:nowrap}
.near{background:var(--amber-soft);color:var(--amber)}
.ready,.positive-1,.positive-2{background:var(--green-soft);color:var(--green)}
.negative-1,.negative-2{background:var(--red-soft);color:var(--red)}
.muted{background:var(--neutral-soft);color:var(--muted)}
.block{margin-top:12px;border-top:1px solid var(--line);padding-top:10px}
.targets li{display:flex;justify-content:space-between;gap:10px;padding:3px 0;font-size:14px}
.targets li span{font-weight:600}
.targets li b{font-weight:500;color:var(--muted);white-space:nowrap}
.targets li.ready{background:none}.targets li.ready b{color:var(--green);font-weight:700}
.targets li.near{background:none}.targets li.near b{color:var(--amber);font-weight:700}
.targets li.ready span,.targets li.near span{color:var(--ink)}
.no-target,.na{font-size:13px;color:var(--muted)}
.levels{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-top:10px;border-top:1px solid var(--line);padding-top:10px}
.levels dt{font-size:11px;color:var(--muted);font-weight:500;white-space:nowrap}
.level{display:block;margin-top:2px;font-size:13.5px;font-weight:600;white-space:nowrap}
.gap{display:inline-block;margin-top:3px;padding:1px 5px;border-radius:5px;font-size:11px;font-weight:600;white-space:nowrap}
.gap.muted{padding-left:0;background:none}
.table-wrap{display:none}
.empty{padding:40px 16px;text-align:center;color:var(--muted)}
footer{margin-top:22px;padding:16px 0 22px;border-top:1px solid var(--line);color:var(--muted);font-size:12px;display:grid;gap:4px}
@media(max-width:359px){.title{flex-direction:column;align-items:flex-start}.session{text-align:left}.levels{grid-template-columns:1fr 1fr}.views button{font-size:10px}h1{font-size:26px}}
@media(min-width:700px){
body{padding-bottom:0}
.masthead{padding-top:calc(env(safe-area-inset-top) + 28px);padding-bottom:24px}
main{padding:0 24px}
.masthead{padding-left:24px;padding-right:24px}
.cards{grid-template-columns:repeat(2,minmax(0,1fr))}
.toolbar{display:flex;gap:8px;position:sticky;top:env(safe-area-inset-top);z-index:10;padding:10px 0;background:var(--canvas)}
.search{flex:2;position:static;padding:0}
.selects{flex:2;flex-wrap:nowrap;margin:0}
.views{position:static;display:flex;gap:6px;margin-top:14px;background:none;border:0;padding:0}
.views button{flex-direction:row;gap:7px;height:38px;padding:0 14px;border:1px solid var(--line);border-radius:9px;background:var(--paper);font-size:13px}
.views svg{width:17px;height:17px}
.views button[aria-pressed=true]{border-color:var(--accent);background:var(--accent-soft)}
}
@media(min-width:1100px){
.masthead .wrap{display:grid;grid-template-columns:1fr auto auto;column-gap:56px;align-items:end}
.masthead .title{display:block}.session{text-align:left;margin-top:8px}.session b{display:inline;margin-right:8px}
.pulse{margin:0;padding:0;border:0}.breadth{margin:0;width:260px}
.cards{display:none}
.table-wrap{display:block;background:var(--paper);border:1px solid var(--line);border-radius:12px}
table{width:100%;border-collapse:separate;border-spacing:0}
thead th{position:sticky;top:62px;z-index:5;background:var(--paper);border-bottom:1px solid var(--line);padding:12px;text-align:left}
thead th:first-child{border-top-left-radius:12px}thead th:last-child{border-top-right-radius:12px}
tbody th,td{padding:13px 12px;border-bottom:1px solid var(--line);vertical-align:middle;text-align:left;font-weight:400}
tbody tr:last-child>*{border-bottom:0}
tbody tr:hover>*{background:var(--neutral-soft)}
th.num,td.num{text-align:right}
.security{display:flex;gap:6px;align-items:flex-start}
td .tag+.tag{margin-left:6px}
td .price{font-size:16px}
td .targets{min-width:170px;max-width:210px}td .targets li{padding:1px 0;font-size:13px}
td .gap{display:table;margin-left:auto;margin-right:0}
td .gap.muted{padding-right:0}
}
@media(prefers-reduced-motion:no-preference){.views button,.star{transition:color .15s}}
"""

SCRIPT = """
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/service-worker.js', { scope: '/', updateViaCache: 'none' }).then(reg => reg.update()).catch(() => {}));
}
(() => {
  let hiddenAt = 0;
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { hiddenAt = Date.now(); return; }
    if (hiddenAt && Date.now() - hiddenAt > 60000 && navigator.onLine) location.reload();
  });
  window.addEventListener('pageshow', event => { if (event.persisted && navigator.onLine) location.reload(); });
})();
(() => {
  const load = (store, key, fallback) => {
    try { return JSON.parse(window[store].getItem(key)) ?? fallback; } catch (error) { return fallback; }
  };
  const save = (store, key, data) => {
    try { window[store].setItem(key, JSON.stringify(data)); } catch (error) {}
  };
  const plain = text => text.normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase();
  const search = document.getElementById('search');
  const filter = document.getElementById('filter');
  const sort = document.getElementById('sort');
  const views = [...document.querySelectorAll('[data-view]')];
  const stars = new Set(load('localStorage', 'ngxw.stars', []));
  const groups = [document.getElementById('table-body'), document.getElementById('card-list')];
  const number = (row, key) => Number(row.dataset[key]);
  const compare = {
    name: (a, b) => a.dataset.search.localeCompare(b.dataset.search),
    order: (a, b) => number(a, 'order') - number(b, 'order'),
    ath: (a, b) => number(a, 'ath') - number(b, 'ath'),
    daily: (a, b) => number(a, 'daily') - number(b, 'daily'),
    target: (a, b) => number(a, 'gap') - number(b, 'gap'),
    change: (a, b) => {
      const value = row => number(row, 'change') === 999999 ? -999999 : number(row, 'change');
      return value(b) - value(a);
    }
  };
  const matches = (row, mode) => {
    const daily = number(row, 'daily');
    if (mode === 'below') return daily < 0;
    if (mode === 'above') return daily >= 0 && daily !== 999999;
    if (mode === 'target') return row.dataset.target === 'true';
    if (mode === 'near-target') return row.dataset.nearTarget === 'true';
    if (mode === 'near-key') return row.dataset.nearKey === 'true';
    if (mode === 'starred') return stars.has(row.dataset.symbol);
    return true;
  };
  const apply = () => {
    const term = plain(search.value.trim());
    const mode = filter.value;
    let visible = 0;
    groups.forEach((group, index) => {
      const rows = [...group.querySelectorAll('.watch-row')].sort(compare[sort.value] || compare.daily);
      rows.forEach(row => {
        const show = matches(row, mode) && plain(row.dataset.search).includes(term);
        row.classList.toggle('is-hidden', !show);
        if (show && index === 0) visible += 1;
        group.appendChild(row);
      });
    });
    const empty = document.getElementById('empty');
    empty.textContent = mode === 'starred' && !stars.size ? 'Tap the star beside a security to add it here.' : 'No securities match this view.';
    empty.classList.toggle('is-hidden', visible !== 0);
    document.querySelector('.table-wrap').classList.toggle('is-hidden', visible === 0);
    document.querySelectorAll('[data-star]').forEach(button => button.setAttribute('aria-pressed', String(stars.has(button.dataset.star))));
    views.forEach(button => button.setAttribute('aria-pressed', String(button.dataset.view === mode)));
    document.querySelector('[data-count="starred"]').textContent = [...groups[0].querySelectorAll('.watch-row')].filter(row => stars.has(row.dataset.symbol)).length;
    save('sessionStorage', 'ngxw.view', { search: search.value, filter: mode, sort: sort.value });
  };
  const saved = load('sessionStorage', 'ngxw.view', {});
  if (saved.search) search.value = saved.search;
  if (saved.filter) filter.value = saved.filter;
  if (saved.sort) sort.value = saved.sort;
  search.addEventListener('input', apply);
  filter.addEventListener('change', apply);
  sort.addEventListener('change', apply);
  views.forEach(button => button.addEventListener('click', () => {
    filter.value = button.dataset.view;
    apply();
    const list = document.getElementById('list-start');
    if (list.getBoundingClientRect().top < 0) list.scrollIntoView();
  }));
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-star]');
    if (!button) return;
    const symbol = button.dataset.star;
    stars.has(symbol) ? stars.delete(symbol) : stars.add(symbol);
    save('localStorage', 'ngxw.stars', [...stars]);
    apply();
  });
  apply();

  const updated = Date.parse(document.body.dataset.updated);
  const age = (Date.now() - updated) / 36e5;
  if (age > 80) {
    const notice = document.getElementById('stale');
    notice.textContent = `Last refresh was ${Math.floor(age / 24)} days ago. Prices may be out of date.`;
    notice.classList.remove('is-hidden');
  }
})();
"""


def write_report(
    path: Path,
    session: date,
    rows: list[dict],
    refreshed_at: datetime | None = None,
    source_label: str = "AFX",
    market_pulse: dict | None = None,
) -> None:
    """Atomically write a standalone, interactive watchlist dashboard."""
    refreshed_at = (refreshed_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    updated = refreshed_at.strftime("%d %b %Y, %H:%M UTC")
    as_of = session.strftime("%A, %d %b %Y")
    counts = {
        "all": len(rows),
        "near-target": sum(has_near_target(row.get("targets", [])) for row in rows),
        "near-key": sum(has_near_key_level(row) for row in rows),
        "starred": 0,
    }
    labels = {"all": "All", "near-target": "Near target", "near-key": "Near trend", "starred": "Starred"}
    nav = "".join(nav_button(mode, label, counts[mode]) for mode, label in labels.items())
    filters = "".join(f'<option value="{value}">{label}</option>' for value, label in FILTERS)
    sorts = "".join(f'<option value="{value}">{label}</option>' for value, label in SORTS)

    html = f'''<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0b1f33"><meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"><meta name="apple-mobile-web-app-title" content="NGX Watcher">
<meta name="description" content="NGX price-target and long-term trend watchlist.">
<title>NGX Watcher · {as_of} close</title>
<link rel="manifest" href="/manifest.webmanifest"><link rel="apple-touch-icon" href="/apple-touch-icon.png"><link rel="icon" href="/icon-192.png" type="image/png">
<link rel="preload" href="/fonts/inter.woff2" as="font" type="font/woff2" crossorigin><link rel="preload" href="/fonts/source-serif.woff2" as="font" type="font/woff2" crossorigin>
<script defer src="/_vercel/insights/script.js"></script>
<style>{STYLE}</style></head>
<body data-session="{session.isoformat()}" data-updated="{refreshed_at.isoformat(timespec="seconds")}">
<div class="safe-top" aria-hidden="true"></div>
<header class="masthead"><div class="wrap">
<div class="title"><div><p class="eyebrow">NGX Research</p><h1>NGX Watcher</h1></div><p class="session"><b>{session.strftime("%a %d %b")} close</b>Updated {refreshed_at.strftime("%d %b, %H:%M")} UTC</p></div>
{market_pulse_panel(market_pulse)}
{breadth_panel(rows)}
</div></header>
<main><div class="wrap">
<p id="stale" class="notice is-hidden" role="status"></p>
<nav class="views" aria-label="Views">{nav}</nav>
<div id="list-start"></div>
<div class="toolbar">
<label class="search"><span class="sr-only">Search securities</span><input id="search" type="search" placeholder="Search company or ticker" autocomplete="off" autocapitalize="off" spellcheck="false"></label>
<div class="selects"><label><span class="sr-only">Filter</span><select id="filter">{filters}</select></label>
<label><span class="sr-only">Sort</span><select id="sort">{sorts}</select></label></div>
</div>
<div class="table-wrap"><table><thead><tr><th class="label" scope="col">Security</th><th class="label" scope="col">Signal</th><th class="label num" scope="col">Close</th><th class="label" scope="col">Price target</th><th class="label num" scope="col">200-day SMA</th><th class="label num" scope="col">200-week SMA</th><th class="label num" scope="col">All-time high</th></tr></thead>
<tbody id="table-body">{"".join(table_row(row, i) for i, row in enumerate(rows))}</tbody></table></div>
<div id="card-list" class="cards">{"".join(card(row, i) for i, row in enumerate(rows))}</div>
<p id="empty" class="empty is-hidden" role="status"></p>
<footer><span>Sources: {escape(source_label)}</span><span>Last updated {updated}</span><span>For information only, not investment advice.</span><span>Version {APP_VERSION}</span></footer>
</div></main>
<script>{SCRIPT}</script></body></html>'''
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(html, encoding="utf-8")
    temporary.replace(path)
