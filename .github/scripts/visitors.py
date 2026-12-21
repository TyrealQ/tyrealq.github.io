import csv
import json
import math
import os
from pathlib import Path

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import (
    DateRange,
    Dimension,
    Filter,
    FilterExpression,
    Metric,
    OrderBy,
    RunReportRequest,
)

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "_data" / "visitors.json"
WORLD = ROOT / "_data" / "world_map.json"
NAV = ROOT / "_data" / "navigation.yml"
PLACES = Path(__file__).with_name("places.csv")
HOST = "tyrealq.github.io"
LEVELS = 5
MIN_PEOPLE = 5
CHILDREN = 8
PARENTS = {"publication": "/publications/", "talks": "/talks/", "portfolio": "/portfolio/"}


def report(client, property_id, dimensions, *metrics):
    request = RunReportRequest(
        property=f"properties/{property_id}",
        dimensions=[Dimension(name=d) for d in dimensions],
        metrics=[Metric(name=m) for m in metrics],
        date_ranges=[DateRange(start_date="2015-08-14", end_date="today")],
        dimension_filter=FilterExpression(
            filter=Filter(field_name="hostName", string_filter=Filter.StringFilter(value=HOST))
        ),
        order_bys=[OrderBy(metric=OrderBy.MetricOrderBy(metric_name=metrics[0]), desc=True)],
        limit=2000,
    )
    for row in client.run_report(request).rows:
        values = [int(v.value) for v in row.metric_values]
        yield [v.value for v in row.dimension_values], values[0] if len(values) == 1 else values


def ranked(items, key):
    items.sort(key=lambda r: r[key], reverse=True)
    top = items[0][key] if items else 1
    for r in items:
        r["bar"] = round(100 * r[key] / top, 1)
        r["display"] = f"{r[key]:,}"
    return items


def countries(rows, world, by_country):
    shapes = {c["code"] for c in world["countries"]}
    out = [
        {"code": code.upper(), "name": name, "visits": n}
        for (code, name), n in rows
        if len(code) == 2 and code.isalpha() and n > 0
    ]
    for r in out:
        places = by_country.get(r["code"], [])
        if r["code"] not in shapes and places:
            best = max(places, key=lambda p: int(p["pop"]))
            r["x"], r["y"] = project(float(best["lon"]), float(best["lat"]), world)
    ranked(out, "visits")
    span = math.log(out[0]["visits"]) if out and out[0]["visits"] > 1 else 1
    for r in out:
        level = math.ceil(LEVELS * math.log(r["visits"]) / span) if r["visits"] > 1 else 1
        r["level"] = min(LEVELS, max(1, level))
    return out


def gazetteer():
    index, by_country = {}, {}
    with PLACES.open(encoding="utf-8") as fh:
        for p in csv.DictReader(fh):
            by_country.setdefault(p["country"], []).append(p)
            for name in {p["name"].lower(), p["ascii"].lower()}:
                index.setdefault((name, p["country"]), []).append(p)
    return index, by_country


def lookup(city, code, index, by_country):
    options = index.get((city.lower(), code), [])
    if options:
        return options
    city = city.lower()
    return [
        p
        for p in by_country.get(code, [])
        for name in {p["name"].lower(), p["ascii"].lower()}
        if name.startswith(city + ",") or city.startswith(name + " ")
    ]


def project(lon, lat, world):
    a1, a2, a3, a4 = 1.340264, -0.081106, 0.000893, 0.003796
    m = math.sqrt(3) / 2
    lam, phi = math.radians(lon), math.radians(lat)
    l = math.asin(m * math.sin(phi))
    l2 = l * l
    l6 = l2 * l2 * l2
    x = lam * math.cos(l) / (m * (a1 + 3 * a2 * l2 + l6 * (7 * a3 + 9 * a4 * l2)))
    y = l * (a1 + a2 * l2 + l6 * (a3 + a4 * l2))
    tx, ty = world["translate"]
    return round(tx + world["scale"] * x, 1), round(ty - world["scale"] * y, 1)


def cities(rows, world, index, by_country):
    out = []
    for (city, region, code), (n, people) in rows:
        if city == "(not set)" or n < 1 or people < MIN_PEOPLE or len(code) != 2:
            continue
        place = {"name": city, "country": code.upper(), "visits": n}
        options = lookup(city, code.upper(), index, by_country)
        match = [p for p in options if p["region"].lower() == region.lower()] or options
        if match:
            best = max(match, key=lambda p: int(p["pop"]))
            place["x"], place["y"] = project(float(best["lon"]), float(best["lat"]), world)
        out.append(place)
    ranked(out, "visits")
    top = out[0]["visits"] if out else 1
    for r in out:
        r["r"] = round(2 + 7 * math.sqrt(r["visits"] / top), 1)
    return out


def menu():
    items, title = [("/", "Home")], None
    for line in NAV.read_text(encoding="utf-8").splitlines():
        key, _, value = line.strip().lstrip("- ").partition(":")
        value = value.strip().strip("\"'")
        if key == "title":
            title = value
        elif key == "url" and title:
            items.append((value, title))
            title = None
    return items


def pages(rows):
    merged = {}
    for (path, title), n in rows:
        parts = [part for part in path.split("?")[0].split("#")[0].split("/") if part]
        if "not found" in title.lower() or (parts and "." in parts[-1]):
            continue
        path = "/" if not parts else f"/{parts[0]}/" if len(parts) == 1 else "/" + "/".join(parts)
        title = title.rsplit(" - Dr. Q", 1)[0].strip() or path
        entry = merged.setdefault(path, {"path": path, "title": title, "views": 0, "best": 0, "depth": len(parts)})
        entry["views"] += n
        if n > entry["best"]:
            entry["title"], entry["best"] = title, n
    labels = dict(menu())
    sections = {r["path"]: r for r in merged.values() if r["path"] in labels}
    for path, r in sections.items():
        r["title"] = labels[path]
    for r in sorted(merged.values(), key=lambda r: r["views"], reverse=True):
        if r["depth"] < 2:
            continue
        head = r["path"].split("/")[1]
        parent = sections.get(PARENTS.get(head, f"/{head}/"))
        if parent is not None:
            parent.setdefault("children", []).append(r)
    order = list(labels)
    out = sorted(sections.values(), key=lambda r: order.index(r["path"]))
    for r in out:
        r["children"] = r.get("children", [])[:CHILDREN]
        for item in [r] + r["children"]:
            item["display"] = f"{item['views']:,}"
            for key in ("best", "depth"):
                item.pop(key, None)
    return out


def main():
    property_id = os.environ["GA4_PROPERTY_ID"]
    world = json.loads(WORLD.read_text(encoding="utf-8"))
    index, by_country = gazetteer()
    client = BetaAnalyticsDataClient()
    data = {
        "countries": countries(
            report(client, property_id, ["countryId", "country"], "engagedSessions"), world, by_country
        ),
        "cities": cities(
            report(client, property_id, ["city", "region", "countryId"], "engagedSessions", "activeUsers"),
            world,
            index,
            by_country,
        ),
        "pages": pages(report(client, property_id, ["pagePath", "pageTitle"], "screenPageViews")),
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print({k: len(v) for k, v in data.items()})


if __name__ == "__main__":
    main()
