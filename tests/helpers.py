"""テスト共通の道具。"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from nedan.config import Category, load_settings

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def settings(**overrides):
    """config.toml を読み、ローカルの .env や環境変数の影響を受けない設定を返す。"""
    s = load_settings(ROOT / "config.toml", env={"SITE_URL": "https://example.github.io/nedan/"})
    return dataclasses.replace(s, **overrides)


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def ean13(body12: str) -> str:
    digits = [int(c) for c in body12]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits)))
    return body12 + str((10 - total % 10) % 10)


TEST_CATEGORY = Category(
    slug="ssd",
    name="SSD",
    queries=("NVMe SSD 1TB",),
    price_from=3000,
    exclude_words=("中古", "ヒートシンク"),
    max_products=3,
)


def hit(jan: str, price: int, *, name: str = "テスト SSD 1TB MODEL-X1000", shop: str = "店", reviews: int = 10,
        condition: str = "new", in_stock: bool = True) -> dict:
    return {
        "name": name,
        "url": f"https://store.shopping.yahoo.co.jp/{shop}/{jan}-{price}.html",
        "inStock": in_stock,
        "condition": condition,
        "price": price,
        "shipping": {"code": 2},
        "janCode": jan,
        "brand": {"name": "TestBrand"},
        "image": {"medium": f"https://item-shopping.c.yimg.jp/{jan}.jpg"},
        "review": {"rate": 4.0, "count": reviews},
        "seller": {"sellerId": shop, "name": shop, "review": {"rate": 4.5, "count": 100}},
    }


class FakeClient:
    """YahooClient の代わり。検索語・JANごとに決めた応答を返す。"""

    def __init__(self, by_query: dict | None = None, by_jan: dict | None = None, fail_jans: set | None = None):
        self.by_query = by_query or {}
        self.by_jan = by_jan or {}
        self.fail_jans = fail_jans or set()
        self.calls: list[dict] = []
        self.requests = 0
        self.errors = 0

    def search(self, **params):
        from nedan.yahoo import ApiError

        self.calls.append(params)
        self.requests += 1
        if "jan_code" in params:
            jan = params["jan_code"]
            if jan in self.fail_jans:
                self.errors += 1
                raise ApiError("一時的な失敗", status=503)
            return {"hits": self.by_jan.get(jan, [])}
        return {"hits": self.by_query.get(params.get("query"), [])}
