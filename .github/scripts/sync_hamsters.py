"""Refresh the hamster catalog and the public Expedition table for GitHub Pages."""
import argparse
import json
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

from lxml import etree, html

from sync_events import fetch_html
CRYPTO = "https://cryptogametools.com/hamsters/"
MINAR = "https://minaryganar.com"
EXPEDITIONS = MINAR + "/rollercoin/hamsters/expeditions?lang=vi"
MINAR_CATALOG = MINAR + "/rollercoin/hamsters?lang=vi"
STATS = {"health": "health", "strength": "strength", "luck": "luck"}
DIGITS = re.compile(r"^\d{1,3}$")
MAP = re.compile(
    r"^(.+?)\s*(?:Duration|Thời lượng|Thời gian)\s*:?\s*(\d+(?:[.,]\d+)?)\s*(?:hours?|hrs?|h|giờ)\s*"
    r"(?:Difficulty|Độ khó)\s*:?\s*(\d+)\s*"
    r"(?:Reward value|Giá trị phần thưởng)\s*:?\s*(\d+)\s*"
    r"(?:Reward amount|Số lượng phần thưởng)\s*:?\s*(\d+)\s*$", re.I,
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
        url = urlsplit(urljoin(MINAR + "/rollercoin/hamsters/expeditions", a.get("href", "")))
        if url.scheme == "https" and url.netloc in {"minaryganar.com", "www.minaryganar.com"} and url.path.rstrip("/") == "/rollercoin/hamsters":
            hamster = parse_qs(url.query).get("hamster")
            if hamster:
                name = clean(a.text_content()) or clean(a.get("aria-label", "") or a.get("title", ""))
                query = urlencode({"hamster": hamster[0], "lang": "vi"})
                return name, urlunsplit(("https", "minaryganar.com", url.path.rstrip("/"), query, ""))
    return "", ""


def display_text(cell):
    parts = cell.xpath(".//text()[not(ancestor::script or ancestor::style or ancestor::svg or ancestor::select or ancestor::*[@aria-hidden='true' or @hidden])]")
    return clean(" ".join(parts))


def column_cells(row):
    cells = []
    for cell in row.iterchildren("th", "td"):
        span = cell.get("colspan", "1")
        cells.extend([cell] + [None] * (int(span) - 1 if span.isdecimal() and 1 <= int(span) <= 100 else 0))
    return cells


def level_value(value):
    match = re.fullmatch(r"(?:level\s*|lv\.?\s*|cấp\s*)?(\d+)", clean(value), re.I)
    return int(match[1]) if match and 1 <= int(match[1]) <= 200 else None


def read_levels(cell):
    if cell is None:
        return None
    select = next(cell.iter("select"), None)
    if select is None:
        return None
    options = []
    for opt in select.iter("option"):
        value = level_value(opt.get("value", "")) or level_value(opt.text_content())
        if value is not None and "disabled" not in opt.attrib:
            options.append((value, "selected" in opt.attrib))
    if not options:
        return None
    return (next((v for v, selected in options if selected), options[0][0]),
            min(v for v, _ in options), max(v for v, _ in options))


def read_combobox_level(cell):
    if cell is None:
        return None
    controls = cell.xpath(".//*[@role='combobox']")
    if len(controls) != 1:
        return None
    control = controls[0]
    return level_value(control.get("aria-valuenow", "")) or level_value(display_text(control))


def known_level_bounds(row, level):
    if row and row.get("levelBoundsKnown", True):
        lo, hi = row.get("minLevel"), row.get("maxLevel")
        if type(lo) is int and type(hi) is int and 1 <= lo <= level <= hi <= 200:
            return lo, hi
    return None


def is_base_sample(sample):
    return bool(sample and sample.get("levelBoundsKnown", True)
                and sample["level"] == sample["minLevel"])


def read_rate(cell):
    if cell is None:
        return None
    for label in (display_text(cell), cell.get("aria-label", ""), cell.get("title", "")):
        match = RATE.fullmatch(clean(label))
        if match:
            rate = float(match[1].replace(",", "."))
            return rate if 0 <= rate <= 100 else None
    return None


def log_expedition_row(name, fields, stat_index, maps):
    """Log one public sample row, not the page or request headers."""
    print("EXP-DIAG row " + json.dumps({
        "name": name, "columns": len(fields), "stats_column": stat_index,
        "map_columns": [index for index, _ in maps],
    }, ensure_ascii=True))
    for i, cell in enumerate(fields[:20]):
        if cell is None:
            print(f"EXP-DIAG cell {i}: colspan")
            continue
        native = read_levels(cell)
        custom = read_combobox_level(cell)
        text = display_text(cell)[:180]
        controls = [
            {"tag": el.tag, "role": el.get("role"), "type": el.get("type"),
             "value": (el.get("aria-valuenow") or el.get("value") or "")[:40],
             "text": clean(el.text_content())[:100]}
            for el in cell.xpath(".//select | .//button | .//input | .//*[@role='combobox']")[:8]
        ]
        print(f"EXP-DIAG cell {i}: " + json.dumps({
            "text": text, "native_level": native, "combo_level": custom,
            "rate": read_rate(cell), "controls": controls,
            "tokens": [x[:60] for x in tokens(cell)[:8]],
        }, ensure_ascii=True))


def parse_expeditions(source, previous=None):
    root = html.fromstring(source)
    tables = list(root.iter("table"))
    best = (0, 0, 0)
    diagnostic_pending = os.environ.get("GITHUB_ACTIONS") == "true"
    old_baseline = (previous or {}).get("baseline", [])
    old_by_name = {key(row["name"]): row for row in old_baseline
                   if isinstance(row, dict) and isinstance(row.get("name"), str)}
    for table in tables:
        rows = [r for r in table.iter("tr") if next(r.iterancestors("table"), None) is table]
        for n, row in enumerate(rows):
            headers = column_cells(row)
            maps = []
            for i, cell in enumerate(headers):
                if cell is None:
                    continue
                match = MAP.fullmatch(display_text(cell)) or MAP.fullmatch(clean(cell.text_content()))
                if match:
                    name, hours, difficulty, value, amount = match.groups()
                    maps.append((i, {
                        "name": clean(name), "hours": float(hours.replace(",", ".")),
                        "difficulty": int(difficulty), "rewardValue": int(value), "rewardAmount": int(amount),
                    }))
            best = max(best, (len(maps), 0, 0))
            if len(maps) < 2 or len({key(m["name"]) for _, m in maps}) != len(maps):
                continue
            # A partially recognized header must not silently lose a map.
            if any(cell is not None and i not in {ix for ix, _ in maps}
                   for i, cell in enumerate(headers[maps[0][0]:], maps[0][0])):
                continue
            before_maps = headers[:maps[0][0]]
            stat_index = next((i for i, cell in enumerate(before_maps) if cell is not None and
                               key(display_text(cell)) in {"totalstats", "tongchiso", "totalstatistics"}), None)
            if stat_index is not None and maps[0][0] != stat_index + 1:
                continue
            baseline, candidates = [], 0
            for entry in rows[n+1:]:
                name, url = hamster_link(entry)
                if not url:
                    continue
                candidates += 1
                fields = column_cells(entry)
                if diagnostic_pending:
                    log_expedition_row(name, fields, stat_index, maps)
                    diagnostic_pending = False
                if not name or len(fields) <= maps[-1][0]:
                    continue
                level_info = [(i, read_levels(cell)) for i, cell in enumerate(fields[:maps[0][0]])]
                level_info = [(i, v) for i, v in level_info if v is not None]
                bounds_known = True
                if len(level_info) == 1:
                    level_col, (level, min_level, max_level) = level_info[0]
                elif not level_info and stat_index is not None and stat_index > 0:
                    # The public page exposes the selected level in a custom control.
                    # Its list of options is not part of the initial HTML.
                    level_col = stat_index - 1
                    level = read_combobox_level(fields[level_col])
                    if level is None:
                        continue
                    bounds = known_level_bounds(old_by_name.get(key(name)), level)
                    bounds_known = bounds is not None
                    min_level, max_level = bounds if bounds_known else (level, level)
                else:
                    continue
                idx = stat_index if stat_index is not None else level_col + 1
                if idx >= maps[0][0] or fields[idx] is None:
                    continue
                stat = re.match(r"^(\d+)(?=\D|$)", display_text(fields[idx]))
                rates = [read_rate(fields[i]) for i, _ in maps]
                if not stat or any(rate is None for rate in rates):
                    continue
                baseline.append({
                    "name": name, "url": url, "level": level, "stats": int(stat[1]),
                    "minLevel": min_level, "maxLevel": max_level,
                    **({} if bounds_known else {"levelBoundsKnown": False}),
                    "rates": {m["name"]: rate for (_, m), rate in zip(maps, rates)},
                })
            best = max(best, (len(maps), len(baseline), candidates))
            old_count = len((previous or {}).get("maps", []))
            old_rows = len(old_baseline)
            if (baseline and len(baseline) == candidates
                    and len(maps) >= old_count and len(baseline) >= old_rows
                    and len({key(row["name"]) for row in baseline}) == len(baseline)):
                return {"maps": [m for _, m in maps], "baseline": baseline}
    maps, usable, candidates = best
    raise ValueError(f"Could not read the Expedition table (tables={len(tables)}, maps={maps}, rows={usable}/{candidates}; previous={len((previous or {}).get('baseline', []))} rows)")


def image_stat(img):
    for field in ("alt", "aria-label", "title"):
        label = clean(img.get(field, "")).casefold()
        match = re.match(r"^(health|strength|luck)(?=$|[\s:])", label)
        if match:
            return match[1]
    return None


def stat_images(node):
    return [img for img in node.iter("img") if image_stat(img)]


def stat_group(node):
    values = {}
    for img in stat_images(node):
        stat = image_stat(img)
        if stat in values:
            return {}
        cell = img.getparent()
        while cell is not None and len(stat_images(cell)) == 1:
            parts = {int(part) for part in tokens(cell) if DIGITS.fullmatch(part)}
            displayed = clean(" ".join(cell.itertext()))
            match = re.fullmatch(rf"{stat}\s*:?\s*(\d{{1,3}})", displayed, re.I)
            if match:
                parts.add(int(match[1]))
            if not parts:
                for attr in ("alt", "aria-label", "title"):
                    label = clean(img.get(attr, ""))
                    match = re.fullmatch(rf"{stat}\s*:?\s*(\d{{1,3}})", label, re.I)
                    if match:
                        parts.add(int(match[1]))
            if len(parts) == 1:
                values[stat] = parts.pop()
                break
            if len(parts) > 1 or cell is node:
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

def parse_minar_catalog(source, names):
    # The public overview includes all base-stat cards, not just new names.
    return parse_stat_cards(source, names, require_known=True)


def parse_stat_cards(source, names, require_known=False):
    root = html.fromstring(source)
    data, ambiguous = {}, set()
    for img in stat_images(root):
        if image_stat(img) != "health":
            continue
        for node in img.iterancestors():
            if node.tag in {"html", "body", "main"}:
                break
            group = stat_images(node)
            if len(group) > 3:
                break
            if len(group) != 3 or not (stats := stat_group(node)):
                continue
            if require_known:
                labels = [clean(el.text_content()) for el in node.iter() if el.tag in HEADING] + tokens(node)
                matches = {key(label) for label in labels if key(label) in names}
                if len(matches) != 1:
                    continue
                name = names[next(iter(matches))]
            else:
                name = named_card(node, names)
            if not name:
                continue
            abilities = [clean(el.get("alt", "")) for el in node.iter("img")
                         if el not in group and "%" in el.get("alt", "")]
            identity = key(name)
            if identity in data and data[identity]["base_stats"] != stats:
                ambiguous.add(identity)
            data[identity] = {"name": name, "base_stats": stats, "sourceAbilities": list(dict.fromkeys(abilities))}
            break
    for identity in ambiguous:
        data.pop(identity, None)
    if not data:
        labels = len(stat_images(root))
        raise ValueError(f"Could not read hamster cards (recognized stat icons={labels})")
    return data


def parse_crypto(source, names):
    return parse_stat_cards(source, names)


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
        if is_base_sample(sample) and stats["sum"] != sample["stats"]:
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
        if name not in updated and is_base_sample(sample):
            updated[name] = {"id": "live_" + name, "name": sample["name"], "generation": None,
                             "base_stats": {"sum": sample["stats"]}, "abilities": [],
                             "ultimate": None, "record_status": "live_total_only"}
    catalog["hamsters"] = list(updated.values())
    return catalog

def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("site", type=Path)
    cli.add_argument("--published", default="")
    cli.add_argument("--check-only", action="store_true", help="Check live sources without writing JSON")
    args = cli.parse_args()
    location = args.site
    catalog = previous_data(location, args.published, "hamsters.json", valid_catalog)
    expeditions = previous_data(location, args.published, "expeditions.json", valid_expeditions)
    expedition_live = False
    failures = []
    for lang in ("vi", "en"):
        try:
            url = EXPEDITIONS if lang == "vi" else EXPEDITIONS.replace("lang=vi", "lang=en")
            if os.environ.get("GITHUB_ACTIONS") == "true":
                print(f"EXP-DIAG source [{lang}]")
            expeditions = parse_expeditions(fetch_html(url), previous=expeditions)
            expedition_live = True
            print(f"Expeditions live [{lang}]: {len(expeditions['maps'])} maps, {len(expeditions['baseline'])} rows")
            break
        except (OSError, ValueError, etree.LxmlError) as error:
            failures.append(f"{lang}: {error}")
    if not expedition_live:
        print("::warning::Expeditions: " + "; ".join(failures) + ". Keeping the preceding snapshot.")
    reference = {key(row["name"]): row for row in expeditions["baseline"]}
    names = {name: row["name"] for name, row in reference.items()}
    known = {key(item["name"]): item for item in catalog["hamsters"]}
    names.update({name: item["name"] for name, item in known.items()})
    try:
        details = parse_crypto(fetch_html(CRYPTO), names)
        print(f"CryptoGameTools live: {len(details)} cards")
    except (OSError, ValueError, etree.LxmlError) as error:
        print(f"::warning::CryptoGameTools: {error}. Using Minar y Ganar or the preceding snapshot.")
        details = {}
    if set(names) - set(details):
        try:
            from_minar = parse_minar_catalog(fetch_html(MINAR_CATALOG), names)
            for name, detail in from_minar.items():
                sample = reference.get(name)
                existing = details.get(name)
                # Prefer the source whose total matches the same starting level.
                if existing is None or (expedition_live and is_base_sample(sample)
                                        and existing["base_stats"]["sum"] != sample["stats"]
                                        and detail["base_stats"]["sum"] == sample["stats"]):
                    details[name] = detail
            print(f"Minar y Ganar live: {len(from_minar)} cards")
        except (OSError, ValueError, etree.LxmlError) as error:
            print(f"::warning::Minar y Ganar catalog: {error}. Missing cards keep their saved values.")
    # An older Expedition snapshot must not veto freshly fetched basic stats.
    verified_reference = reference if expedition_live else {}
    # Fetch only new/mismatching detail cards, not the entire roster on each run.
    checks = [name for name, row in reference.items() if name not in known or known[name].get("record_status") == "live_total_only" or
              (is_base_sample(row) and row["stats"] != (known[name].get("base_stats") or {}).get("sum"))]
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
    accepted = sum(
        1 for name, detail in details.items()
        if not is_base_sample(sample := verified_reference.get(name))
        or detail["base_stats"]["sum"] == sample["stats"]
    )
    print(f"Hamsters live: {accepted} usable cards / {len(names)} known names")
    if args.check_only:
        if not expedition_live or not accepted:
            cli.exit(1, "Live verification failed; no JSON was written.\n")
        return
    write_json(location / "hamsters.json", merge_hamsters(catalog, details, verified_reference))
    write_json(location / "expeditions.json", expeditions)

if __name__ == "__main__":
    main()
