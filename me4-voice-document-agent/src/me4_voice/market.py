"""Timestamped US equity quotes from Nasdaq's public market-data endpoint."""

from datetime import datetime, timedelta
import json
import re
from urllib.parse import quote
from urllib.request import Request
from zoneinfo import ZoneInfo

from . import openrouter

QUOTE = re.compile(
    r"^(?:(?:what(?:'s| is)|give me|show me|look up|check|find)\s+)?(?:the\s+)?"
    r"(?:(?:latest(?: available)?|current|live)\s+)?"
    r"(?:(?:stock|share) price (?:of|for) (?P<after>[^?.,;]+)|"
    r"(?P<before>[^?.,;]+?)(?:['’]s)? (?:stock|share) price)"
    r"(?:\s*[?.!]|$)", re.I)
FOLLOWUP = re.compile(r"(?:and\s+)?(?:what|how) about ([\w.$ -]{1,60})[?!.]?", re.I)
BARE_FOLLOWUP = re.compile(r"(?i:and)\s+(\$?[A-Z][\w.-]*(?:\s+(?:[A-Z][\w.-]*|&)){0,4})\s*\?")
SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
NAMED_SYMBOL = re.compile(r"[\w.& -]+\s+\(\$?([A-Z][A-Z0-9.-]{0,9})\)")


def followup_subject(question):
    match = FOLLOWUP.fullmatch(question) or BARE_FOLLOWUP.fullmatch(question)
    return match[1] if match else None
PRICE = re.compile(r"\$(\d[\d,]*\.\d{2,4})")
EASTERN = ZoneInfo("America/New_York")


class SymbolUnclear(ValueError):
    """Nasdaq lookup did not identify a unique equity."""


def subject(question, prior=""):
    if re.search(r"\b(?:yesterday|ago|forecast|target|historical|previous close|in 20\d\d)\b", question, re.I):
        return None
    if match := QUOTE.match(question):
        name = match["before"] or match["after"]
    elif QUOTE.match(prior) and (followup := followup_subject(question)):
        name = followup
    else:
        return None
    name = name.strip().lstrip("$")
    if explicit := NAMED_SYMBOL.fullmatch(name):
        return explicit[1]
    return name if re.fullmatch(r"[\w.& -]{1,60}", name) else None


def read(path):
    request = Request("https://api.nasdaq.com/api/" + path, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json",
    })
    limit = openrouter.within(7)
    with openrouter.Deadline(limit) as deadline, deadline.opener().open(request, timeout=limit) as response:
        return json.load(response)["data"]


def resolve(name):
    rows = read("autocomplete/slookup/10?search=" + quote(name, safe="")) or []
    stocks = [row for row in rows if row.get("asset") == "STOCKS" and SYMBOL.fullmatch(row.get("symbol") or "")]
    exact = {row["symbol"] for row in stocks if row["symbol"].casefold() == name.casefold()}
    matching = {row["symbol"] for row in stocks if re.match(
        rf"{re.escape(name)}\b", row.get("name", ""), re.I)}
    choices = exact or matching
    return next(iter(choices)) if len(choices) == 1 else None


def lookup(name, now):
    ticker = resolve(name)
    if ticker is None:
        raise SymbolUnclear("unknown or ambiguous US stock symbol")
    endpoint = f"quote/{ticker}/info?assetclass=stocks"
    data = read(endpoint)
    if data.get("symbol") != ticker or not data.get("exchange") or not data.get("marketStatus"):
        raise ValueError("quote identity or market status missing")
    state = data["marketStatus"]
    secondary = data.get("secondaryData")
    regular = data["primaryData"]
    # Nasdaq provides extended session data separately from the regular-session print.
    extended = state.casefold() in {"pre-market", "after hours", "after-hours", "post-market"}
    trade = secondary if extended and secondary and PRICE.fullmatch(secondary.get("lastSalePrice") or "") else regular
    match = PRICE.fullmatch(trade.get("lastSalePrice") or "")
    stamp = datetime.strptime(trade["lastTradeTimestamp"], "%b %d, %Y %I:%M %p ET").replace(tzinfo=EASTERN)
    age = now.astimezone(EASTERN) - stamp
    if not match or age < -timedelta(minutes=2) or age > timedelta(days=7):
        raise ValueError("invalid or stale Nasdaq quote")
    is_live = trade.get("isRealTime")
    if state.casefold() == "open" and age > timedelta(minutes=30):
        raise ValueError("stale Nasdaq quote while the market is open")
    status = ("regular-session close" if trade is regular and state.casefold() != "open" else
              "extended-hours quote" if trade is not regular else "regular-session quote")
    feed = ("Nasdaq marks the feed real-time" if is_live is True else
            "Nasdaq marks the feed delayed" if is_live is False else "feed delay unspecified")
    price, exchange = match[1], data["exchange"]
    timestamp = stamp.strftime("%Y-%m-%d %H:%M %Z")
    label = f"{data['companyName']} ({ticker})"
    detail = f"{price} USD on {exchange} at {timestamp}"
    return {"status": "answered", "answer": f"{label} — {detail}. {status.capitalize()}. "
            f"Market status: {state}. {feed}.",
            "quote": {"symbol": ticker, "price": price.replace(",", ""), "currency": "USD",
                      "exchange": exchange, "timestamp": stamp.isoformat(), "market_status": state,
                      "quote_type": status, "is_real_time": is_live},
            "sources": [{"url": f"https://www.nasdaq.com/market-activity/stocks/{ticker.lower()}",
                         "quote": f"{ticker} · {exchange} · {trade['lastSalePrice']} · {trade['lastTradeTimestamp']} · {state}"}]}


# The publisher's U.S. quote block pairs each price with its own dated session.
SNAPSHOT_HEADER = re.compile(r"(?m)^(?P<symbol>[A-Z][A-Z0-9.-]{0,9})\s+•\s+U\.S\.:\s+(?P<exchange>[^\n]+)$")
SNAPSHOT_TRADE = re.compile(
    r"(?m)^\$(?P<price>\d[\d,]*\.\d{2,4})[^\n]*\n"
    r"(?P<session>PRE-MARKET|AFTER HOURS|AT CLOSE|OPEN|AT OPEN|AS OF)\|[^\n]*?"
    r"(?P<stamp>[A-Z][a-z]{2} \d{1,2}, \d{4} \d{1,2}:\d{2} [ap]\.m\. E[SD]T)\b")
SNAPSHOT_SESSIONS = {"PRE-MARKET": "pre-market", "AFTER HOURS": "after-hours", "AT CLOSE": "regular-session close",
                     "OPEN": "open-session", "AT OPEN": "open-session", "AS OF": "session unspecified"}


def web_snapshot(name, now):
    """Use a dated source page when no direct feed is available. A snapshot establishes its own session only."""
    from . import research

    query = f"{name} US stock quote price currency exchange latest timestamp session previous close"
    data, elapsed = research.search(query, ("wsj.com",))
    matches = {}
    for row in data["results"]:
        raw = row.get("raw_content") or ""
        url = row.get("url") or ""
        if not research.domain_match(url, ("wsj.com",), secure=True):
            continue
        header = SNAPSHOT_HEADER.search(raw[:350])
        title = row.get("title") or ""
        if not header or not (header["symbol"].casefold() == name.casefold()
                              or re.match(rf"{re.escape(name)}\b", title, re.I)):
            continue
        trades = []
        for trade in SNAPSHOT_TRADE.finditer(raw[header.end():header.end() + 500]):
            stamp = datetime.strptime(trade["stamp"][:-4].replace(".", ""), "%b %d, %Y %I:%M %p").replace(tzinfo=EASTERN)
            if stamp.tzname() != trade["stamp"][-3:] or not timedelta(minutes=-2) <= now - stamp <= timedelta(days=7):
                continue
            trades.append((stamp, trade))
        if trades:
            matches[header["symbol"]] = (header, trades, url)
    usage = {"tavily": data.get("usage"), "timings": {"search_ms": elapsed}}
    if len(matches) != 1:
        return {"status": "abstained", "reason": "quote_snapshot_unavailable",
                "answer": "I couldn't verify a dated U.S. stock quote from the available sources.", "sources": [], **usage}
    header, trades, url = next(iter(matches.values()))
    stamp, latest = max(trades, key=lambda item: item[0])
    ticker, exchange, price = header["symbol"], header["exchange"].strip(), latest["price"]
    session = SNAPSHOT_SESSIONS[latest["session"]]
    text = f"{ticker} · {exchange} · {price} USD at {latest['stamp']} ({session} snapshot)."
    closes = [(t, record) for t, record in trades if record["session"] == "AT CLOSE" and t < stamp]
    sources = [{"url": url, "quote": f"{header[0]} — {' '.join(latest[0].split())}"}]
    if closes:
        _, closing = max(closes, key=lambda item: item[0])
        text += f" The regular-session close shown was {closing['price']} USD at {closing['stamp']}."
        sources.append({"url": url, "quote": " ".join(closing[0].split())})
    return {"status": "answered", "answer": text + " This web snapshot could be delayed. Current market status is unverified.",
            "quote": {"symbol": ticker, "price": price.replace(",", ""), "currency": "USD", "exchange": exchange,
                      "timestamp": stamp.isoformat(), "market_status": "unverified", "quote_type": session,
                      "is_real_time": None, "source_session": session},
            "sources": sources, "usage": {"tavily": data.get("usage")}, "timings": {"search_ms": elapsed}}
