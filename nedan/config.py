"""設定の読み込み（config.toml + 環境変数 / .env）。"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .specs import BOOLEAN_KEYS, KEYS, NUMERIC_KEYS

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.toml"
DEFAULT_DATA = ROOT / "data"

_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Category:
    slug: str
    name: str
    description: str = ""
    queries: tuple[str, ...] = ()
    genre_category_id: str | None = None
    price_from: int | None = None
    price_to: int | None = None
    exclude_words: tuple[str, ...] = ()
    max_products: int = 100
    unit: str | None = None  # 容量単価ランキングを作るときの単位（"TB" か "GB"）


@dataclass
class Part:
    """自作PCの構成の1枠（CPU・メモリなど）。条件に合う商品のうち、その日いちばん安いものを入れる。"""

    role: str
    category: str
    where: dict[str, tuple] = field(default_factory=dict)  # 項目 → 一致すればよい値の候補
    minimum: dict[str, int] = field(default_factory=dict)
    maximum: dict[str, int] = field(default_factory=dict)
    words: tuple[str, ...] = ()           # 商品名にすべて含まれていること
    exclude_words: tuple[str, ...] = ()   # 商品名に1つも含まれていないこと
    query: str = ""                       # 候補が足りないときに商品を探す検索語
    price_from: int | None = None
    price_to: int | None = None


@dataclass
class Build:
    slug: str
    name: str
    description: str = ""
    parts: list[Part] = field(default_factory=list)


@dataclass
class Settings:
    site_name: str
    tagline: str
    site_url: str
    operator: str
    contact_url: str
    categories: list[Category]
    max_products: int = 600
    new_products_per_run: int = 40
    request_interval: float = 1.1
    offers_per_query: int = 30
    discover_results: int = 50
    index_min_days: int = 7
    retire_after_missing_days: int = 30
    name_overrides: dict[str, str] = field(default_factory=dict)
    builds: list[Build] = field(default_factory=list)
    # ここから下は秘密の値（環境変数から読む）
    yahoo_app_id: str = ""
    vc_sid: str = ""
    vc_pid: str = ""
    rakuten_affiliate_id: str = ""
    amazon_tag: str = ""
    google_site_verification: str = ""
    extra_head_html: str = ""

    def category(self, slug: str) -> Category | None:
        for c in self.categories:
            if c.slug == slug:
                return c
        return None


def read_dotenv(path: Path) -> dict[str, str]:
    """KEY=VALUE 形式の .env を読む（ローカル実行用）。"""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def normalize_site_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return "http://localhost:8000/"
    if not re.match(r"^https?://", url):
        raise ConfigError(f"サイトURLは http:// か https:// で始めてください: {url}")
    return url if url.endswith("/") else url + "/"


def _int_or_none(value) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _values(key: str, raw, where: str) -> tuple:
    """where の値（1つ、またはリスト）を候補のタプルにし、項目に合った型か確かめる。"""
    items = raw if isinstance(raw, list) else [raw]
    if not items:
        raise ConfigError(f"{where}: {key} の値が空です")
    for v in items:
        if key in BOOLEAN_KEYS:
            ok = isinstance(v, bool)
        elif key in NUMERIC_KEYS:
            ok = isinstance(v, int) and not isinstance(v, bool)
        else:
            ok = isinstance(v, str) and v.strip() != ""
        if not ok:
            kind = "true か false" if key in BOOLEAN_KEYS else "数字" if key in NUMERIC_KEYS else "文字"
            raise ConfigError(f"{where}: {key} には{kind}を書いてください（{v!r} は使えません）")
    return tuple(items)


def _numbers(raw, label: str, where: str) -> dict[str, int]:
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: {label} は {{ 項目 = 数字 }} の形で書いてください")
    out = {}
    for key, v in raw.items():
        if key not in NUMERIC_KEYS:
            raise ConfigError(f"{where}: {label} に使える項目は {', '.join(sorted(NUMERIC_KEYS))} です（{key} は使えません）")
        if not isinstance(v, int) or isinstance(v, bool):
            raise ConfigError(f"{where}: {label}.{key} には数字を書いてください")
        out[key] = v
    return out


def _load_builds(raw_builds: list, categories: list[Category]) -> list[Build]:
    slugs = {c.slug for c in categories}
    builds: list[Build] = []
    seen: set[str] = set()
    for b in raw_builds:
        slug = str(b.get("slug", ""))
        if not _SLUG.match(slug):
            raise ConfigError(f"構成の slug は半角英小文字・数字・ハイフンで書いてください: {slug!r}")
        if slug in seen:
            raise ConfigError(f"構成の slug が重複しています: {slug}")
        seen.add(slug)
        parts: list[Part] = []
        for i, p in enumerate(b.get("parts", []), start=1):
            role = str(p.get("role") or "").strip()
            label = f"構成 {slug} の{i}番目のパーツ（{role or '名前なし'}）"
            if not role:
                raise ConfigError(f"{label}: role（パーツの名前）を書いてください")
            category = str(p.get("category", ""))
            if category not in slugs:
                raise ConfigError(f"{label}: category の {category!r} は [[categories]] にありません")
            where_raw = p.get("where", {})
            if not isinstance(where_raw, dict):
                raise ConfigError(f"{label}: where は {{ 項目 = 値 }} の形で書いてください")
            where = {}
            for key, v in where_raw.items():
                if key not in KEYS:
                    raise ConfigError(f"{label}: where に使える項目は {', '.join(sorted(KEYS))} です（{key} は使えません）")
                where[key] = _values(key, v, label)
            parts.append(
                Part(
                    role=role,
                    category=category,
                    where=where,
                    minimum=_numbers(p.get("min", {}), "min", label),
                    maximum=_numbers(p.get("max", {}), "max", label),
                    words=tuple(str(w) for w in p.get("words", [])),
                    exclude_words=tuple(str(w) for w in p.get("exclude_words", [])),
                    query=str(p.get("query", "")).strip(),
                    price_from=_int_or_none(p.get("price_from")),
                    price_to=_int_or_none(p.get("price_to")),
                )
            )
        if not parts:
            raise ConfigError(f"構成 {slug} にパーツ（[[builds.parts]]）がありません")
        builds.append(Build(slug=slug, name=str(b.get("name") or slug), description=str(b.get("description", "")),
                            parts=parts))
    return builds


def load_settings(config_path: Path | None = None, env: dict[str, str] | None = None) -> Settings:
    config_path = config_path or DEFAULT_CONFIG
    if env is None:
        env = {**read_dotenv(ROOT / ".env"), **os.environ}
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ConfigError(f"設定ファイルが見つかりません: {config_path}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"設定ファイルの書き方に誤りがあります: {e}") from e

    site = raw.get("site", {})
    tracking = raw.get("tracking", {})

    categories: list[Category] = []
    seen: set[str] = set()
    for c in raw.get("categories", []):
        slug = str(c.get("slug", ""))
        if not _SLUG.match(slug):
            raise ConfigError(f"カテゴリの slug は半角英小文字・数字・ハイフンで書いてください: {slug!r}")
        if slug in seen:
            raise ConfigError(f"カテゴリの slug が重複しています: {slug}")
        seen.add(slug)
        genre = c.get("genre_category_id")
        unit = c.get("unit")
        if unit not in (None, "", "TB", "GB"):
            raise ConfigError(f"カテゴリ {slug} の unit は \"TB\" か \"GB\" で書いてください: {unit!r}")
        categories.append(
            Category(
                slug=slug,
                name=str(c.get("name") or slug),
                description=str(c.get("description", "")),
                queries=tuple(str(q) for q in c.get("queries", [])),
                genre_category_id=str(genre) if genre not in (None, "") else None,
                price_from=_int_or_none(c.get("price_from")),
                price_to=_int_or_none(c.get("price_to")),
                exclude_words=tuple(str(w) for w in c.get("exclude_words", [])),
                max_products=int(c.get("max_products", 100)),
                unit=unit or None,
            )
        )
    builds = _load_builds(raw.get("builds", []), categories)

    return Settings(
        site_name=str(site.get("name", "ねだんログ")),
        tagline=str(site.get("tagline", "")),
        site_url=normalize_site_url(env.get("SITE_URL") or site.get("url", "")),
        operator=str(site.get("operator", "")),
        contact_url=str(site.get("contact_url", "")),
        categories=categories,
        max_products=int(tracking.get("max_products", 600)),
        new_products_per_run=int(tracking.get("new_products_per_run", 40)),
        request_interval=float(tracking.get("request_interval_sec", 1.1)),
        offers_per_query=int(tracking.get("offers_per_query", 30)),
        discover_results=int(tracking.get("discover_results", 50)),
        index_min_days=int(tracking.get("index_min_days", 7)),
        retire_after_missing_days=int(tracking.get("retire_after_missing_days", 30)),
        name_overrides={str(k): str(v) for k, v in raw.get("names", {}).items()},
        builds=builds,
        yahoo_app_id=env.get("YAHOO_APP_ID", "").strip(),
        vc_sid=env.get("VC_SID", "").strip(),
        vc_pid=env.get("VC_PID", "").strip(),
        rakuten_affiliate_id=env.get("RAKUTEN_AFFILIATE_ID", "").strip(),
        amazon_tag=env.get("AMAZON_TAG", "").strip(),
        google_site_verification=env.get("GOOGLE_SITE_VERIFICATION", "").strip(),
        extra_head_html=env.get("EXTRA_HEAD_HTML", ""),
    )
