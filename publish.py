#!/usr/bin/env python3
"""places.tsv を確かめ、配るファイル places.tsv.gz と latest.txt を作り、history.tsv に記録する。

問題があれば何も作らずに失敗する。配られている一覧は前のまま残る。
"""
import collections
import datetime
import gzip
import hashlib
import pathlib
import sys

# 最初の版の件数のおよそ 9 割。はじめの 1 回だけでなく、少しずつ減り続けたときの歯止めにもなる。
MIN_COUNTS = {"M": 12_000, "S": 7_700, "T": 140_000, "B": 5_000}
MAX_DROP = 0.05
MAX_BYTES = 12_000_000  # スマホが毎月受け取るので、大きくしすぎない
MUST_HAVE = [
    ("富士山", "M", 35.36, 138.73), ("高尾山", "M", 35.625, 139.243),
    ("東京駅", "S", 35.681, 139.767), ("新宿駅", "S", 35.690, 139.700), ("大阪駅", "S", 34.702, 135.495),
    ("東京タワー", "T", 35.6586, 139.7454), ("東京スカイツリー", "T", 35.7101, 139.8107),
    ("大阪城", "T", 34.6873, 135.5259), ("清水寺", "T", 34.9949, 135.785),
    ("琵琶湖", "B", 35.3, 136.1),
]


def problems(rows, previous_count):
    counts = collections.Counter(r[3] for r in rows)
    for kind, least in MIN_COUNTS.items():
        if counts[kind] < least:
            yield f"種類 {kind} が {counts[kind]} 件しかない"
    if len(rows) < previous_count * (1 - MAX_DROP):
        yield f"前回の {previous_count} 件から {len(rows)} 件に減った"
    places = collections.defaultdict(list)
    for r in rows:
        if not (r[0] and r[1] and r[2] and r[3] in MIN_COUNTS and 20 < float(r[4]) < 46.5 and 122 < float(r[5]) < 155):
            yield f"おかしな行がある: {r}"
            return
        places[r[1], r[3]].append((float(r[4]), float(r[5])))
    for name, kind, lat, lon in MUST_HAVE:
        limit = 0.3 if kind == "B" else 0.02
        if not any(abs(a - lat) < limit and abs(o - lon) < limit for a, o in places[name, kind]):
            yield f"{name}が正しい場所にない"


def main():
    text = pathlib.Path("places.tsv").read_bytes()
    rows = [line.split("\t") for line in text.decode().removesuffix("\n").split("\n")]
    history = pathlib.Path("history.tsv")
    past = history.read_text().splitlines() if history.exists() else ["日付\t件数\tSHA-256"]
    found = list(problems(rows, int(past[-1].split("\t")[1]) if len(past) > 1 else 0))
    if found:
        sys.exit("\n".join(found))

    packed = gzip.compress(text, 9, mtime=0)
    if len(packed) > MAX_BYTES:
        sys.exit(f"大きすぎる: {len(packed):,} bytes")
    digest = hashlib.sha256(packed).hexdigest()
    today = datetime.date.today().isoformat()
    pathlib.Path("places.tsv.gz").write_bytes(packed)
    pathlib.Path("latest.txt").write_text(f"{digest} {today}\n")
    history.write_text("\n".join(past + [f"{today}\t{len(rows)}\t{digest}"]) + "\n")
    print(f"{len(rows)} places, {len(packed):,} bytes")


if __name__ == "__main__":
    main()
