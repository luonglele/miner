"""Collect the current event dates from the public Minar y Ganar history pages."""
import argparse
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from lxml import html as lxml_html

ORIGIN = "https://minaryganar.com"
HISTORY = ORIGIN + "/rollercoin/event-history"
CATEGORIES = {
    "progression-event": "Progression Event",
    "puzzle-event": "Puzzle Event",
    "burning-event": "Burning Event",
    "resource-well": "Resource Well",
}
DETAIL = re.compile(r"/rollercoin/events/[^/]+/[^/]+/?$")
VI_DATE = re.compile(r"(\d{1,2})\s+tháng\s+(\d{1,2})\s*,?\s*(\d{4})", re.IGNORECASE)
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
STABLE_CATEGORIES = {"progression-event", "puzzle-event", "burning-event"}


def event_url(href):
    url = urlsplit(urljoin(ORIGIN, href or ""))
    if url.scheme == "https" and url.netloc == "minaryganar.com" and DETAIL.fullmatch(url.path):
        return urlunsplit(("https", url.netloc, url.path.rstrip("/"), "lang=vi", ""))
    return None


def image_url(card):
    for image in card.iter("img"):
        source = image.get("src") or image.get("data-src") or ""
        url = urlsplit(urljoin(ORIGIN, source))
        if url.path == "/_next/image":
            url = urlsplit(parse_qs(url.query).get("url", [""])[0])
        if url.scheme == "https" and url.netloc in {"api.minaryganar.com", "minaryganar.com"}:
            if "/assets/rollercoin/events/" in url.path:
                return url.geturl()
    return None


def dates_in(card, text):
    values = [time.get("datetime", "") for time in card.iter("time")]
    if len(values) >= 2 and all(ISO_DATE.match(value) for value in values[:2]):
        return (date.fromisoformat(values[0][:10]), date.fromisoformat(values[1][:10]))
    matches = VI_DATE.findall(text)
    if len(matches) != 2:
        return None
    return tuple(date(int(year), int(month), int(day)) for day, month, year in matches)


def parse_category(html, category):
    label = CATEGORIES[category]
    page = lxml_html.fromstring(html)
    main = next(page.iter("main"), page)
    if not any(" ".join(tag.text_content().split()).casefold() == label.casefold()
               for tag in main.iter("h1", "h2", "h3")):
        raise ValueError(f"Missing {label} heading")
    for node in list(main.iter("script", "style", "noscript")):
        node.drop_tree()

    links = [(link, event_url(link.get("href"))) for link in main.iter("a")]
    links = [(link, url) for link, url in links if url]
    events = {}
    for link, url in links:
        if url in events:
            continue
        for card in (link, *link.iterancestors()):
            if card is main or card.tag in {"body", "html", "[document]"}:
                break
            headings = list(card.iter("h2", "h3", "h4"))
            found = dates_in(card, " ".join(card.itertext()))
            if not headings or not found:
                continue
            card_urls = {event_url(a.get("href")) for a in card.iter("a")}
            if any(other and other != url for other in card_urls):
                break
            start, end = found
            name = " ".join(headings[0].text_content().split())
            if start > end or not name or name.casefold() == label.casefold():
                continue
            events[url] = {
                "name": name,
                "category": label,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "url": url,
                "image": image_url(card),
            }
            break
    if len(events) != len({url for _, url in links}) or (not events and category in STABLE_CATEGORIES):
        raise ValueError(f"Could not parse {label} cards")
    return list(events.values())


def retrieve(category):
    request = Request(
        f"{HISTORY}/{category}?lang=vi",
        headers={"User-Agent": "RollerCoin-Viet-Nam-Event-Sync/1.0", "Accept": "text/html"},
    )
    with urlopen(request, timeout=30) as reply:
        body = reply.read(5_000_001)
        if len(body) > 5_000_000:
            raise ValueError(f"Unexpected response size for {category}")
    return parse_category(body, category)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    today = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date().isoformat()
    event_list = [event for category in CATEGORIES for event in retrieve(category)]
    # Retain upcoming events so the browser can show one as soon as its date begins.
    events = [event for event in event_list if event["end"] >= today]
    events.sort(key=lambda event: (event["end"], event["name"]))
    output.write_text(json.dumps({
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "events": events,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
