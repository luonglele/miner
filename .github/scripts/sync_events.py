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

def asset_url(image):
    source = image.get("src") or image.get("data-src") or ""
    url = urlsplit(urljoin(ORIGIN, source))
    if url.path == "/_next/image":
        url = urlsplit(urljoin(ORIGIN, parse_qs(url.query).get("url", [""])[0]))
    if url.scheme == "https" and url.netloc in {"api.minaryganar.com", "minaryganar.com"}:
        if url.path.startswith("/assets/rollercoin/"):
            return url.geturl()
    return None

def image_url(card):
    for image in card.iter("img"):
        url = asset_url(image)
        if url and "/assets/rollercoin/events/" in url:
            return url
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

def clean(text):
    return " ".join(text.split())


def number(text):
    compact = re.sub(r"[\s.,]", "", text)
    return int(compact) if compact.isdecimal() else None

def reward_image(card):
    for img in card.iter("img"):
        url = asset_url(img)
        if url and any(part in urlsplit(url).path for part in ("/items/", "/miners/", "/parts/", "/racks/")):
            label = clean(img.get("alt", ""))
            if label.casefold() not in {"pts", "points", "xp"}:
                return url, label
    return None, ""

def progression_rewards(main):
    for table in main.iter("table"):
        rewards = []
        for row in table.iter("tr"):
            cells = row.findall("td")
            if len(cells) < 4:
                continue
            tier, total, points = [number(clean(cell.text_content())) for cell in cells[:3]]
            if tier is None or total is None or points is None:
                continue
            fields = [clean(cell.text_content()) for cell in cells[3:]]
            fields = [field for field in fields if field]
            image, label = reward_image(row)
            if fields or image:
                rewards.append({
                    "tier": tier, "total": total, "points": points,
                    "name": fields[0] if fields else label,
                    "detail": " · ".join(fields[1:]), "image": image,
                })
        if rewards and len({reward["tier"] for reward in rewards}) == len(rewards):
            return rewards
    return []

def reward_section(main):
    headings = {"lộ trình phần thưởng", "reward path", "camino de recompensas"}
    elements = list(main.iter())
    for i, node in enumerate(elements):
        if node.tag not in {"h2", "h3", "h4"} or clean(node.text_content()).casefold() not in headings:
            continue
        stop = next((j for j in range(i + 1, len(elements))
                     if elements[j].tag in {"h1", "h2"}), len(elements))
        return elements[i + 1:stop]
    return []

BURN_LEVEL = re.compile(r"^Lv\.?\s*(\d+)$", re.IGNORECASE)
BURN_VALUE = re.compile(r"(\d[\d .,]*)\s*\+\s*(\d[\d .,]*)")

def puzzle_path(main):
    def by_class(node, name):
        return node.xpath(
            './/*[contains(concat(" ", normalize-space(@class), " "), $token)]',
            token=" " + name + " ",
        )

    def visible(node):
        if node is None:
            return ""
        return clean("".join(node.xpath(
            './/text()[not(ancestor::*[contains(concat(" ", normalize-space(@class), " "), " sr-only ")])]'
        )))

    tracks = by_class(main, "rc-puz-rewards")
    for track in tracks:
        rows = []
        steps = [node for node in track if node.tag == "li" and node.get("data-level") is not None]
        for step in steps:
            tier = number(step.get("data-level", ""))
            fields = [next(iter(by_class(step, "rc-puz-reward__" + key)), None)
                      for key in ("xp", "name", "value", "image")]
            total = number(visible(fields[0]))
            name, detail = visible(fields[1]), visible(fields[2])
            if tier != len(rows) + 1 or not total or (rows and total <= rows[-1]["total"]) or not name:
                break
            image = asset_url(fields[3]) if fields[3] is not None else None
            rows.append({"tier": tier, "total": total, "points": None,
                         "name": name, "detail": detail, "image": image})
        if rows and len(rows) == len(steps):
            return rows
    return []


def card_rewards(main, category):
    nodes = reward_section(main)
    boundary = set(nodes)
    rewards = {}
    for node in reversed(nodes):
        if node.tag not in {"a", "div", "li", "article", "button", "section"}:
            continue
        if any(descendant not in boundary for descendant in node.iter()):
            continue
        parts = [clean(text) for text in node.itertext() if text.strip()]
        image, label = reward_image(node)
        if category == "burning-event":
            marks = [BURN_LEVEL.fullmatch(part) for part in parts]
            levels = [int(mark.group(1)) for mark in marks if mark]
            match = BURN_VALUE.search(" ".join(part for part, mark in zip(parts, marks) if not mark))
            if len(levels) != 1 or not match or not image:
                continue
            tier, total, points = levels[0], number(match[1]), number(match[2])
            fields = []
        else:
            if len(parts) < 3 or next(node.iter("img"), None) is None:
                continue
            tier, total = (number(part) for part in parts[:2])
            if tier is None or total is None or len([part for part in parts if number(part) is not None]) != 2:
                continue
            points = None
            fields = parts[2:]
        if tier > 0 and total is not None and tier not in rewards:
            file = Path(urlsplit(image).path).stem if image else ""
            name = fields[0] if fields else label or file.replace("_", " ").title()
            rewards[tier] = {
                "tier": tier, "total": total, "points": points,
                "name": name, "detail": " · ".join(fields[1:]), "image": image,
            }
    return [rewards[tier] for tier in sorted(rewards)]

def parse_detail(html, category, ending=None):
    page = lxml_html.fromstring(html)
    main = next(page.iter("main"), page)
    for node in list(main.iter("script", "style", "noscript")):
        node.drop_tree()
    if category == "Progression Event":
        rewards = progression_rewards(main)
    elif category in {"Burning Event", "Puzzle Event"}:
        rewards = (puzzle_path(main) if category == "Puzzle Event" else []) or card_rewards(
            main, "burning-event" if category == "Burning Event" else "puzzle-event"
        )
    else:
        rewards = progression_rewards(main) or card_rewards(main, "puzzle-event")
    end_time = None
    times = [time.get("datetime", "") for time in main.iter("time")]
    if len(times) >= 2 and "T" in times[1]:
        moment = datetime.fromisoformat(times[1].replace("Z", "+00:00"))
        if moment.utcoffset() is not None:
            local = moment.astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
            if local.date().isoformat() == ending:
                end_time = local.isoformat(timespec="seconds")
    return rewards, end_time

def fetch_html(url):
    request = Request(url, headers={
        "User-Agent": "RollerCoin-Viet-Nam-Event-Sync/1.0", "Accept": "text/html",
    })
    with urlopen(request, timeout=20) as reply:
        body = reply.read(5_000_001)
        if len(body) > 5_000_000:
            raise ValueError(f"Unexpected response size for {url}")
        return body.decode(reply.headers.get_content_charset() or "utf-8")

def retrieve(category):
    return parse_category(fetch_html(f"{HISTORY}/{category}?lang=vi"), category)

def attach_rewards(event, previous):
    try:
        fetched, end_time = parse_detail(fetch_html(event["url"]), event["category"], event["end"])
    except (OSError, ValueError) as error:
        print(f"Cannot update rewards for {event['name']}: {error}")
        fetched, end_time = [], None
    if not fetched and event["category"] == "Puzzle Event":
        url = urlsplit(event["url"])._replace(query="lang=en").geturl()
        try:
            fetched, alternate_end = parse_detail(fetch_html(url), event["category"], event["end"])
            end_time = end_time or alternate_end
        except (OSError, ValueError) as error:
            print(f"Cannot read English rewards for {event['name']}: {error}")
    if len(fetched) < len(previous.get("rewards", [])):
        fetched = previous["rewards"]
    # Keep verified names and images from the same event when the source only lists a number.
    old_rows = {row["tier"]: row for row in previous.get("rewards", [])}
    for reward in fetched:
        old = old_rows.get(reward["tier"], {})
        if old.get("total") == reward["total"]:
            for field in ("name", "detail", "image"):
                if not reward.get(field) and old.get(field):
                    reward[field] = old[field]
    event["rewards"] = fetched
    end_time = end_time or previous.get("endsAt")
    if end_time:
        event["endsAt"] = end_time

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    today = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date().isoformat()
    event_list = [event for category in CATEGORIES for event in retrieve(category)]
    # Retain upcoming events so the browser can show one as soon as its date begins.
    events = [event for event in event_list if event["end"] >= today]
    seed = Path("events.json")
    previous = json.loads(seed.read_text(encoding="utf-8"))["events"] if seed.is_file() else []
    keys = {(event["url"], event["start"], event["end"]): event for event in previous}
    for event in events:
        attach_rewards(event, keys.get((event["url"], event["start"], event["end"]), {}))
    events.sort(key=lambda event: (event["end"], event["name"]))
    output.write_text(json.dumps({
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "events": events,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()
