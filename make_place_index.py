#!/usr/bin/env python3
"""OpenStreetMap から、検索に使う目印の一覧 places.tsv を作る。

使い方: make_place_index.py 目印だけに絞った.osm.pbf 行政区域だけの.osm.pbf
(絞り込みとダウンロードは .github/workflows/update.yml を参照)

1 行に 1 か所、タブ区切りで次を並べる。
  検索用の名前(「|」区切り) 名前 地名 種類 緯度 経度 知名度 東西の半分 南北の半分 高さ 階数 輪郭
種類は M=山、B=光の柱(公園や湖は輪郭も)、S=駅、T=建物や敷地。輪郭は中心からの東・北(m)を「,」と「;」で並べる。
"""
import collections
import math
import pathlib
import re
import sys
import unicodedata

import osmium
import shapely
from shapely.geometry import Point, Polygon

OUTPUT = pathlib.Path("places.tsv")
METERS_PER_DEGREE = 111_000
SAME_PLACE_M = 500
OTHER_NAMES = ("alt_name", "short_name", "official_name", "old_name", "loc_name", "name:ja",
               "name:ja-Hira", "name:ja-Hrkt", "name:ja_kana", "name:ja-Kana", "name:en")

TOURISM = {"attraction", "museum", "theme_park", "zoo", "aquarium"}
AMENITY = {"place_of_worship", "hospital", "university", "college", "school", "townhall", "theatre",
           "conference_centre", "exhibition_centre", "events_venue", "library", "courthouse"}


def number(text):
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*m?\s*", text or "")
    return float(match[1]) if match else 0


def kind_of(tags):
    """目印にする種類。目印にしないものは None。"""
    known = "wikidata" in tags or "wikipedia" in tags
    natural = tags.get("natural")
    if natural in ("peak", "volcano", "hill"):
        return "M"
    if tags.get("railway") in ("station", "halt"):
        return "S"
    if natural in ("cape", "cave_entrance") or tags.get("waterway") == "waterfall":
        return "B"
    if known and natural in ("water", "beach", "bay") or tags.get("leisure") in ("park", "garden"):
        return "B"
    # 銅像や記念碑は、近くの建物と取り違えないように、その場所だけを示す。
    if (known and (tags.get("tourism") == "artwork" or tags.get("historic") in ("memorial", "monument"))
            and "building" not in tags and not number(tags.get("height"))):
        return "B"
    if tags.get("aeroway") == "aerodrome":
        return "B"
    if (tags.get("tourism") in TOURISM or tags.get("amenity") in AMENITY
            or tags.get("historic") == "castle" or known and "historic" in tags
            or tags.get("man_made") in ("tower", "lighthouse", "chimney", "observatory")
            or tags.get("shop") in ("mall", "department_store")
            or tags.get("leisure") == "stadium" or tags.get("office") == "government"):
        return "T"
    tall = number(tags.get("height")) >= 45 or number(tags.get("building:levels")) >= 12
    return "T" if "building" in tags and (known or tall) else None


# 古い字体と新しい字体のどちらで打っても見つかるようにする。
SAME_KANJI = str.maketrans("廣澤濱邊邉齋眞瀧嶋鹽壽圓靈觀藏德國學寶嶽櫻龍惠應ヶヵ", "広沢浜辺辺斎真滝島塩寿円霊観蔵徳国学宝岳桜竜恵応ケカ")


def search_key(name):
    """アプリの normalize() と同じ規則。変えるときは両方を変えること。"""
    text = unicodedata.normalize("NFKC", name).lower().translate(SAME_KANJI)
    text = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヴ" else c for c in text)
    return "".join(c for c in text if not c.isspace() and c not in "|・-‐–—ー,.'’()")


def clean(text):
    return re.sub(r"\s+", " ", text).strip()


Place = collections.namedtuple(
    "Place", "keys name kind lat lon fame half_east half_north height levels outline")


def outline_of(ring, lat, lon, tolerance=1, max_points=40, max_tolerance=1):
    """中心からの m で表した輪郭。角が多すぎれば、[max_tolerance] m のずれまで許して減らす。"""
    kx = METERS_PER_DEGREE * math.cos(math.radians(lat))
    shape = Polygon([((x - lon) * kx, (y - lat) * METERS_PER_DEGREE) for x, y in ring])
    while tolerance <= max_tolerance:
        points = list(shape.simplify(tolerance).exterior.coords)[:-1]
        if len(points) <= max_points:
            return ";".join(f"{x:.0f},{y:.0f}" for x, y in points) if len(points) >= 3 else ""
        tolerance *= 2
    return ""


def place_of(obj):
    tags = dict((t.k, t.v) for t in obj.tags)
    name = clean(tags.get("name:ja") or tags.get("name", ""))
    kind = kind_of(tags)
    if not kind or not 1 < len(name) <= 40:
        return None
    if kind == "S" and not name.endswith("駅"):
        name += "駅"
    half_east = half_north = height = levels = 0
    outline = ""
    if obj.is_node():
        lat, lon = obj.lat, obj.lon
    else:
        rings = [[(n.lon, n.lat) for n in ring] for ring in obj.outer_rings()]
        if not rings:
            return None  # 輪郭が壊れている
        ring = max(rings, key=lambda r: Polygon(r).area)
        xs, ys = zip(*(p for r in rings for p in r))
        lat, lon = (min(ys) + max(ys)) / 2, (min(xs) + max(xs)) / 2
        half_east = (max(xs) - min(xs)) / 2 * METERS_PER_DEGREE * math.cos(math.radians(lat))
        half_north = (max(ys) - min(ys)) / 2 * METERS_PER_DEGREE
    if kind == "T":
        height = number(tags.get("height"))
        levels = int(number(tags.get("building:levels")))
        is_building = "building" in tags or "building:part" in tags or height
        if not obj.is_node() and is_building and (height or levels):
            outline = outline_of(ring, lat, lon)
    if kind == "B" and not obj.is_node():
        # 柱は敷地の中に立てる。曲がった形では、真ん中が敷地の外になることがある。
        shape = Polygon(ring)
        middle = Point(lon, lat)
        if shape.is_valid and not shape.contains(middle):
            middle = shape.representative_point()
        lon, lat = middle.x, middle.y
        outline = outline_of(ring, lat, lon, tolerance=2, max_points=24, max_tolerance=500)
    names = [name] + [n for k in OTHER_NAMES for n in tags.get(k, "").split(";")]
    keys = list(dict.fromkeys(k for k in map(search_key, names) if k))
    if kind == "S":  # 山や施設と同じ名前の駅が、その名前そのものとして見つからないようにする
        keys = list(dict.fromkeys(k if k.isascii() or k.endswith(("駅", "えき")) else k + "駅" for k in keys))
    # 有名な場所ほど、多くの言語の名前が登録されている。
    fame = min(99, sum(k.startswith("name:") for k in tags) + 5 * ("wikipedia" in tags or "wikidata" in tags))
    return Place(keys, name, kind, lat, lon, fame, half_east, half_north, height, levels, outline)


def merge(places):
    """同じ名前で近くにあるものを 1 つにする。形や大きさの分かるものを残し、知名度は高い方を取る。"""
    kept = collections.defaultdict(list)
    for p in sorted(places, key=lambda p: (-p.height, -bool(p.outline), -p.levels, -p.half_east * p.half_north, -p.fame)):
        group = kept[p.kind, p.keys[0]]
        for i, q in enumerate(group):
            dx = (p.lon - q.lon) * math.cos(math.radians(p.lat))
            if math.hypot(dx, p.lat - q.lat) * METERS_PER_DEGREE < SAME_PLACE_M:
                group[i] = q._replace(fame=max(p.fame, q.fame), keys=list(dict.fromkeys(q.keys + p.keys)))
                break
        else:
            group.append(p)
    return [p for group in kept.values() for p in group]


def areas_of(path):
    """都道府県・市・区の範囲と名前。"""
    found = []
    for obj in osmium.FileProcessor(path).with_areas():
        if not obj.is_area() or obj.tags.get("boundary") != "administrative":
            continue
        level = obj.tags.get("admin_level")
        name = obj.tags.get("name") or obj.tags.get("name:ja")  # name:ja は「東京」のことがある
        if level not in ("4", "7", "8") or not name:
            continue
        if level in "78" and not re.search("[市区町村]$", name):
            continue
        for ring in obj.outer_rings():
            shape = Polygon([(n.lon, n.lat) for n in ring])
            found.append((int(level), name, shape if shape.is_valid else shape.buffer(0)))
    return found


def add_areas(places, areas):
    points = [Point(p.lon, p.lat) for p in places]
    names = [{} for _ in places]
    tree = shapely.STRtree(points)
    for level, name, shape in areas:
        for i in tree.query(shape, predicate="contains"):
            names[i][level] = name
    return ["".join(n[k] for k in sorted(n)) for n in names]


def main():
    places = []
    for obj in osmium.FileProcessor(sys.argv[1]).with_areas().with_filter(osmium.filter.KeyFilter("name", "name:ja")):
        if obj.is_node() or obj.is_area():
            place = place_of(obj)
            if place:
                places.append(place)
    total = len(places)
    places = merge(places)
    areas = add_areas(places, areas_of(sys.argv[2]))
    lines = []
    for p, area in zip(places, areas):
        if not area:
            continue  # 国外
        fields = ["|".join(p.keys), p.name, area, p.kind, f"{p.lat:.5f}", f"{p.lon:.5f}", p.fame,
                  round(p.half_east) or "", round(p.half_north) or "", p.height or "", p.levels or "", p.outline]
        lines.append("\t".join(map(str, fields)).rstrip("\t"))
    OUTPUT.write_text("\n".join(sorted(lines)) + "\n")
    print(collections.Counter(p.kind for p in places))
    print(f"{total} -> {len(lines)} places, {OUTPUT.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
