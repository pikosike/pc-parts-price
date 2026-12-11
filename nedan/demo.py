"""デモ用の架空データを作る（APIキーなしで見た目と動作を確認するため）。

価格・ショップ・在庫はすべて架空。JANコードは店内用の20番台を使い、実在の商品と重ならないようにしている。
自作PCの構成（[[builds]]）の各枠に入るよう、商品名には条件どおりの型番・容量を入れる。
"""

from __future__ import annotations

import random
import shutil
from datetime import date, timedelta
from pathlib import Path

from .builds import part_matches
from .config import Part, Settings
from .specs import size_text
from .store import Row, Store
from .update import now_jst

DEMO_MARKER = ".nedan-demo"
SHOPS = ["デモショップ東京", "サンプル電機", "テストPCストア", "架空デジタル", "モックパーツ館", "ダミー商店", "見本ストア"]

# 構成の枠に入る商品の、おおよその価格（架空）
_PART_PRICE = {
    "ryzen59600x": 36000, "ryzen59600": 32000, "ryzen55600": 15000, "ryzen55600x": 17000, "ryzen79800x3d": 78000,
    "rtx5060": 52000, "rtx5060ti": 68000, "rtx5070": 98000, "rtx5070ti": 150000,
    "b650": 18000, "b850": 24000, "b550": 13000, "a520": 9000, "x870": 38000,
}
_CATEGORY_DRIFT = {"memory": 0.0015, "ssd": 0.0006}  # メモリ・SSDは値上がり傾向にしておく

# 容量単価のあるカテゴリの、架空の商品名と1GBあたりの価格
_UNIT_DEMO = {
    "ssd": [("NVMe M.2 SSD", (500, 1000, 2000, 4000), 15.0), ("2.5インチ SATA SSD", (500, 1000, 2000), 13.0)],
    "hdd": [("3.5インチ 内蔵HDD", (4000, 8000, 12000, 16000, 20000), 2.6)],
    "microsd": [("microSDXC UHS-I", (128, 256, 512, 1000), 14.0)],
}


def _jan(body12: str) -> str:
    digits = [int(c) for c in body12]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits)))
    return body12 + str((10 - total % 10) % 10)


def _price(value: float) -> int:
    return max(100, int(round(value / 10.0)) * 10 - 20)


def _key(text: str) -> str:
    return "".join(text.split()).lower()


def _generic(cat, k: int, rng: random.Random) -> tuple[str, float]:
    """カテゴリの一覧用の架空商品（名前と基準価格）。"""
    letter = "ABCDEFGHJK"[k % 10]
    model = f"モデル{letter}{rng.randint(100, 999)}"
    if cat.slug in _UNIT_DEMO:
        kinds = _UNIT_DEMO[cat.slug]
        label, caps, per_gb = kinds[k % len(kinds)]
        cap = caps[(k // len(kinds)) % len(caps)]
        return f"デモ {label} {size_text(cap)} {model}", cap * per_gb * rng.uniform(0.8, 1.25)
    if cat.slug == "memory":
        ddr = "DDR5" if k % 3 != 2 else "DDR4"
        cap = (16, 32, 64)[k % 3]
        form = "ノート用 SO-DIMM" if k % 4 == 3 else "デスクトップ用"
        speed = 5600 if ddr == "DDR5" else 3200
        per_gb = 1800 if ddr == "DDR5" else 1100
        return f"デモ {ddr}-{speed} {cap}GB（{cap // 2}GB×2）{form} {model}", cap * per_gb * rng.uniform(0.85, 1.2)
    base = (cat.price_from or 3000) * rng.uniform(2.0, 4.0) * rng.uniform(0.6, 1.6)
    return f"デモ{cat.name} {model}（架空の商品）", base


def _part_product(part: Part, variant: int, cat_price_from: int | None) -> tuple[str, float]:
    """構成の枠の条件を満たす架空の商品名と、基準価格。"""
    w = part.where

    def pick(key, default):
        values = w.get(key) or default
        return values[variant % len(values)]

    tokens: list[str] = []
    base = None
    if "cpu" in w:
        cpu = pick("cpu", ())
        tokens += [cpu, "BOX"]
        base = _PART_PRICE.get(_key(cpu))
    elif "gpu" in w:
        gpu = pick("gpu", ())
        vram = pick("vram_gb", (16 if "ti" in gpu.lower() else 8,))
        tokens += ["GeForce" if gpu.upper().startswith(("RTX", "GTX")) else "Radeon", gpu, f"{vram}GB"]
        base = _PART_PRICE.get(_key(gpu))
    elif "chipset" in w:
        chip = pick("chipset", ())
        tokens += [chip, pick("board_form", ("MicroATX", "ATX")), "マザーボード"]
        base = _PART_PRICE.get(_key(chip))
    elif "ddr" in w:
        ddr = pick("ddr", ())
        cap = pick("capacity_gb", (32,))
        mods = pick("modules", (2,))
        size = f"{cap}GB（{cap // mods}GB×{mods}）" if mods > 1 else f"{cap}GB"
        form = "ノート用 SO-DIMM" if pick("sodimm", (False,)) else "デスクトップ用"
        tokens += [f"{ddr}-{5600 if ddr == 'DDR5' else 3200}", size, form]
        base = cap * (1800 if ddr == "DDR5" else 1100)
    elif "interface" in w or "capacity_gb" in w:
        iface = pick("interface", ("NVMe",))
        cap = pick("capacity_gb", (part.minimum.get("capacity_gb", 1000),))
        tokens += ["NVMe M.2 SSD" if iface.lower() == "nvme" else "2.5インチ SATA SSD", size_text(cap)]
        base = cap * 15
    if "watts" in w or "watts" in part.minimum or "grade" in w:
        watts = pick("watts", (part.minimum.get("watts", 650) + 100 * variant,))
        grade = pick("grade", ("Gold",))
        tokens += [f"{watts}W", f"80PLUS {grade.upper()}", "ATX電源"]
        base = watts * (18 if grade in ("Gold", "Platinum", "Titanium") else 14)
    tokens += list(part.words)
    if base is None:
        base = (part.price_from or cat_price_from or 5000) * 2.5
    return "デモ " + " ".join(tokens) + f" モデル{'ABCD'[variant % 4]}", base * (1 + 0.06 * variant)


def _series(rng: random.Random, base: float, length: int, drift: float) -> list[int | None]:
    values: list[int | None] = []
    p = base
    sale_left = 0
    for _ in range(length):
        p *= 1 + drift + rng.gauss(0, 0.006)
        if sale_left == 0 and rng.random() < 0.04:
            sale_left = rng.randint(2, 4)
        factor = 0.88 if sale_left else 1.0
        sale_left = max(0, sale_left - 1)
        values.append(_price(p * factor))
    return values


def _add(store: Store, rng: random.Random, today: date, jan: str, name: str, category: str,
         values: list[int | None]) -> None:
    start = today - timedelta(days=len(values) - 1)
    rows = []
    for i, v in enumerate(values):
        d = (start + timedelta(days=i)).isoformat()
        if v is None:
            rows.append(Row(d, None, None, 0))
        else:
            rows.append(Row(d, v, _price(v * rng.uniform(1.03, 1.12)), rng.randint(3, 14)))
    store.write_history(jan, rows)

    last = values[-1]
    offers = []
    if last is not None:
        price = last
        for shop in rng.sample(SHOPS, k=5):
            offers.append({
                "shop": shop,
                "url": f"https://example.com/demo/{jan}/{len(offers) + 1}",
                "price": price,
                "shipping": rng.choice([1, 2, 2, 3]),
                "shop_rate": round(rng.uniform(3.6, 4.9), 2),
                "shop_reviews": rng.randint(20, 40000),
            })
            price = _price(price + rng.randint(30, 900))
    store.offers[jan] = offers
    store.products[jan] = {
        "jan": jan,
        "name": name,
        "brand": "デモメーカー",
        "image": "",
        "category": category,
        "popularity": rng.randint(5, 3000),
        "added": start.isoformat(),
        "status": "active",
        "missing_days": 0 if last is not None else 3,
        "last_checked": today.isoformat(),
        "last_seen": today.isoformat(),
    }


def make_demo(settings: Settings, data_dir: Path, *, days: int = 150, per_category: int = 6, seed: int = 7,
              today: date | None = None) -> Store:
    data_dir = Path(data_dir)
    if data_dir.exists():
        if any(data_dir.iterdir()) and not (data_dir / DEMO_MARKER).exists():
            raise RuntimeError(f"{data_dir} はデモ用フォルダではないため上書きしません")
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True)
    (data_dir / DEMO_MARKER).write_text("", encoding="utf-8")

    rng = random.Random(seed)
    today = today or now_jst().date()
    store = Store(data_dir)

    # カテゴリの一覧用（値下がり・最安値更新・在庫切れなどの見せ場つき）
    for ci, cat in enumerate(settings.categories):
        for k in range(per_category):
            jan = _jan(f"20{ci:02d}{k:02d}{rng.randint(0, 999999):06d}")
            name, base = _generic(cat, k, rng)
            length = 5 if k == per_category - 1 else rng.randint(40, days)
            values = _series(rng, base, length, _CATEGORY_DRIFT.get(cat.slug, rng.uniform(-0.0008, 0.0008)))
            if k == 0 and len(values) >= 2:
                values[-1] = _price(values[-2] * 0.9)
            if k == 1 and len(values) >= 15:
                values[-1] = _price(min(v for v in values[:-1] if v) * 0.96)
            if k == 2 and ci % 3 == 0 and len(values) >= 10:
                values[-3:] = [None, None, None]
            if k == 3 and ci % 2 == 1 and len(values) >= 20:
                values[-8:-5] = [None, None, None]
            _add(store, rng, today, jan, name, cat.slug, values)

    # 構成の各枠に入る商品（同じ条件の枠は1回だけ作る）
    made: set[str] = set()
    for bi, build in enumerate(settings.builds):
        for pi, part in enumerate(build.parts):
            cat = settings.category(part.category)
            for variant in range(3):
                name, base = _part_product(part, variant, cat.price_from if cat else None)
                if name in made:
                    continue
                if not part_matches(part, {"name": name, "category": part.category}):
                    raise RuntimeError(f"デモ用の商品名が構成 {build.slug} の {part.role} の条件に合いません: {name}")
                made.add(name)
                jan = _jan(f"21{bi:02d}{pi:02d}{variant}{rng.randint(0, 99999):05d}")
                drift = _CATEGORY_DRIFT.get(part.category, rng.uniform(-0.0008, 0.0004))
                values = _series(rng, base, days if variant < 2 else days // 3, drift)
                _add(store, rng, today, jan, name, part.category, values)

    finished = now_jst().replace(year=today.year, month=today.month, day=today.day, hour=6, minute=30, second=0, microsecond=0)
    store.runs.append({"date": today.isoformat(), "started": finished.isoformat(), "finished": finished.isoformat(),
                       "requests": 0, "errors": 0, "added": 0, "recorded": 0, "missing": 0, "fatal": ""})
    store.save()
    return store
