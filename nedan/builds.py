"""自作PCの構成（config.toml の [[builds]]）の総額を、記録済みの価格から日ごとに計算する。

枠（CPU・メモリなど）ごとに、条件に合う商品のうちその日いちばん安いものを選び、合計を「その日の総額」とする。
新しい記録は保存しない（商品ごとの価格の記録から毎回計算し直す）ので、構成をあとから足しても過去の分まで出る。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, timedelta

from .config import Build, Part
from .specs import matches, size_text
from .stats import Stats, compute
from .store import Row
from .textutil import contains_any, normalize, yen

SLOT_OUTLIER_RATIO = 0.5  # 同じ枠のほかの候補の中央値の半額未満は、読み取り違いとみなして使わない


def part_matches(part: Part, product: dict, spec: dict | None = None) -> bool:
    """商品がこの枠の条件に合うか。spec を省くと商品名から読み取る。"""
    if product.get("category") != part.category:
        return False
    name = product.get("name", "")
    if part.words and not all(normalize(w).lower() in normalize(name).lower() for w in part.words):
        return False
    if contains_any(name, part.exclude_words):
        return False
    if spec is None:
        from .specs import parse

        spec = parse(name)
    return matches(spec, part.where, part.minimum, part.maximum)


@dataclass
class Pick:
    jan: str
    price: int


@dataclass
class Day:
    date: date
    total: int
    picks: list[Pick]  # 構成のパーツと同じ順


@dataclass
class Change:
    base: Day
    diff: int
    pct: float
    part_diffs: list[int]
    label: str  # 「30日前」「記録開始時」など


@dataclass
class BuildResult:
    build: Build
    candidates: list[list[str]]  # パーツごとの、条件に合う商品のJAN
    days: list[Day]              # 全パーツがそろった日だけ（古い順）
    rows: list[Row]              # グラフ・統計用（そろわなかった日は min=None）
    stats: Stats
    latest: date | None
    missing_today: list[str]     # 最新の日に候補が1つもなかったパーツ

    @property
    def today(self) -> Day | None:
        if self.days and self.latest and self.days[-1].date == self.latest:
            return self.days[-1]
        return None

    @property
    def last(self) -> Day | None:
        return self.days[-1] if self.days else None

    def on_or_before(self, d: date) -> Day | None:
        found = None
        for day in self.days:
            if day.date > d:
                break
            found = day
        return found

    def change(self, days_back: int) -> Change | None:
        """最新の総額と、days_back 日前（記録が短ければ記録開始時）の総額の差。"""
        cur = self.today
        if cur is None or len(self.days) < 2:
            return None
        base = self.on_or_before(cur.date - timedelta(days=days_back))
        label = f"{days_back}日前"
        if base is None:
            base, label = self.days[0], "記録開始時"
        if base.date == cur.date:
            return None
        diff = cur.total - base.total
        return Change(
            base=base,
            diff=diff,
            pct=diff / base.total * 100 if base.total else 0.0,
            part_diffs=[c.price - b.price for c, b in zip(cur.picks, base.picks)],
            label=label,
        )


def _best_per_day(part: Part, jans: list[str], stats: dict[str, Stats]) -> dict[date, Pick]:
    by_day: dict[date, list[tuple[int, str]]] = {}
    for jan in jans:
        for d, v in stats[jan].observed:
            if part.price_from is not None and v < part.price_from:
                continue
            if part.price_to is not None and v > part.price_to:
                continue
            by_day.setdefault(d, []).append((v, jan))
    best: dict[date, Pick] = {}
    for d, items in by_day.items():
        if len(items) >= 3:
            med = statistics.median(v for v, _ in items)
            items = [it for it in items if it[0] >= med * SLOT_OUTLIER_RATIO]
        price, jan = min(items)
        best[d] = Pick(jan, price)
    return best


def compute_build(build: Build, products: dict[str, dict], stats: dict[str, Stats], specs: dict[str, dict],
                  latest: date | None) -> BuildResult:
    candidates = [
        sorted(j for j in stats if j in products and part_matches(part, products[j], specs.get(j)))
        for part in build.parts
    ]
    per_part = [_best_per_day(part, jans, stats) for part, jans in zip(build.parts, candidates)]

    all_days = sorted(set().union(*per_part)) if per_part else []
    days: list[Day] = []
    rows: list[Row] = []
    for d in all_days:
        if all(d in best for best in per_part):
            picks = [best[d] for best in per_part]
            total = sum(p.price for p in picks)
            days.append(Day(d, total, picks))
            rows.append(Row(d.isoformat(), total, None, 0))
        elif days:  # 最初にそろった日より前は描かない
            rows.append(Row(d.isoformat(), None, None, 0))
    if rows and latest and date.fromisoformat(rows[-1].date) < latest:
        rows.append(Row(latest.isoformat(), None, None, 0))  # 今日はそろわなかった

    missing = [part.role for part, best in zip(build.parts, per_part) if latest not in best]
    return BuildResult(
        build=build,
        candidates=candidates,
        days=days,
        rows=rows,
        stats=compute(rows),
        latest=latest,
        missing_today=missing if latest else [],
    )


# ---------------------------------------------------------------------------
# 表示用の文章
# ---------------------------------------------------------------------------

def describe_part(part: Part) -> str:
    """枠の条件を、人が読める形にする（例：DDR5・デスクトップ用・32GB（2枚組））。"""
    w = part.where
    out: list[str] = []
    for key in ("cpu", "gpu"):
        if key in w:
            out.append(" または ".join(w[key]))
    if "chipset" in w:
        out.append("チップセット " + " または ".join(w["chipset"]))
    if "board_form" in w:
        out.append(" または ".join(w["board_form"]))
    if "ddr" in w:
        out.append(" または ".join(w["ddr"]))
    if "sodimm" in w:
        out.append("ノート用（SO-DIMM）" if w["sodimm"][0] else "デスクトップ用")
    if "interface" in w:
        out.append(" または ".join("NVMe（M.2）" if i.lower() == "nvme" else i for i in w["interface"]))
    if "capacity_gb" in w:
        cap = " または ".join(size_text(v) for v in w["capacity_gb"])
        if "modules" in w:
            cap += "（" + " または ".join(f"{m}枚組" if m > 1 else "1枚" for m in w["modules"]) + "）"
        out.append(cap)
    elif "modules" in w:
        out.append(" または ".join(f"{m}枚組" for m in w["modules"]))
    if "vram_gb" in w:
        out.append("ビデオメモリ " + " または ".join(f"{v}GB" for v in w["vram_gb"]))
    units = {"watts": "W", "capacity_gb": "", "vram_gb": "GB", "modules": "枚"}
    for key, v in part.minimum.items():
        out.append(f"{size_text(v) if key == 'capacity_gb' else f'{v}{units[key]}'}以上")
    for key, v in part.maximum.items():
        out.append(f"{size_text(v) if key == 'capacity_gb' else f'{v}{units[key]}'}以下")
    if "watts" in w:
        out.append(" または ".join(f"{v}W" for v in w["watts"]))
    if "grade" in w:
        out.append("80PLUS " + "/".join(w["grade"]))
    for word in part.words:
        out.append(f"商品名に「{word}」を含む")
    if part.price_from is not None:
        out.append(f"{yen(part.price_from)}以上")
    if part.price_to is not None:
        out.append(f"{yen(part.price_to)}以下")
    return "・".join(out) or "条件なし"
