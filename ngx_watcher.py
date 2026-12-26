#!/usr/bin/env python3
"""NGX Watcher: symmetric price-target proximity monitor.

Prints alerts when prices are within their configured proximity band around a
price target, irrespective of whether they approach from above or below.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.error import URLError, HTTPError

from report_renderer import money as fmt_price, write_report

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
STATE_PATH = ROOT / "state.json"
SMA_CACHE_PATH = ROOT / "sma_history.json"
SMA_CACHE_SCHEMA = 1
# 200 completed weeks require roughly 1,000 trading-day observations. Retain a
# small buffer for holiday-heavy periods, not an ever-growing full history.
SMA_DAILY_RETENTION = 1_150
USER_AGENT = "Mozilla/5.0 (compatible; NGXWatcher/1.0.0)"


@dataclass
class Quote:
    symbol: str
    price: float
    raw_price: str
    source_url: str
    source_updated: str | None = None
    change_text: str | None = None
    previous_price: float | None = None


@dataclass
class MovingAverage:
    symbol: str
    as_of: date
    close: float
    previous_close: float | None
    all_time_high: float
    daily_200: float | None
    weekly_200: float | None
    weekly_observations: int


@dataclass
class IndexPulse:
    symbol: str
    close: float
    change_pct: float | None
    daily_200: float | None
    month_change_pct: float | None


def load_json(path: Path, default):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    tmp.replace(path)


def fetch_html(url: str, timeout: int = 25) -> str:
    """Fetch an HTML page with a hard *total* wall-clock budget.

    ``urllib`` applies its timeout to individual socket operations; an upstream
    that slowly trickles bytes can therefore exceed the scheduler's total
    runtime. curl's ``--max-time`` bounds the entire transfer instead.
    """
    try:
        result = subprocess.run(
            [
                "curl",
                "--fail",
                "--location",
                "--silent",
                "--show-error",
                "--compressed",
                "--connect-timeout",
                str(min(5, timeout)),
                "--max-time",
                str(timeout),
                "--user-agent",
                USER_AGENT,
                url,
            ],
            capture_output=True,
            check=False,
            timeout=timeout + 2,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"timed out after {timeout}s: {url}") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise URLError(detail or f"curl exited {result.returncode} for {url}")
    return result.stdout.decode("utf-8", errors="replace")


def fetch_json(url: str, timeout: int) -> object:
    """Fetch a public JSON endpoint through the same bounded transport path."""
    try:
        return json.loads(fetch_html(url, timeout=timeout))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON from {url}") from exc


def fetch_tradingview_technicals(symbols: list[str], timeout: int) -> dict[str, MovingAverage]:
    """Read free published 200-SMA/ATH fields for NGX symbols in one batch.

    This avoids downloading or retaining a historical price series: the source
    supplies its current daily and weekly 200-SMA values on every refresh.
    Quotes and target alerts remain independently sourced from NGX/AFX.
    """
    endpoint = "https://scanner.tradingview.com/nigeria/scan"
    payload = json.dumps({
        "filter": [],
        "options": {"lang": "en"},
        "symbols": {"query": {"types": []}, "tickers": [f"NSENG:{symbol}" for symbol in symbols]},
        "columns": ["name", "close", "High.All", "SMA200", "SMA200|1W"],
    })
    try:
        result = subprocess.run(
            [
                "curl", "--fail", "--location", "--silent", "--show-error", "--compressed",
                "--connect-timeout", str(min(5, timeout)), "--max-time", str(timeout),
                "--user-agent", USER_AGENT, "--request", "POST",
                "--header", "Content-Type: application/json", "--data-binary", payload, endpoint,
            ], capture_output=True, check=False, timeout=timeout + 2,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("timed out fetching TradingView technicals") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise URLError(detail or "TradingView technical scanner request failed")
    try:
        response = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError("invalid JSON from TradingView technical scanner") from exc

    technicals: dict[str, MovingAverage] = {}
    as_of = datetime.now(timezone.utc).date()
    for row in response.get("data", []):
        source_symbol = str(row.get("s", ""))
        values = row.get("d", [])
        if not source_symbol.startswith("NSENG:") or len(values) != 5:
            continue
        _, source_close, all_time_high, daily_200, weekly_200 = values
        if not all(isinstance(value, (int, float)) for value in (source_close, all_time_high, daily_200)):
            continue
        symbol = source_symbol.split(":", 1)[1]
        technicals[symbol] = MovingAverage(
            symbol=symbol, as_of=as_of, close=float(source_close), previous_close=None,
            all_time_high=float(all_time_high), daily_200=float(daily_200),
            weekly_200=float(weekly_200) if isinstance(weekly_200, (int, float)) else None,
            weekly_observations=200 if isinstance(weekly_200, (int, float)) else 0,
        )
    if not technicals:
        raise ValueError("TradingView technical scanner returned no usable NGX technicals")
    return technicals


def fetch_tradingview_index_pulse(symbol: str, exchange: str, timeout: int) -> IndexPulse:
    """Fetch the verified NGX 30 snapshot used by the dashboard market-pulse card."""
    endpoint = "https://scanner.tradingview.com/nigeria/scan"
    payload = json.dumps({
        "filter": [],
        "options": {"lang": "en"},
        "symbols": {"query": {"types": []}, "tickers": [f"{exchange}:{symbol}"]},
        "columns": ["name", "close", "change", "SMA200", "Perf.1M"],
    })
    try:
        result = subprocess.run(
            [
                "curl", "--fail", "--location", "--silent", "--show-error", "--compressed",
                "--connect-timeout", str(min(5, timeout)), "--max-time", str(timeout),
                "--user-agent", USER_AGENT, "--request", "POST",
                "--header", "Content-Type: application/json", "--data-binary", payload, endpoint,
            ], capture_output=True, check=False, timeout=timeout + 2,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"timed out fetching {exchange}:{symbol} market pulse") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise URLError(detail or f"TradingView market-pulse request failed for {symbol}")
    try:
        response = json.loads(result.stdout)
        rows = response.get("data", [])
        values = rows[0].get("d", []) if rows else []
        _, close, change_pct, daily_200, month_change_pct = values
    except (AttributeError, IndexError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid TradingView market-pulse response for {symbol}") from exc
    if not isinstance(close, (int, float)):
        raise ValueError(f"TradingView market-pulse close unavailable for {symbol}")
    return IndexPulse(
        symbol=symbol,
        close=float(close),
        change_pct=float(change_pct) if isinstance(change_pct, (int, float)) else None,
        daily_200=float(daily_200) if isinstance(daily_200, (int, float)) else None,
        month_change_pct=float(month_change_pct) if isinstance(month_change_pct, (int, float)) else None,
    )


def strip_tags(text: str) -> str:
    text = re.sub(r"<script\b[^>]*>.*?</script>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<style\b[^>]*>.*?</style>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def parse_afx_quote(symbol: str, html: str, url: str) -> Quote:
    text = strip_tags(html)

    updated = None
    m = re.search(r"Last updated:\s*([^\n]+?GMT)", text, flags=re.I)
    if m:
        updated = m.group(1).strip()

    # Preferred sentence on AFX pages:
    # "The current share price of First HoldCo Plc (FIRSTHOLDCO) is NGN 55.00."
    m = re.search(
        rf"current share price of .*?\({re.escape(symbol)}\) is NGN\s*([0-9][0-9,]*(?:\.\d+)?)",
        text,
        flags=re.I,
    )
    if not m:
        # Fallback to quote tile: "FIRSTHOLDCO • 55.00 ▾ 6.00 (9.84%)"
        m = re.search(
            rf"\b{re.escape(symbol)}\b\s*•\s*([0-9][0-9,]*(?:\.\d+)?)\s*[▾▴▲▼+-]",
            text,
            flags=re.I,
        )
    if not m:
        raise ValueError(f"Could not parse current price for {symbol}")

    raw_price = m.group(1)
    price = float(raw_price.replace(",", ""))

    change_text = None
    m2 = re.search(rf"\b{re.escape(symbol)}\b\s*•\s*[^ ]+\s*([^\n]+?)\s+\d+\s+(?:minutes?|hours?|days?) ago", text, flags=re.I)
    if m2:
        change_text = m2.group(1).strip()

    return Quote(symbol=symbol, price=price, raw_price=raw_price, source_url=url, source_updated=updated, change_text=change_text)


def fetch_quote(symbol: str, url: str, timeout: int) -> Quote:
    """Fetch and parse one symbol with a bounded per-request timeout."""
    return parse_afx_quote(symbol, fetch_html(url, timeout=timeout), url)


def fetch_history(symbol: str, timeout: int) -> list[tuple[date, float]]:
    """Fetch history only for a one-time cache bootstrap or a newly added symbol."""
    url = f"https://afx.kwayisi.org/chart/ngx/{symbol.lower()}"
    html = fetch_html(url, timeout=timeout)
    points = [
        (date.fromisoformat(day), float(close))
        for day, close in re.findall(r'd\("(\d{4}-\d{2}-\d{2})"\),([0-9]+(?:\.\d+)?)', html)
    ]
    if len(points) < 200:
        raise ValueError(f"only {len(points)} daily closes; need 200")
    return points


def moving_average_from_points(
    symbol: str, points: list[tuple[date, float]], historical_high: float | None = None
) -> MovingAverage:
    """Compute averages from bounded local history, never from a provider-side SMA."""
    if len(points) < 200:
        raise ValueError(f"only {len(points)} cached daily closes; need 200")
    points = sorted({day: close for day, close in points}.items())

    weekly: dict[tuple[int, int], tuple[date, float]] = {}
    for day, close in points:
        iso = day.isocalendar()
        weekly[(iso.year, iso.week)] = (day, close)
    weekly_points = list(weekly.values())
    # A weekly bar is only final after Friday.  A Monday–Thursday close must
    # not change the 200-week SMA used by the daily monitor.
    if weekly_points and weekly_points[-1][0].weekday() < 4:
        weekly_points.pop()
    weekly_closes = [close for _, close in weekly_points]
    return MovingAverage(
        symbol=symbol,
        as_of=points[-1][0],
        close=points[-1][1],
        previous_close=points[-2][1] if len(points) >= 2 else None,
        all_time_high=max(historical_high or float("-inf"), max(close for _, close in points)),
        daily_200=sum(close for _, close in points[-200:]) / 200,
        weekly_200=(sum(weekly_closes[-200:]) / 200 if len(weekly_closes) >= 200 else None),
        weekly_observations=len(weekly_closes),
    )


def load_sma_cache() -> dict:
    """Load the compact rolling-close cache, discarding incompatible old schemas."""
    cache = load_json(SMA_CACHE_PATH, {"schema_version": SMA_CACHE_SCHEMA, "symbols": {}})
    if cache.get("schema_version") != SMA_CACHE_SCHEMA or not isinstance(cache.get("symbols"), dict):
        return {"schema_version": SMA_CACHE_SCHEMA, "symbols": {}}
    return cache


def cache_points(entry: dict) -> list[tuple[date, float]]:
    """Parse and de-duplicate persisted `[ISO date, close]` records safely."""
    parsed: dict[date, float] = {}
    for item in entry.get("daily", []):
        try:
            day, close = item
            parsed[date.fromisoformat(str(day))] = float(close)
        except (TypeError, ValueError):
            continue
    return sorted(parsed.items())


def store_sma_history(cache: dict, symbol: str, points: list[tuple[date, float]], historical_high: float) -> None:
    """Persist a bounded rolling window plus a separate ATH watermark."""
    unique = sorted({day: close for day, close in points}.items())
    cache.setdefault("symbols", {})[symbol] = {
        "daily": [[day.isoformat(), close] for day, close in unique[-SMA_DAILY_RETENTION:]],
        "historical_high": historical_high,
    }


def sma_proximity(close: float, sma: float, near_pct: float) -> tuple[bool, str, float]:
    """Return whether a close is within the symmetric SMA proximity band."""
    distance_pct = (close / sma - 1.0) * 100.0
    if abs(distance_pct) <= near_pct:
        side = "above" if distance_pct >= 0 else "below"
        return True, f"NEAR 200 SMA ({side} by {abs(distance_pct):.1f}%)", distance_pct
    return False, "", distance_pct


def parse_afx_listing(html: str, url: str) -> dict[str, Quote]:
    """Parse the compact AFX NGX listing table (one page contains many quotes)."""
    updated_match = re.search(r"Last updated:\s*([^<]+)", html, flags=re.I)
    updated = unescape(updated_match.group(1).strip()) if updated_match else None
    pattern = re.compile(
        r'href=https://afx\.kwayisi\.org/ngx/[a-z0-9-]+\.html title="[^"]+">'
        r'(?P<symbol>[A-Z0-9]+)</a><td><a href=https://afx\.kwayisi\.org/ngx/[a-z0-9-]+\.html '
        r'title="[^"]+">[^<]+</a><td>[^<]*<td>(?P<price>[0-9][0-9,]*(?:\.\d+)?)'
        r'<td(?:\s+class=[^ >]+)?>(?P<change>[+-][0-9][0-9,]*(?:\.\d+)?)',
        flags=re.I,
    )
    quotes: dict[str, Quote] = {}
    for match in pattern.finditer(html):
        symbol = match.group("symbol").upper()
        raw_price = match.group("price")
        price = float(raw_price.replace(",", ""))
        change = float(match.group("change").replace(",", ""))
        # The public listing table publishes the absolute daily change, so its
        # immediately preceding close is deterministically recoverable.
        previous_price = price - change
        quotes[symbol] = Quote(
            symbol=symbol,
            price=price,
            raw_price=raw_price,
            source_url=url,
            source_updated=updated,
            change_text=match.group("change"),
            previous_price=previous_price if previous_price > 0 else None,
        )
    return quotes


def fetch_ngx_official_quotes(url: str, timeout: int) -> dict[str, Quote]:
    """Read delayed EOD quotes from NGX's public equities-price-list endpoint.

    AFX remains primary. This single, public official endpoint is used only if
    AFX supplies no quotes; it does not need API credentials.
    """
    payload = fetch_json(url, timeout)
    if not isinstance(payload, list):
        raise ValueError("official NGX quote payload is not a list")
    quotes: dict[str, Quote] = {}
    for row in payload:
        if not isinstance(row, dict):
            continue
        try:
            symbol = str(row["Symbol"]).upper().strip()
            price = float(row["ClosePrice"])
            previous_price = float(row["PrevClosingPrice"])
            trade_date = str(row.get("TradeDate") or "").split("T", 1)[0] or None
        except (KeyError, TypeError, ValueError):
            continue
        if symbol and price >= 0:
            quotes[symbol] = Quote(
                symbol=symbol, price=price, raw_price=str(row["ClosePrice"]),
                source_url=url, source_updated=trade_date,
                change_text=str(row.get("Change", "")), previous_price=previous_price,
            )
    if not quotes:
        raise ValueError("official NGX endpoint returned no usable quotes")
    return quotes


def should_alert(item: dict, quote: Quote, default_near_pct: float) -> tuple[bool, str, float]:
    """Return whether price is within the symmetric proximity band around a PT.

    Price targets are reference levels, not directional trade instructions: a
    target is relevant only when the price is close to it from either side.
    """
    target = float(item["target"])
    near_pct = float(item.get("near_pct", default_near_pct))
    distance_pct = (quote.price / target - 1.0) * 100.0
    # Allow exact band-boundary prices despite binary floating-point rounding.
    if abs(distance_pct) <= near_pct + 1e-9:
        side = "above" if distance_pct >= 0 else "below"
        return True, f"NEAR PRICE TARGET ({side} by {abs(distance_pct):.1f}%)", distance_pct
    return False, "", distance_pct


def source_date(text: str | None) -> date | None:
    """Read a calendar date from a quote source's timestamp, if it carries one."""
    text = text or ""
    iso = re.search(r"\d{4}-\d{2}-\d{2}", text)
    named = re.search(r"\b([A-Z][a-z]{2})[a-z]* (\d{1,2}), (\d{4})|\b(\d{1,2}) ([A-Z][a-z]{2})[a-z]* (\d{4})", text)
    try:
        if iso:
            return date.fromisoformat(iso.group(0))
        if named:
            month, day, year = named.group(1, 2, 3) if named.group(1) else named.group(5, 4, 6)
            return datetime.strptime(f"{day} {month} {year}", "%d %b %Y").date()
    except ValueError:
        return None
    return None


def session_date(quotes: dict[str, Quote], rows: list[dict], dashboard: Path, now: datetime) -> date:
    """The trading session the prices belong to, never a weekend or a repeat day."""
    try:
        previous = dashboard.read_text(encoding="utf-8")
    except OSError:
        previous = ""
    last = re.search(r'data-session="(\d{4}-\d{2}-\d{2})"', previous)
    closes = {row["symbol"]: "" if row["close"] is None else str(row["close"]) for row in rows}
    # Identical closes across the whole watchlist mean the market did not trade.
    if last and dict(re.findall(r'data-symbol="([^"]+)" data-close="([^"]*)"', previous)) == closes:
        return date.fromisoformat(last.group(1))
    today = now.date()
    dated = [source_date(quote.source_updated) for quote in quotes.values()]
    dated = [d for d in dated if d and d.weekday() < 5 and 0 <= (today - d).days <= 10]
    if dated:
        return max(dated)
    day = today if now.hour >= 15 else today - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def investment_sort_key(row: dict) -> tuple:
    """Rank mean-reversion candidates by SMA position only, lowest 200D first."""
    daily_distance = row.get("daily_distance")
    weekly_distance = row.get("weekly_distance")
    return (
        daily_distance is None,
        daily_distance if daily_distance is not None else float("inf"),
        weekly_distance if weekly_distance is not None else float("inf"),
        row["watchlist_order"],
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(CONFIG_PATH))
    parser.add_argument("--state", default=str(STATE_PATH))
    parser.add_argument("--dry-run", action="store_true", help="Print status for every enabled symbol")
    parser.add_argument("--force", action="store_true", help="Ignore same-day alert de-duplication")
    parser.add_argument(
        "--bootstrap-sma-cache",
        action="store_true",
        help="One-time historical backfill for symbols missing a local SMA cache",
    )
    args = parser.parse_args()

    config_path = Path(args.config)
    state_path = Path(args.state)
    config = load_json(config_path, {})
    state = load_json(state_path, {"last_alerts": {}})
    today = datetime.now(timezone.utc).date().isoformat()
    source_template = config.get("source", "https://afx.kwayisi.org/ngx/{symbol_lower}.html")
    default_near_pct = float(config.get("default_near_pct", 5.0))
    notify_when_clear = bool(config.get("notify_when_clear", True))
    request_timeout = int(config.get("request_timeout_seconds", 8))
    max_workers = max(1, int(config.get("fetch_workers", 4)))
    sma_config = config.get("moving_averages", {})
    sma_enabled = bool(sma_config.get("enabled", False))
    sma_near_pct = float(sma_config.get("near_pct", default_near_pct))
    dashboard_config = config.get("dashboard", {})
    dashboard_path = Path(dashboard_config.get("path", "index.html"))
    if not dashboard_path.is_absolute():
        dashboard_path = ROOT / dashboard_path
    dashboard_url = str(dashboard_config.get("public_url", "")).strip()
    market_pulse_config = config.get("market_pulse", {})
    market_pulse_enabled = bool(market_pulse_config.get("enabled", False))
    community_liquidity = config.get("community_liquidity", {})
    community_liquidity_scores = community_liquidity.get("scores", {})

    alerts: list[str] = []
    target_alert_symbols: set[str] = set()
    daily_sma_near_symbols: set[str] = set()
    weekly_sma_near_symbols: set[str] = set()
    statuses: list[str] = []
    errors: list[str] = []

    enabled_items = [item for item in config.get("watchlist", []) if item.get("enabled", True)]
    symbol_urls: dict[str, str] = {}
    for item in enabled_items:
        symbol = item["symbol"].upper()
        symbol_urls.setdefault(symbol, source_template.format(symbol=symbol, symbol_lower=symbol.lower()))

    listing_pages = config.get("listing_pages", [])
    fallback_sources = config.get("fallback_sources", [])
    source_label = "AFX"
    quotes: dict[str, Quote] = {}
    quote_errors: dict[str, Exception] = {}
    listing_fetches_succeeded = 0
    if listing_pages:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(listing_pages))) as executor:
            futures = {executor.submit(fetch_html, url, request_timeout): url for url in listing_pages}
            for future in as_completed(futures):
                url = futures[future]
                try:
                    html = future.result()
                    listing_fetches_succeeded += 1
                    quotes.update(parse_afx_listing(html, url))
                except Exception:
                    # Individual pages below remain a resilient fallback if a listing page changes.
                    pass

    missing_symbols = {symbol: url for symbol, url in symbol_urls.items() if symbol not in quotes}
    # If every shared listing request failed at the transport layer, per-symbol
    # requests would multiply the same outage into 21 more calls.  Preserve the
    # dashboard and wait for the next scheduled refresh instead.
    if missing_symbols and (not listing_pages or listing_fetches_succeeded > 0):
        with ThreadPoolExecutor(max_workers=min(max_workers, len(missing_symbols))) as executor:
            futures = {
                executor.submit(fetch_quote, symbol, url, request_timeout): symbol
                for symbol, url in missing_symbols.items()
            }
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    quotes[symbol] = future.result()
                except Exception as exc:
                    quote_errors[symbol] = exc

    # When AFX is wholly unavailable, use the publicly accessible delayed NGX
    # price list rather than multiplying an AFX outage into further requests.
    if not quotes:
        for fallback in fallback_sources:
            if fallback.get("type") != "ngx_official_equities":
                continue
            try:
                official_quotes = fetch_ngx_official_quotes(str(fallback["url"]), request_timeout)
                quotes = {symbol: quote for symbol, quote in official_quotes.items() if symbol in symbol_urls}
                if quotes:
                    source_label = str(fallback.get("name") or "NGX official delayed prices")
                    quote_errors.clear()
                    break
            except (KeyError, URLError, TimeoutError, ValueError):
                continue

    # A total upstream outage is operationally different from a watcher failure:
    # no current prices are trustworthy, so keep the last verified dashboard and
    # emit a compact stale-source status with a successful process exit.
    source_unavailable = not quotes and bool(symbol_urls)

    moving_averages: dict[str, MovingAverage] = {}
    sma_errors: dict[str, Exception] = {}
    technicals_source_unavailable = False
    if sma_enabled:
        # Zero-cost live technicals: one bounded batch request every refresh.
        # This deliberately replaces the unavailable historical-cache bootstrap.
        try:
            moving_averages = fetch_tradingview_technicals(list(symbol_urls), request_timeout)
            for symbol, ma in moving_averages.items():
                quote = quotes.get(symbol)
                if quote:
                    # Keep current close/price movement tied to the watcher's
                    # primary NGX/AFX quote source; use TradingView only for ATH/SMA.
                    ma.close = quote.price
                    ma.previous_close = quote.previous_price
            missing_technicals = set(symbol_urls) - set(moving_averages)
            for symbol in missing_technicals:
                sma_errors[symbol] = ValueError("technical fields unavailable from source")

            # A ticker rename can leave the free scanner without a continuous
            # 200-week field even when its public AFX daily chart spans the full
            # period. Query only the missing-weekly names; never substitute its
            # close/ATH/200D values, which remain the primary technical source.
            missing_weekly = [symbol for symbol, ma in moving_averages.items() if ma.weekly_200 is None]
            if missing_weekly:
                with ThreadPoolExecutor(max_workers=min(max_workers, len(missing_weekly))) as executor:
                    futures = {executor.submit(fetch_history, symbol, request_timeout): symbol for symbol in missing_weekly}
                    for future in as_completed(futures):
                        symbol = futures[future]
                        try:
                            derived = moving_average_from_points(symbol, future.result())
                            moving_averages[symbol].weekly_observations = derived.weekly_observations
                            if derived.weekly_200 is not None:
                                moving_averages[symbol].weekly_200 = derived.weekly_200
                        except (URLError, TimeoutError, ValueError):
                            pass
            source_label = f"{source_label} · TradingView"
        except (URLError, TimeoutError, ValueError):
            # A public technical field outage must not replace populated levels
            # with blanks; retain the last verified dashboard until recovery.
            technicals_source_unavailable = True
            sma_enabled = False

    market_pulse: IndexPulse | None = None
    if market_pulse_enabled:
        try:
            market_pulse = fetch_tradingview_index_pulse(
                str(market_pulse_config.get("symbol", "NGX30")).upper(),
                str(market_pulse_config.get("exchange", "NSENG")).upper(),
                request_timeout,
            )
        except (URLError, TimeoutError, ValueError) as exc:
            # The index card is contextual, never a reason to suppress the
            # independently verified security watchlist.
            statuses.append(f"NGX 30 market pulse unavailable: {exc}")

    for item in enabled_items:
        symbol = item["symbol"].upper()
        name = item.get("name", symbol)
        try:
            if symbol in quote_errors:
                raise quote_errors[symbol]
            quote = quotes[symbol]
            if item.get("monitor_only", False):
                statuses.append(f"{name} ({symbol}): {fmt_price(quote.price)}; monitoring only")
                continue
            alert, reason, target_distance = should_alert(item, quote, default_near_pct)
            target = float(item["target"])
            status = (
                f"{name} ({symbol}): {fmt_price(quote.price)} vs PT {fmt_price(target)} "
                f"({target_distance:+.1f}%)"
            )
            statuses.append(status)

            state_key = f"{symbol}:pt:{target}:near{item.get('near_pct', default_near_pct)}"
            if alert:
                target_alert_symbols.add(symbol)
                prior = state.setdefault("last_alerts", {}).get(state_key)
                if args.force or prior != today:
                    alerts.append(
                        f"NGX Watcher: {reason}\n"
                        f"{name} ({symbol}) is {fmt_price(quote.price)} vs PT {fmt_price(target)}"
                    )
                    state["last_alerts"][state_key] = today
        except (HTTPError, URLError, TimeoutError, ValueError, KeyError) as exc:
            errors.append(f"{name} ({symbol}): {exc}")
        except Exception as exc:
            errors.append(f"{name} ({symbol}): unexpected error: {exc}")

    # MA checks are per security, not per target rule (e.g. Aradel PT1/PT2).
    if sma_enabled:
        for symbol in symbol_urls:
            name = next(item.get("name", symbol) for item in enabled_items if item["symbol"].upper() == symbol)
            try:
                if symbol in sma_errors:
                    # Source publishes no technicals for this security (shown
                    # as Not available); that is not a refresh failure.
                    statuses.append(f"{name} ({symbol}) SMA: not available from source")
                    continue
                ma = moving_averages[symbol]
                daily_alert, daily_reason, daily_distance = sma_proximity(ma.close, ma.daily_200, sma_near_pct)
                weekly_alert = False
                weekly_reason = ""
                weekly_distance = None
                if ma.weekly_200 is not None:
                    weekly_alert, weekly_reason, weekly_distance = sma_proximity(ma.close, ma.weekly_200, sma_near_pct)

                if daily_alert:
                    daily_sma_near_symbols.add(symbol)
                if weekly_alert:
                    weekly_sma_near_symbols.add(symbol)

                weekly_text = (
                    f"200W SMA {fmt_price(ma.weekly_200)} ({weekly_distance:+.1f}%)"
                    if ma.weekly_200 is not None
                    else f"200W SMA unavailable ({ma.weekly_observations}/200 weekly closes)"
                )
                statuses.append(
                    f"{name} ({symbol}) SMA @ {ma.as_of.isoformat()}: close {fmt_price(ma.close)}; "
                    f"200D SMA {fmt_price(ma.daily_200)} ({daily_distance:+.1f}%); {weekly_text}"
                )
                for timeframe, alert, reason, sma in (
                    ("daily", daily_alert, daily_reason, ma.daily_200),
                    ("weekly", weekly_alert, weekly_reason, ma.weekly_200),
                ):
                    if not alert or sma is None:
                        continue
                    state_key = f"{symbol}:sma200:{timeframe}:near{sma_near_pct}"
                    prior = state.setdefault("last_alerts", {}).get(state_key)
                    if args.force or prior != today:
                        alerts.append(
                            f"NGX Watcher: {reason}\n"
                            f"{name} ({symbol}) closed {fmt_price(ma.close)} vs {timeframe} 200 SMA {fmt_price(sma)}"
                        )
                        state["last_alerts"][state_key] = today
            except Exception as exc:
                errors.append(f"{name} ({symbol}) SMA: {exc}")

    # Capture the completed source-refresh time once. The static report embeds this
    # value, so a visitor opening the app never changes its “Last Updated” timestamp.
    refreshed_at = datetime.now(timezone.utc)
    report_rows: list[dict] = []
    for watchlist_order, symbol in enumerate(symbol_urls):
        item_rows = [item for item in enabled_items if item["symbol"].upper() == symbol]
        name = item_rows[0].get("name", symbol)
        ma = moving_averages.get(symbol)
        quote = quotes.get(symbol)
        close = ma.close if ma else (quote.price if quote else None)
        targets = []
        for item in item_rows:
            if item.get("monitor_only", False):
                continue
            target = float(item["target"])
            target_distance = (close / target - 1.0) * 100 if close is not None else None
            # Legacy direction remains ignored by alert logic, but it supplies the
            # display-only target role: above-or-equal is an exit level, otherwise entry.
            role = "exit" if item.get("direction") == "above_or_equal" else "entry"
            targets.append({
                "value": target,
                "distance": target_distance,
                "near_pct": float(item.get("near_pct", default_near_pct)),
                "role": role,
            })
        report_rows.append({
            "name": name,
            "symbol": symbol,
            "close": close,
            "previous_close": ma.previous_close if ma else (quote.previous_price if quote else None),
            "price_change": ((ma.close / ma.previous_close - 1) * 100 if ma and ma.previous_close else ((quote.price / quote.previous_price - 1) * 100 if quote and quote.previous_price else None)),
            "targets": targets,
            "community_liquidity": community_liquidity_scores.get(symbol),
            "all_time_high": ma.all_time_high if ma else None,
            "ath_distance": ((ma.close / ma.all_time_high - 1) * 100 if ma and ma.all_time_high else None),
            "daily_200": ma.daily_200 if ma else None,
            "daily_distance": ((ma.close / ma.daily_200 - 1) * 100 if ma and ma.daily_200 else None),
            "weekly_200": ma.weekly_200 if ma else None,
            "weekly_distance": ((ma.close / ma.weekly_200 - 1) * 100 if ma and ma.weekly_200 else None),
            "weekly_observations": ma.weekly_observations if ma else 0,
            "watchlist_order": watchlist_order,
        })
    report_rows.sort(key=investment_sort_key)
    report_as_of = session_date(quotes, report_rows, dashboard_path, refreshed_at)
    # Never replace a verified populated dashboard when either the quotes or the
    # free technical-fields source is unavailable for this refresh.
    preserve_existing_dashboard = (source_unavailable or technicals_source_unavailable) and dashboard_path.exists()
    try:
        if preserve_existing_dashboard:
            reason = "all quote sources unavailable" if source_unavailable else "technical source unavailable"
            errors.append(f"dashboard preserved: {reason}")
        else:
            write_report(
                dashboard_path,
                report_as_of,
                report_rows,
                refreshed_at=refreshed_at,
                source_label=source_label,
                market_pulse=(
                    {
                        "close": market_pulse.close,
                        "change_pct": market_pulse.change_pct,
                        "month_change_pct": market_pulse.month_change_pct,
                        "daily_distance": (
                            (market_pulse.close / market_pulse.daily_200 - 1) * 100
                            if market_pulse.daily_200 else None
                        ),
                    }
                    if market_pulse else None
                ),
            )
    except Exception as exc:
        errors.append(f"dashboard: {exc}")

    if not args.dry_run:
        if source_unavailable or technicals_source_unavailable:
            source_name = "quote" if source_unavailable else "technical"
            print(f"NGX Watcher: {source_name} source unavailable, existing dashboard preserved.")
            save_json(state_path, state)
            return 0
        print(f"NGX Watcher: {report_as_of.strftime('%d %b')} close")
        print(
            f"PT: {len(target_alert_symbols)} active/near · "
            f"200D: {len(daily_sma_near_symbols)} near · "
            f"200W: {len(weekly_sma_near_symbols)} near"
        )
        if dashboard_url:
            print(f"Dashboard: {dashboard_url}")
        if errors:
            print("Errors: " + "; ".join(errors), file=sys.stderr)
            save_json(state_path, state)
            return 1
    elif args.dry_run:
        print(f"NGX Watcher dry run @ {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
        if statuses:
            print("\n".join(statuses))
        if alerts:
            print("\nAlerts that would be emitted:")
            print("\n\n".join(alerts))
        else:
            print("No alerts due.")
        if errors:
            print("\nErrors:", file=sys.stderr)
            print("\n".join(errors), file=sys.stderr)
    elif errors:
        # Surface source/parser failures in cron instead of failing silently.
        print("NGX Watcher errors:\n" + "\n".join(errors), file=sys.stderr)
        save_json(state_path, state)
        return 1

    save_json(state_path, state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
