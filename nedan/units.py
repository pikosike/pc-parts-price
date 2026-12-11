"""容量単価（1TB・1GBあたりの価格）のランキングと推移。

容量は商品名から読み取る（nedan/specs.py）。読み取れなかった商品・まとめ売りはランキングに入れない。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .config import Category
from .stats import Stats, compute
from .store import Row


def unit_value(price: int | float, capacity_gb: int, unit: str) -> int | float:
    """1TB（または1GB）あたりの価格。100円未満は小数1桁まで、それ以上は1円単位。"""
    per = price / capacity_gb * (1000 if unit == "TB" else 1)
    return round(per) if per >= 100 else round(per, 1)


def unit_text(value: int | float | None) -> str:
    if value is None:
        return "—"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.1f}円"
    return f"{round(value):,}円"


def group_of(spec: dict) -> str:
    """ランキングを分けるまとまり。メモリは規格と用途で分け、ほかは分けない。"""
    if spec.get("ddr"):
        return f"{spec['ddr']}（{'ノート用 SO-DIMM' if spec.get('sodimm') else 'デスクトップ用'}）"
    return ""


@dataclass
class UnitEntry:
    jan: str
    price: int
    capacity_gb: int
    value: int | float


@dataclass
class UnitGroup:
    label: str
    entries: list[UnitEntry]  # 今日の値。単価の安い順
    rows: list[Row]           # 日ごとの最安単価
    stats: Stats

    @property
    def best(self) -> UnitEntry | None:
        return self.entries[0] if self.entries else None


@dataclass
class UnitResult:
    category: Category
    unit: str
    groups: list[UnitGroup]

    @property
    def products(self) -> int:
        return sum(len(g.entries) for g in self.groups)

    def rank_of(self, jan: str) -> tuple[UnitGroup, int, UnitEntry] | None:
        for g in self.groups:
            for i, e in enumerate(g.entries):
                if e.jan == jan:
                    return g, i + 1, e
        return None


def compute_units(cat: Category, products: dict[str, dict], stats: dict[str, Stats], specs: dict[str, dict],
                  latest: date | None) -> UnitResult:
    unit = cat.unit or "GB"
    entries: dict[str, list[UnitEntry]] = {}
    daily: dict[str, dict[date, int | float]] = {}
    for jan, p in products.items():
        if p.get("category") != cat.slug or jan not in stats:
            continue
        spec = specs.get(jan, {})
        cap = spec.get("capacity_gb")
        if not cap:
            continue
        label = group_of(spec)
        s = stats[jan]
        days = daily.setdefault(label, {})
        for d, v in s.observed:
            uv = unit_value(v, cap, unit)
            if d not in days or uv < days[d]:
                days[d] = uv
        bucket = entries.setdefault(label, [])
        if s.is_fresh(latest):
            bucket.append(UnitEntry(jan, s.current, cap, unit_value(s.current, cap, unit)))

    groups = []
    for label, days in daily.items():
        rows = [Row(d.isoformat(), v, None, 0) for d, v in sorted(days.items())]
        if rows and latest and date.fromisoformat(rows[-1].date) < latest:
            rows.append(Row(latest.isoformat(), None, None, 0))
        ranked = sorted(entries.get(label, []), key=lambda e: (e.value, -e.capacity_gb, e.jan))
        groups.append(UnitGroup(label=label, entries=ranked, rows=rows, stats=compute(rows)))
    groups.sort(key=lambda g: (-len(g.entries), g.label))
    return UnitResult(category=cat, unit=unit, groups=groups)
