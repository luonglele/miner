"""Refresh the hamster catalog and the public Expedition table for GitHub Pages."""
import argparse
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

from lxml import etree, html

from sync_events import fetch_html

CRYPTO = "https://cryptogametools.com/hamsters/"
MINAR = "https://minaryganar.com"
EXPEDITIONS = MINAR + "/rollercoin/hamsters/expeditions?lang=vi"
STATS = {"health": "health", "strength": "strength", "luck": "luck"}
DIGITS = re.compile(r"^\d{1,3}$")
MAP = re.compile(
    r"^(.*?)\s+Duration\s*:\s*(\d+(?:[.,]\d+)?)\s*h\s+"
    r"Difficulty\s*:\s*(\d+)\s+Reward value\s*:\s*(\d+)\s+"
    r"Reward amount\s*:\s*(\d+)\s*$", re.I,
)
RATE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
GEN = re.compile(r"\b([1-9])(?:st|nd|rd|th)?\s*(?:gen(?:eration)?|thế hệ)\b", re.I)
HEADING = {"h1", "h2", "h3", "h4", "strong"}
IGNORE = {"health", "strength", "luck", "level", "stats", "base stats", "ultimate", "hamsters"}


def clean(s):
    return " ".join(s.split())


def key(s):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", s).lower())


def tokens(node):
    return [clean(text) for text in node.itertext() if clean(text)]


def hamster_link(node):
    for a in node.iter("a"):
        url = urlsplit(urljoin(MINAR, a.get("href", "")))
        if url.scheme == "https" and url.netloc == "minaryganar.com" and url.path == "/rollercoin/hamsters":
            hamster = parse_qs(url.query).get("hamster")
            if hamster:
                query = urlencode({"hamster": hamster[0], "lang": "vi"})
                return clean(a.text_content()), urlunsplit(("https", url.netloc, url.path, query, ""))
    return "", ""


def parse_expeditions(source):
    root = html.fromstring(source)
    for table in root.iter("table"):
        for row in table.iter("tr"):
            headers = list(row.iterchildren("th", "td"))
            maps = []
            for i, cell in enumerate(headers):
                match = MAP.fullmatch(clean(" ".join(cell.itertext())))
                if match:
                    name, hours, difficulty, value, amount = match.groups()
                    maps.append((i, {
                        "name": name.strip(), "hours": float(hours.replace(",", ".")),
                        "difficulty": int(difficulty), "rewardValue": int(value), "rewardAmount": int(amount),
                    }))
            if len(maps) < 2 or len({m["name"] for _, m in maps}) != len(maps):
                continue
            baseline = []
            for entry in table.iter("tr"):
                fields = list(entry.iterchildren("th", "td"))
                if len(fields) <= maps[-1][0]:
                    continue
                name, url = hamster_link(entry)
                level_input = next(entry.iter("select"), None)
                if not name or level_input is None:
                    continue
                options = [(int(opt.get("value") or clean(opt.text_content())), "selected" in opt.attrib)
                           for opt in level_input.iter("option")
                           if (opt.get("value") or clean(opt.text_content())).isdigit()]
                if not options:
                    continue
                level = next((v for v, selected in options if selected), options[0][0])
                stat_col = next((i+1 for i, cell in enumerate(fields) if level_input in list(cell.iter("select"))), -1)
                if not 0 <= stat_col < len(fields):
                    continue
                stat = re.match(r"\s*(\d+)", clean(" ".join(fields[stat_col].itertext())))
                found = [RATE.fullmatch(clean(fields[i].text_content())) for i, _ in maps]
                if not stat or not all(found):
                    continue
                rates = [float(rate[1].replace(",", ".")) for rate in found]
                if all(0 <= rate <= 100 for rate in rates):
                    baseline.append({
                        "name": name, "url": url, "level": level, "stats": int(stat[1]),
                        "minLevel": min(v for v, _ in options), "maxLevel": max(v for v, _ in options),
                        "rates": {m["name"]: rate for (_, m), rate in zip(maps, rates)},
                    })
            if baseline and len({key(row["name"]) for row in baseline}) == len(baseline):
                return {"maps": [m for _, m in maps], "baseline": baseline}
    raise ValueError("Could not read the Expedition map and survival table")


def stat_images(node):
    return [img for img in node.iter("img") if img.get("alt", "").strip().lower() in STATS]


def stat_group(node):
    values = {}
    for img in stat_images(node):
        stat = img.get("alt").strip().lower()
        if stat in values:
            return {}
        cell = img.getparent()
        while cell is not None and len(stat_images(cell)) == 1:
            value = next((part for part in tokens(cell) if DIGITS.fullmatch(part)), None)
            if value is not None:
                values[stat] = int(value)
                break
            if cell is node:
                break
            cell = cell.getparent()
    if len(values) == 3:
        return {**values, "sum": sum(values.values())}
    return {}


def named_card(node, known_names):
    for label in [clean(el.text_content()) for el in node.iter() if el.tag in HEADING] + tokens(node):
        if key(label) in known_names:
            return known_names[key(label)]
    for element in node.iter():
        if element.tag not in HEADING:
            continue
        label = clean(element.text_content())
        if usable_name(label):
            return label
    for label in tokens(node):
        if usable_name(label):
            return label
    return ""


def usable_name(label):
    return (
        2 < len(label) <= 55 and bool(re.search("[a-zA-Z]", label))
        and label.lower() not in IGNORE and not GEN.search(label)
        and not re.match(r"^(?:[IVX]+|Gen\s+\d+|Lv\.?\s*\d+|No ultimate|View details)$", label, re.I)
        and not re.search(r"[%]|\d\s*/\s*\d", label)
    )


def parse_crypto(source, names):
    root = html.fromstring(source)
    data = {}
    for img in stat_images(root):
        if img.get("alt", "").strip().lower() != "health":
            continue
        for node in img.iterancestors():
            stats = stat_group(node)
            group = stat_images(node)
            if len(group) > 3:
                break
            if not stats:
                continue
            name = named_card(node, names)
            if not name:
                continue
            abilities = [clean(el.get("alt", "")) for el in node.iter("img")
                         if el not in group and "%" in el.get("alt", "")]
            data[key(name)] = {"name": name, "base_stats": stats, "sourceAbilities": list(dict.fromkeys(abilities))}
            break
    if not data:
        raise ValueError("Could not read any CryptoGameTools hamster cards")
    return data


def parse_minar_hamster(source, name):
    root = html.fromstring(source)
    match = next((el for el in root.iter("h1", "h2", "h3")
                  if key(clean(el.text_content())) == key(name)), None)
    if match is None:
        raise ValueError(f"Missing hamster heading: {name}")
    scan = list(root.iter())
    start = scan.index(match)
    group = []
    for node in scan[start+1:]:
        if clean(node.text or "").lower() == "hamster list":
            break
        group.append(node)
    generation, abilities, values = None, [], {}
    for node in group:
        if generation is None:
            gen = GEN.search(clean(node.text or ""))
            if gen:
                generation = int(gen[1])
        if node.tag == "img":
            alt = clean(node.get("alt", ""))
            if alt.lower() not in STATS and "%" in alt:
                abilities.append(alt)
            if alt.lower() in STATS and alt.lower() not in values:
                parent = node.getparent()
                while parent is not None and len(stat_images(parent)) == 1:
                    point = next((part for part in tokens(parent) if DIGITS.fullmatch(part)), None)
                    if point is not None:
                        values[alt.lower()] = int(point)
                        break
                    parent = parent.getparent()
    if len(values) != 3:
        raise ValueError(f"Missing stats: {name}")
    return {"name": name, "generation": generation,
            "base_stats": {**values, "sum": sum(values.values())},
            "sourceAbilities": list(dict.fromkeys(abilities))}


def previous_data(directory, published, filename, valid):
    local = directory / filename
    if published:
        try:
            snapshot = json.loads(fetch_html(urljoin(published.rstrip("/") + "/", filename)))
            if valid(snapshot):
                return snapshot
        except (OSError, ValueError):
            pass
    snapshot = json.loads(local.read_text(encoding="utf-8"))
    if not valid(snapshot):
        raise ValueError(f"Invalid initial data: {local}")
    return snapshot


def valid_catalog(value):
    return isinstance(value, dict) and bool(value.get("hamsters")) and isinstance(value.get("sets"), list)


def valid_expeditions(value):
    return isinstance(value, dict) and bool(value.get("maps")) and isinstance(value.get("baseline"), list)


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def merge_hamsters(catalog, details, reference):
    updated = {key(item["name"]): item for item in catalog["hamsters"]}
    for name, detail in details.items():
        stats = detail["base_stats"]
        sample = reference.get(name)
        # A known starting-level total is a check against grabbing the wrong card.
        if sample and sample["level"] == sample["minLevel"] and stats["sum"] != sample["stats"]:
            print(f"::warning::Chỉ số nguồn chưa khớp cho {detail['name']}")
            continue
        if name not in updated:
            updated[name] = {"id": "live_" + name, "name": detail["name"],
                             "generation": detail.get("generation"), "abilities": [], "ultimate": None}
        record = updated[name]
        record["base_stats"] = stats
        if record.get("record_status") == "live_total_only":
            record["record_status"] = "live"
        if record.get("generation") is None and detail.get("generation"):
            record["generation"] = detail["generation"]
        if detail.get("sourceAbilities"):
            record["sourceAbilities"] = detail["sourceAbilities"]
    for name, sample in reference.items():
        if name not in updated and sample["level"] == sample["minLevel"]:
            updated[name] = {"id": "live_" + name, "name": sample["name"], "generation": None,
                             "base_stats": {"sum": sample["stats"]}, "abilities": [],
                             "ultimate": None, "record_status": "live_total_only"}
    catalog["hamsters"] = list(updated.values())
    return catalog


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("site", type=Path)
    cli.add_argument("--published", default="")
    args = cli.parse_args()
    location = args.site
    catalog = previous_data(location, args.published, "hamsters.json", valid_catalog)
    expeditions = previous_data(location, args.published, "expeditions.json", valid_expeditions)
    try:
        expeditions = parse_expeditions(fetch_html(EXPEDITIONS))
    except (OSError, ValueError, etree.LxmlError) as error:
        print(f"::warning::Expeditions: {error}. Keeping the preceding snapshot.")

    reference = {key(row["name"]): row for row in expeditions["baseline"]}
    names = {name: row["name"] for name, row in reference.items()}
    known = {key(item["name"]): item for item in catalog["hamsters"]}
    names.update({name: item["name"] for name, item in known.items()})
    try:
        details = parse_crypto(fetch_html(CRYPTO), names)
    except (OSError, ValueError, etree.LxmlError) as error:
        print(f"::warning::CryptoGameTools: {error}. Using Minar y Ganar or the preceding snapshot.")
        details = {}

    # Fetch only new/mismatching detail cards, not the entire roster on each run.
    checks = [name for name, row in reference.items() if name not in known or known[name].get("record_status") == "live_total_only" or
              (row["level"] == row["minLevel"] and row["stats"] != (known[name].get("base_stats") or {}).get("sum"))]
    for name in checks[:10]:
        sample = reference[name]
        if not sample.get("url"):
            continue
        if (name in details and details[name]["base_stats"]["sum"] == sample["stats"] and
                name in known and known[name].get("generation") is not None):
            continue
        try:
            details[name] = parse_minar_hamster(fetch_html(sample["url"]), sample["name"])
        except (OSError, ValueError, etree.LxmlError) as error:
            print(f"::warning::Hamster {sample['name']}: {error}.")
    write_json(location / "hamsters.json", merge_hamsters(catalog, details, reference))
    write_json(location / "expeditions.json", expeditions)


if __name__ == "__main__":
    main()
