"""Refresh Hamsters and Expeditions from the two public Rollercoin Calculator pages."""
import argparse
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from lxml import etree, html

CATALOG = "https://rollercoincalculator.app/en/hamsters"
EXPEDITIONS = CATALOG + "/expeditions"
MAP = re.compile(r"^(.+?)\s*Difficulty\s*([1-9]|10)\s*[·•|:\-]?\s*(\d+(?:\.\d+)?)\s*(?:hours?|hrs?|h)\b", re.I)
STAT = ("health", "strength", "luck")
ERRORS = (OSError, ValueError, etree.LxmlError)

def key(text):
    return re.sub("[^a-z0-9]", "", unicodedata.normalize("NFKD", text).lower())

def visible_text(node):
    return " ".join(" ".join(node.xpath(".//text()[not(ancestor::script or ancestor::style or ancestor::svg or ancestor::select or ancestor::template or ancestor::*[@hidden])]")).split())

def load_text(url, *, source=False):
    request = Request(url, headers={"User-Agent": "RollerCoin-VN-GitHubPages-Sync/2.0", "Accept": "text/html, application/json"})
    with urlopen(request, timeout=20) as response:
        if source and urlsplit(response.geturl()).netloc != urlsplit(url).netloc:
            raise ValueError(f"Unexpected host: {response.geturl()}")
        data = response.read(16_000_001)
        if len(data) > 16_000_000:
            raise ValueError(f"Response too large: {url}")
        return data.decode(response.headers.get_content_charset() or "utf-8")

def cells(row):
    return [cell for cell in row if cell.tag in ("td", "th")]

def percent(cell):
    for value in (visible_text(cell), cell.get("aria-label", ""), cell.get("title", "")):
        m = re.fullmatch(r"\s*(\d{1,3}(?:[.,]\d+)?)\s*%\s*", value)
        if m and 0 <= (n := float(m[1].replace(",", "."))) <= 100:
            return n
    return None

def map_info(label):
    match = MAP.match(label)
    if not match:
        return None
    name, difficulty, hours = match.groups()
    return {"name":name.strip(), "difficulty":int(difficulty), "hours":float(hours)}

def parse_table(page):
    root = html.fromstring(page)
    expected = {int(x) for x,y in re.findall(r"\b(\d+)\s*/\s*(\d+)\b",visible_text(root)) if x==y and int(x)>=10}
    map_cards = {}
    for card in root.xpath("//*[contains(concat(' ',normalize-space(@class),' '),' expedition-calc-map-card ')]"):
        label = visible_text(card)
        info = map_info(label)
        if info is not None and not re.search(r"\binactive\b", label, re.I):
            identity = key(info["name"])
            if identity in map_cards and map_cards[identity] != info:
                raise ValueError(f"Inconsistent map metadata: {info['name']}")
            map_cards[identity] = info
    for table in root.iter("table"):
        rows = [r for r in table.iter("tr") if next(r.iterancestors("table"),None) is table]
        for i, row in enumerate(rows):
            columns = cells(row)
            labels = [key(visible_text(c)) for c in columns[:3]]
            if labels != ["hamster","level","stats"]:
                continue
            maps = []
            for col in columns[3:]:
                label = visible_text(col)
                info = map_info(label) or map_cards.get(key(label))
                if not info or re.search(r"\binactive\b", label, re.I):
                    raise ValueError(f"Unrecognized or inactive Expedition map: {label[:120]}")
                maps.append(info)
            if len(maps)<2 or len({key(m["name"]) for m in maps})!=len(maps):
                raise ValueError("Missing or duplicate Expedition maps")
            results = {}
            for r in rows[i+1:]:
                c = cells(r)
                if not c or not any(cell.tag=="td" for cell in c):
                    continue
                if len(c)!=len(columns):
                    raise ValueError(f"Wrong number of cells: {visible_text(r)[:100]}")
                name = visible_text(c[0])
                # The public default view has a text name and an illustration in this cell.
                if not name:
                    name = next((img.get("alt","").strip() for img in c[0].iter("img") if img.get("alt","").strip()),"")
                stat = re.match(r"^\s*(\d{1,4})(?=\D|$)",visible_text(c[2]))
                rate = [percent(cell) for cell in c[3:]]
                if not key(name) or not stat or any(p is None for p in rate) or key(name) in results:
                    raise ValueError(f"Missing or duplicate Expedition data: {name!r}")
                controls = c[1].xpath(".//input[contains(translate(@aria-label,'LEVEL','level'),'level')]")
                if not controls:
                    controls = [el for el in c[1].xpath(".//input[not(@type='checkbox') and not(@type='hidden')]")
                                if el.get("min", "1").isdigit() and int(el.get("min", "1")) <= 100][:1]
                if len(controls)>1:
                    raise ValueError(f"Multiple level controls for {name}")
                fallback_first = 50 if key(name) in {"gfeast","cuscuz"} else 1
                fields = (controls[0].get("min",""), controls[0].get("max",""), controls[0].get("value","")) if controls else ("","","")
                low, high, level = tuple(int(n) if n.isdecimal() and 1<=int(n)<=200 else None for n in fields)
                results[key(name)] = (name,int(stat[1]),low or fallback_first,high or 100,level,
                                      {m["name"]:p for m,p in zip(maps,rate)})
            if results and (not expected or len(results) in expected):
                return maps, results
            raise ValueError(f"Incomplete Expedition table: {len(results)} rows, expected {sorted(expected)}")
    raise ValueError("Expedition table with Hamster / Level / Stats not found")

def stat_icon(element):
    return key(element.get("alt","")) if element.tag=="img" else ""

def parse_catalog(page, names):
    root = html.fromstring(page)
    details = {}
    for img in root.iter("img", "span"):
        if img.tag == "span" and img.get("role") != "img":
            continue
        label = (img.get("alt") or img.get("aria-label") or "").strip()
        slug = key(label)
        if slug not in names:
            continue
        for card in img.iterancestors():
            images = [node for node in card.iter("img") if stat_icon(node) in STAT]
            if len(images)>3:
                break
            if len(images)!=3 or {stat_icon(node) for node in images}!=set(STAT):
                continue
            if {key(node.get("alt") or node.get("aria-label") or "") for node in card.iter("img", "span")} & names != {slug}:
                continue
            gen = re.search(r"\b(\d+)\.?\s+Generation\b", visible_text(card), re.I)
            if not gen:
                continue
            stats = {}
            for icon in images:
                stat = stat_icon(icon)
                for parent in icon.iterancestors():
                    if parent is card or sum(stat_icon(node) in STAT for node in parent.iter("img"))>1:
                        break
                    n = re.match(rf"^(?:{stat}\s*:?[ ]*)?(\d{{1,3}})(?!\d)",visible_text(parent),re.I)
                    if n:
                        stats[stat] = int(n[1])
                        break
            if len(stats)!=3:
                continue
            detail = {"name":label,"generation":int(gen[1]),"base_stats":{**stats,"sum":sum(stats.values())}}
            if slug in details and detail["base_stats"] != details[slug]["base_stats"]:
                raise ValueError(f"Conflicting base stats for {label}")
            details[slug] = detail
            break
    if names != set(details):
        raise ValueError("Missing catalog cards: " + ", ".join(sorted(names-set(details))))
    return details

def produce(catalog_page, expedition_page, previous):
    maps, rows = parse_table(expedition_page)
    details = parse_catalog(catalog_page, set(rows))
    if len(details)<30:
        raise ValueError(f"Unexpectedly small catalog: {len(details)}")
    baseline = []
    for slug,(name,total,initial,maximum,display_level,rates) in rows.items():
        # The source documents one extra total point per level, and starts GFeast at 50.
        derived_level = initial + total - details[slug]["base_stats"]["sum"]
        if not initial<=derived_level<=maximum or (display_level is not None and display_level!=derived_level):
            raise ValueError(f"Source level and base stats don't agree for {name}")
        baseline.append({"name":name,"url":CATALOG,"level":derived_level,"minLevel":initial,
                         "maxLevel":maximum,"stats":total,"rates":rates})
    owned = {key(h["name"]):dict(h) for h in previous["hamsters"]}
    for slug, detail in details.items():
        record = owned.setdefault(slug,{"id":"live_"+slug,"abilities":[],"ultimate":None})
        record.update(detail)
        if record.get("record_status") == "live_total_only":
            record["record_status"] = "live"
    # Retain existing stable IDs, skills, sets, and historical owned records.
    return ({**previous,"hamsters":list(owned.values()),"baseStatsSource":CATALOG},
            {"source":EXPEDITIONS,"calculation":"rollercoin-calculator-winter-v1","maps":maps,"baseline":baseline})

def snapshot(site, published, filename):
    local = json.loads((site/filename).read_text(encoding="utf-8"))
    if published:
        try:
            data = json.loads(load_text(urljoin(published.rstrip("/")+"/", filename)))
            if filename=="hamsters.json" and data.get("hamsters") and isinstance(data.get("sets"),list):
                return data
            if filename=="expeditions.json" and data.get("calculation")=="rollercoin-calculator-winter-v1" and data.get("maps") and data.get("baseline"):
                return data
        except (*ERRORS, AttributeError):
            pass
    return local

def write_pair(site, catalog, expeditions):
    writes = []
    for filename, payload in (("hamsters.json",catalog),("expeditions.json",expeditions)):
        path = site/filename
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        writes.append((temporary,path))
    for temporary,path in writes:
        temporary.replace(path)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("site",type=Path)
    parser.add_argument("--published",default="")
    parser.add_argument("--check-only",action="store_true")
    parser.add_argument("--catalog-html",type=Path)
    parser.add_argument("--expeditions-html",type=Path)
    args=parser.parse_args()
    if bool(args.catalog_html)!=bool(args.expeditions_html):
        parser.error("Provide both HTML fixtures or neither.")
    previous=snapshot(args.site,args.published,"hamsters.json")
    try:
        pages = [p.read_text(encoding="utf-8") if p else load_text(u,source=True) for p,u in
                 ((args.catalog_html,CATALOG),(args.expeditions_html,EXPEDITIONS))]
        catalog,expeditions=produce(*pages,previous)
        print(f"Rollercoin Calculator: {len(expeditions['baseline'])} Hamsters, {len(expeditions['maps'])} Expedition maps")
    except ERRORS as error:
        if args.check_only:
            parser.exit(1, f"Source verification failed: {error}\n")
        print(f"::warning::Rollercoin Calculator: {error}. Keeping previous data; no alternate source used.")
        fallback=snapshot(args.site,args.published,"expeditions.json")
        if fallback.get("source")==EXPEDITIONS and previous.get("baseStatsSource")==CATALOG:
            write_pair(args.site,previous,fallback)
        return
    if not args.check_only:
        write_pair(args.site,catalog,expeditions)

if __name__=="__main__":
    main()
