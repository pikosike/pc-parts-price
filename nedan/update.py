"""毎日の更新処理: 新しい商品を探して追加し、全商品の最安値を記録する。"""

from __future__ import annotations

import statistics
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from .builds import part_matches
from .config import Category, Settings
from .store import Row, Store
from .textutil import contains_any, pick_name, valid_jan
from .yahoo import ApiError, Offer, YahooClient, parse_offers

JST = timezone(timedelta(hours=9), "JST")
OFFERS_KEPT = 5
OUTLIER_RATIO = 0.5  # 中央値の半額未満は付属品や誤登録とみなして除外
PART_MIN_CANDIDATES = 3  # 構成の1枠あたり、これだけの商品を追跡しておく（比べる相手がいないと最安を選べない）


def now_jst() -> datetime:
    return datetime.now(JST)


@dataclass
class RunSummary:
    date: str
    started: str
    finished: str = ""
    requests: int = 0
    errors: int = 0
    added: int = 0
    checked: int = 0
    recorded: int = 0
    missing: int = 0
    retired: int = 0
    revived: int = 0
    skipped_for_time: int = 0
    fatal: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def error_rate(self) -> float:
        return self.errors / self.requests if self.requests else 0.0


def filter_offers(offers: list[Offer], jan: str, exclude_words=()) -> list[Offer]:
    """JANが一致する新品の出品だけを残し、極端に安い外れ値を除く。安い順に並べて返す。"""
    kept = [
        o
        for o in offers
        if (not o.jan or o.jan == jan)
        and o.in_stock
        and o.condition != "used"
        and not contains_any(o.name, exclude_words)
    ]
    if len(kept) >= 3:
        med = statistics.median(o.price for o in kept)
        kept = [o for o in kept if o.price >= med * OUTLIER_RATIO]
    return sorted(kept, key=lambda o: (o.price, o.shipping != 2, -o.shop_reviews))


# ---------------------------------------------------------------------------
# 新しい商品を探す
# ---------------------------------------------------------------------------

def _active_count(store: Store, category: str | None = None) -> int:
    return sum(
        1
        for p in store.products.values()
        if p.get("status", "active") == "active" and (category is None or p.get("category") == category)
    )


def find_candidates(settings: Settings, cat: Category, client: YahooClient, known: set[str]) -> list[dict]:
    """カテゴリの検索語で人気商品を探し、まだ追跡していないJANを人気順に返す。"""
    found: dict[str, dict] = {}
    for query in cat.queries:
        for sort in ("-review_count", "-score"):
            payload = client.search(
                query=query,
                sort=sort,
                results=settings.discover_results,
                in_stock=True,
                condition="new",
                price_from=cat.price_from,
                price_to=cat.price_to,
                genre_category_id=cat.genre_category_id,
                image_size=300,
            )
            for o in parse_offers(payload):
                if o.jan in known or not valid_jan(o.jan) or contains_any(o.name, cat.exclude_words):
                    continue
                if cat.price_from and o.price < cat.price_from:
                    continue
                c = found.setdefault(o.jan, {"names": [], "score": 0, "image": "", "brand": "", "shops": set()})
                c["names"].append(o.name)
                c["shops"].add(o.shop_id)
                c["score"] = max(c["score"], o.reviews)
                c["image"] = c["image"] or o.image
                c["brand"] = c["brand"] or o.brand
    ranked = sorted(found.items(), key=lambda kv: (kv[1]["score"] + 5 * len(kv[1]["shops"])), reverse=True)
    return [
        {
            "jan": jan,
            "name": pick_name(c["names"]),
            "brand": c["brand"],
            "image": c["image"],
            "popularity": c["score"] + 5 * len(c["shops"]),
        }
        for jan, c in ranked
        if pick_name(c["names"])
    ]


def _new_product(settings: Settings, c: dict, category: str, today: str) -> dict:
    return {
        "jan": c["jan"],
        "name": settings.name_overrides.get(c["jan"], c["name"]),
        "brand": c["brand"],
        "image": c["image"],
        "category": category,
        "popularity": c["popularity"],
        "added": today,
        "status": "active",
        "missing_days": 0,
        "last_checked": "",
        "last_seen": "",
    }


def discover_for_builds(settings: Settings, store: Store, client: YahooClient, today: str, summary: RunSummary,
                        log) -> None:
    """構成の各枠に、条件に合う商品が PART_MIN_CANDIDATES 件そろうまで探して追加する。

    カテゴリの上限（max_products）とは別枠。1枠あたり最大 PART_MIN_CANDIDATES 件なので、増えても少しだけ。
    """
    for build in settings.builds:
        for part in build.parts:
            cat = settings.category(part.category)
            if not part.query or cat is None:
                continue
            have = sum(
                1 for p in store.products.values()
                if p.get("status", "active") == "active" and part_matches(part, p)
            )
            need = PART_MIN_CANDIDATES - have
            if need <= 0:
                continue
            probe = Category(
                slug=cat.slug,
                name=cat.name,
                queries=(part.query,),
                genre_category_id=cat.genre_category_id,
                price_from=part.price_from if part.price_from is not None else cat.price_from,
                price_to=part.price_to if part.price_to is not None else cat.price_to,
                exclude_words=cat.exclude_words + part.exclude_words,
            )
            try:
                candidates = find_candidates(settings, probe, client, set(store.products))
            except ApiError as e:
                if e.fatal:
                    raise
                summary.notes.append(f"{build.slug}/{part.role}: 商品探しに失敗 ({e})")
                log(f"  ! {build.name}・{part.role}: 商品探しに失敗しました ({e})")
                continue
            added = 0
            for c in candidates:
                if added >= need:
                    break
                product = _new_product(settings, c, cat.slug, today)
                if part_matches(part, product):
                    store.products[c["jan"]] = product
                    added += 1
            summary.added += added
            if added or have == 0:
                log(f"  {build.name}・{part.role}: {added}件を追加（条件に合う商品 {have}件 → {have + added}件）")


def discover(settings: Settings, store: Store, client: YahooClient, today: str, summary: RunSummary, log) -> None:
    budget = settings.new_products_per_run
    for cat in settings.categories:
        room = min(
            cat.max_products - _active_count(store, cat.slug),
            settings.max_products - _active_count(store),
            budget,
        )
        if room <= 0 or not cat.queries:
            continue
        try:
            candidates = find_candidates(settings, cat, client, set(store.products))
        except ApiError as e:
            if e.fatal:
                raise
            summary.notes.append(f"{cat.slug}: 商品探しに失敗 ({e})")
            log(f"  ! {cat.name}: 商品探しに失敗しました ({e})")
            continue
        added = 0
        for c in candidates[:room]:
            store.products[c["jan"]] = _new_product(settings, c, cat.slug, today)
            added += 1
        budget -= added
        summary.added += added
        log(f"  {cat.name}: {added}件を新しく追加（候補 {len(candidates)}件）")


# ---------------------------------------------------------------------------
# 最安値を記録する
# ---------------------------------------------------------------------------

def due_products(settings: Settings, store: Store, today: date) -> list[str]:
    """今日調べる商品（追跡中のもの＋休止中で1週間以上確認していないもの）。古い確認日順。"""
    due = []
    for jan, p in store.products.items():
        if p.get("status", "active") == "active":
            due.append(jan)
        else:
            last = p.get("last_checked") or ""
            if not last or (today - date.fromisoformat(last)).days >= 7:
                due.append(jan)
    return sorted(due, key=lambda j: (store.products[j].get("last_checked") or "", j))


def track(settings: Settings, store: Store, client: YahooClient, today: date, deadline: float,
          summary: RunSummary, log, clock: Callable[[], float] = time.monotonic) -> None:
    day = today.isoformat()
    todo = due_products(settings, store, today)
    log(f"  {len(todo)}件の価格を確認します")
    for i, jan in enumerate(todo):
        if clock() > deadline:
            summary.skipped_for_time = len(todo) - i
            log(f"  ! 時間切れのため {summary.skipped_for_time}件は次回に回します")
            break
        p = store.products[jan]
        cat = settings.category(p.get("category", ""))
        try:
            payload = client.search(
                jan_code=jan,
                sort="+price",
                results=settings.offers_per_query,
                in_stock=True,
                condition="new",
            )
        except ApiError as e:
            if e.fatal:
                raise
            log(f"  ! {jan}: 取得に失敗 ({e})")
            continue
        offers = filter_offers(parse_offers(payload), jan, cat.exclude_words if cat else ())
        summary.checked += 1
        p["last_checked"] = day
        if offers:
            prices = [o.price for o in offers]
            store.record(jan, Row(day, prices[0], round(statistics.median(prices)), len(offers)))
            store.offers[jan] = [o.to_record() for o in offers[:OFFERS_KEPT]]
            if p.get("status") == "retired":
                summary.revived += 1
            p.update(status="active", missing_days=0, last_seen=day)
            if not p.get("image"):
                p["image"] = next((o.image for o in offers if o.image), "")
            if not p.get("brand"):
                p["brand"] = next((o.brand for o in offers if o.brand), "")
            summary.recorded += 1
        else:
            store.record(jan, Row(day, None, None, 0))
            store.offers[jan] = []
            p["missing_days"] = int(p.get("missing_days", 0)) + 1
            summary.missing += 1
            if p.get("status", "active") == "active" and p["missing_days"] >= settings.retire_after_missing_days:
                p["status"] = "retired"
                summary.retired += 1
        if (i + 1) % 100 == 0:
            store.save()  # 途中で止まっても記録が残るように
            log(f"  …{i + 1}/{len(todo)}件")


def run_update(settings: Settings, store: Store, client: YahooClient, *, discover_enabled: bool = True,
               max_minutes: float = 55, today: date | None = None, log=print,
               clock: Callable[[], float] = time.monotonic) -> RunSummary:
    started = now_jst()
    today = today or started.date()
    summary = RunSummary(date=today.isoformat(), started=started.isoformat(timespec="seconds"))
    deadline = clock() + max_minutes * 60
    try:
        if discover_enabled:
            log("■ 新しい商品を探しています")
            discover_for_builds(settings, store, client, today.isoformat(), summary, log)
            discover(settings, store, client, today.isoformat(), summary, log)
        log("■ 最安値を記録しています")
        track(settings, store, client, today, deadline, summary, log, clock)
    except ApiError as e:
        summary.fatal = str(e)
        log(f"✖ 中断しました: {e}")
    finally:
        summary.requests = client.requests
        summary.errors = client.errors
        summary.finished = now_jst().isoformat(timespec="seconds")
        store.runs.append(asdict(summary))
        store.save()
    return summary
