"""各ページのHTMLを組み立てる。"""

from __future__ import annotations

import json
import posixpath
from dataclasses import dataclass, field
from datetime import date, datetime
from html import escape as esc

from ..affiliate import amazon_search, rakuten_search, yahoo_item
from ..builds import BuildResult
from ..config import Category, Settings
from ..specs import size_text
from ..stats import DROP_MIN_PCT, DROP_MIN_YEN, Stats, summary_sentences
from ..textutil import jp_date, pct_signed, search_keyword, yen
from ..units import UnitResult, unit_text
from ..yahoo import SHIPPING_CONDITIONAL, SHIPPING_FREE
from .chart import price_chart, sparkline

NAV_BUILDS = "__builds__"  # ヘッダーの「自作PCの総額」を選択中にする印

# Yahoo!デベロッパーネットワークのクレジット表示（改変禁止・ページ下部に置く）
# https://developer.yahoo.co.jp/attribution/
YAHOO_CREDIT = (
    "<!-- Begin Yahoo! JAPAN Web Services Attribution Snippet -->\n"
    '<span style="margin:15px 15px 15px 15px"><a href="https://developer.yahoo.co.jp/sitemap/">'
    "Web Services by Yahoo! JAPAN</a></span>\n"
    "<!-- End Yahoo! JAPAN Web Services Attribution Snippet -->"
)

SPONSORED = 'target="_blank" rel="sponsored noopener"'


class Linker:
    """ページの場所からの相対リンクを作る（どの公開URL・ローカルでも壊れない）。"""

    def __init__(self, page: str, *, site_url: str, pretty: bool = True, absolute: bool = False):
        self.page = page
        self.dir = page.rstrip("/") if page.endswith("/") or page == "" else posixpath.dirname(page)
        self.site_url = site_url
        self.pretty = pretty
        self.absolute = absolute

    def __call__(self, target: str) -> str:
        if self.absolute:
            return self.abs(target)
        is_dir = target == "" or target.endswith("/")
        rel = posixpath.relpath(target.rstrip("/") or ".", self.dir or ".")
        if is_dir:
            tail = "" if self.pretty else "index.html"
            return ("./" if self.pretty else "index.html") if rel == "." else f"{rel}/{tail}"
        return rel

    def abs(self, target: str) -> str:
        return self.site_url + target


@dataclass
class Site:
    settings: Settings
    products: dict[str, dict]
    stats: dict[str, Stats]
    offers: dict[str, list[dict]]
    latest: date | None
    updated_at: datetime
    pretty: bool
    demo: bool
    css_version: str
    specs: dict[str, dict] = field(default_factory=dict)
    builds: list[BuildResult] = field(default_factory=list)
    units: dict[str, UnitResult] = field(default_factory=dict)

    def linker(self, page: str, absolute: bool = False) -> Linker:
        return Linker(page, site_url=self.settings.site_url, pretty=self.pretty, absolute=absolute)

    def in_category(self, slug: str) -> list[str]:
        jans = [j for j, p in self.products.items() if p.get("category") == slug and j in self.stats]
        return sorted(jans, key=lambda j: (not self.stats[j].available, -int(self.products[j].get("popularity", 0)), j))

    def drops(self, slug: str | None = None) -> list[str]:
        jans = [
            j for j, s in self.stats.items()
            if s.is_drop(self.latest) and (slug is None or self.products[j].get("category") == slug)
        ]
        return sorted(jans, key=lambda j: (self.stats[j].change_pct, j))

    def new_lows(self) -> list[str]:
        jans = [j for j, s in self.stats.items() if s.new_low and s.is_fresh(self.latest)]
        return sorted(jans, key=lambda j: (self.stats[j].change_pct or 0, j))

    def indexable(self, jan: str) -> bool:
        s = self.stats[jan]
        return not self.demo and s.days >= self.settings.index_min_days

    def build_indexable(self, r: BuildResult) -> bool:
        return not self.demo and r.stats.days >= self.settings.index_min_days

    def unit_indexable(self, u: UnitResult) -> bool:
        return not self.demo and any(g.entries and g.stats.days >= self.settings.index_min_days for g in u.groups)

    def unit_word(self, slug: str) -> str:
        u = self.units.get(slug)
        return f"1{u.unit}あたり" if u else ""


# ---------------------------------------------------------------------------
# 部品
# ---------------------------------------------------------------------------

def updated_text(site: Site) -> str:
    t = site.updated_at
    return f"{jp_date(t.date(), weekday=True)} {t.hour}:{t.minute:02d}"


def badge(s: Stats) -> str:
    cls = {"good": " badge-good", "warn": " badge-warn"}.get(s.signal_role, "")
    return f'<span class="badge{cls}"><span aria-hidden="true">{s.signal_icon}</span>{esc(s.signal_label)}</span>'


def delta(s: Stats, prefix: str = "") -> str:
    if s.change is None or s.change_pct is None or not s.available:
        return ""
    if s.change < 0:
        cls, icon = "down", "▼"
    elif s.change > 0:
        cls, icon = "up", "▲"
    else:
        return f'<span class="delta flat">{prefix}変化なし</span>'
    return f'<span class="delta {cls}">{prefix}{icon}{yen(abs(s.change))}（{pct_signed(s.change_pct)}）</span>'


def product_image(p: dict, size: int) -> str:
    if not p.get("image"):
        return '<span class="noimg"></span>'
    return (
        f'<img src="{esc(p["image"])}" alt="" width="{size}" height="{size}" loading="lazy" '
        f'decoding="async" referrerpolicy="no-referrer">'
    )


def card(site: Site, L: Linker, jan: str, mode: str = "normal") -> str:
    p, s = site.products[jan], site.stats[jan]
    if not s.available:
        price = '<span class="price">在庫なし</span>'
    elif mode == "drop" and s.prev is not None:
        price = f'<span class="price">{yen(s.current)}</span><span class="was">{yen(s.prev)}</span>{delta(s)}'
    else:
        price = f'<span class="price">{yen(s.current)}</span>{delta(s)}'
    spark = sparkline([v for _, v in s.observed[-30:]])
    return (
        f'<li class="card"><a href="{L(f"p/{jan}/")}">{product_image(p, 64)}'
        f'<span class="card-name">{esc(p["name"])}</span>'
        f'<span class="card-price">{price}</span>'
        f'<span class="card-foot">{badge(s)}{spark}</span></a></li>'
    )


def cards(site: Site, L: Linker, jans: list[str], mode: str = "normal") -> str:
    return '<ul class="cards">' + "".join(card(site, L, j, mode) for j in jans) + "</ul>"


def crumbs(L: Linker, trail: list[tuple[str, str | None]]) -> str:
    parts = []
    for label, target in trail:
        parts.append(f'<a href="{L(target)}">{esc(label)}</a>' if target is not None else esc(label))
    return '<nav class="crumbs" aria-label="パンくずリスト">' + " › ".join(parts) + "</nav>"


def breadcrumb_ld(L: Linker, trail: list[tuple[str, str]]) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": label, "item": L.abs(target)}
            for i, (label, target) in enumerate(trail)
        ],
    }


def _ld_script(obj: dict) -> str:
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f'<script type="application/ld+json">{text}</script>'


def layout(site: Site, L: Linker, *, title: str, description: str, body: str, noindex: bool = False,
           jsonld: list[dict] = (), og_image: str = "", chart: bool = False, current_cat: str | None = None,
           full_title: bool = False) -> str:
    st = site.settings
    page_title = title if full_title else f"{title}｜{st.site_name}"
    head = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{esc(page_title)}</title>",
        f'<meta name="description" content="{esc(description)}">',
        f'<link rel="canonical" href="{esc(L.abs(L.page))}">',
        f'<meta property="og:title" content="{esc(page_title)}">',
        f'<meta property="og:description" content="{esc(description)}">',
        f'<meta property="og:url" content="{esc(L.abs(L.page))}">',
        f'<meta property="og:site_name" content="{esc(st.site_name)}">',
        '<meta property="og:type" content="website">',
        '<meta name="twitter:card" content="summary">',
        '<meta name="color-scheme" content="light dark">',
        f'<link rel="icon" href="{L("assets/favicon.svg")}" type="image/svg+xml">',
        f'<link rel="stylesheet" href="{L("assets/style.css")}?v={site.css_version}">',
        f'<link rel="alternate" type="application/atom+xml" title="{esc(st.site_name)} 値下がり速報" href="{L("feed.xml")}">',
    ]
    if og_image:
        head.append(f'<meta property="og:image" content="{esc(og_image)}">')
    if noindex or site.demo:
        head.append('<meta name="robots" content="noindex,follow">')
    if st.google_site_verification and not site.demo:
        head.append(f'<meta name="google-site-verification" content="{esc(st.google_site_verification)}">')
    head.extend(_ld_script(o) for o in jsonld)
    if st.extra_head_html and not site.demo:
        head.append(st.extra_head_html)

    current = ' aria-current="page"'
    nav = "".join(
        f'<a href="{L(f"c/{c.slug}/")}"{current if c.slug == current_cat else ""}>{esc(c.name)}</a>'
        for c in st.categories
    )
    if site.builds:
        mark = current if current_cat == NAV_BUILDS else ""
        nav = f'<a class="nav-key" href="{L("builds/")}"{mark}>自作PCの総額</a>' + nav
    extra_links = f'<a href="{L("builds/")}">自作PCの総額トラッカー</a>' if site.builds else ""
    extra_links += "".join(
        f'<a href="{L(f"units/{slug}/")}">{esc(u.category.name)}の容量単価</a>' for slug, u in site.units.items()
    )
    demo = (
        '<p class="demo-banner">これはデモ表示です。価格・ショップ・在庫はすべて架空のデータです（実在の型番を含む商品名でも、価格は架空です）。</p>'
        if site.demo else ""
    )
    amazon_note = (
        "<p class=\"small muted\">Amazonのアソシエイトとして、当サイトは適格販売により収入を得ています。</p>"
        if st.amazon_tag else ""
    )
    contact = f' <a href="{esc(st.contact_url)}">お問い合わせ</a>' if st.contact_url else ""
    script = f'<script src="{L("assets/chart.js")}?v={site.css_version}" defer></script>' if chart else ""
    year = site.updated_at.year
    return f"""<!doctype html>
<html lang="ja">
<head>
{chr(10).join(head)}
</head>
<body>
{demo}<p class="pr">【PR】当サイトの商品リンクには広告（アフィリエイトリンク）が含まれます。価格は取得時点のもので、変わっていることがあります。</p>
<header class="site-header"><div class="wrap">
<a class="brand" href="{L('')}">{esc(st.site_name)}</a>
<nav class="cats" aria-label="カテゴリ">{nav}</nav>
</div></header>
<main class="wrap">
{body}
</main>
<footer class="site-footer"><div class="wrap">
<nav aria-label="サイト情報">{extra_links}<a href="{L('drops/')}">値下がりランキング</a><a href="{L('about/')}">このサイトについて</a><a href="{L('privacy/')}">プライバシーポリシー・広告について</a><a href="{L('feed.xml')}">値下がり速報（RSS）</a>{contact}</nav>
<p class="small muted">最終更新：{updated_text(site)}。価格は各ショップの販売価格（税込）を自動で取得したもので、送料・ポイント・クーポンは含みません。購入前に必ずリンク先でご確認ください。</p>
{amazon_note}<p>{YAHOO_CREDIT}</p>
<p class="small muted">© {year} {esc(st.operator or st.site_name)}</p>
</div></footer>
{script}
</body>
</html>
"""


# ---------------------------------------------------------------------------
# ページ
# ---------------------------------------------------------------------------

def render_home(site: Site) -> str:
    from .tracker import build_cards, unit_summary_rows  # tracker は pages の部品を使うので、ここで読み込む

    st = site.settings
    L = site.linker("")
    drops = site.drops()
    lows = site.new_lows()
    tracked = len(site.stats)
    recent_cut = site.latest.toordinal() - 7 if site.latest else 0
    newcomers = sorted(
        (j for j, p in site.products.items()
         if j in site.stats and p.get("added") and date.fromisoformat(p["added"]).toordinal() > recent_cut),
        key=lambda j: -int(site.products[j].get("popularity", 0)),
    )

    parts = [
        '<section class="hero">',
        f"<h1>{esc(st.site_name)}</h1>",
        f"<p>{esc(st.tagline)}</p>",
        f'<p class="small muted">最終更新：{updated_text(site)} ・ {tracked:,}商品の価格を記録中</p>',
        "</section>",
    ]
    if not site.stats:
        parts.append('<p class="notice">まだ価格データがありません。毎朝の自動更新でデータがたまると、ここに値下がり情報が並びます。</p>')
    if site.builds and site.stats:
        parts.append(
            '<div class="section-head"><h2>自作PCの総額（今日）</h2>'
            f'<a href="{L("builds/")}">総額トラッカーを見る →</a></div>'
            '<p class="small muted">定番の構成を、主要パーツ（CPU・マザーボード・メモリ・SSD・グラボ・電源）の今日の最安値で揃えたときの合計です。</p>'
        )
        parts.append(build_cards(site, L, site.builds))
    units_table = unit_summary_rows(site, L)
    if units_table:
        parts.append("<h2>容量単価の最安（今日）</h2>")
        parts.append('<p class="small muted">最安値を容量で割った「1TB（1GB）あたりの価格」がいちばん安い商品です。</p>')
        parts.append(units_table)
    if drops:
        parts.append(
            f'<div class="section-head"><h2>今日の値下がり（{len(drops)}件）</h2>'
            f'<a href="{L("drops/")}">すべて見る →</a></div>'
        )
        parts.append(cards(site, L, drops[:12], "drop"))
    elif site.stats:
        parts.append('<h2>今日の値下がり</h2><p class="muted">前回の記録から大きく値下がりした商品はありませんでした。</p>')
    shown = set(drops[:12])
    lows_rest = [j for j in lows if j not in shown]
    if lows_rest:
        parts.append(f"<h2>記録開始以来の最安値を更新（{len(lows)}件）</h2>")
        if shown & set(lows):
            parts.append('<p class="small muted">上の「今日の値下がり」に載せた商品は省いています。</p>')
        parts.append(cards(site, L, lows_rest[:12]))

    tiles = []
    for c in st.categories:
        n = len(site.in_category(c.slug))
        d = len(site.drops(c.slug))
        extra = f"・今日の値下がり {d}件" if d else ""
        tiles.append(
            f'<li><a href="{L(f"c/{c.slug}/")}"><strong>{esc(c.name)}</strong>'
            f'<span class="small muted">{n}商品{extra}</span></a></li>'
        )
    parts.append('<h2>カテゴリから探す</h2><ul class="cat-tiles">' + "".join(tiles) + "</ul>")
    if newcomers and len(newcomers) < tracked:
        parts.append("<h2>新しく記録を始めた商品</h2>")
        parts.append(cards(site, L, newcomers[:8]))
    parts.append(
        '<h2>このサイトについて</h2><p>通販サイトの最安値を毎朝自動で調べて記録し、定番構成の総額・容量単価・商品ごとの値動きをグラフにしています。'
        "「いまの価格は安いのか」を、過去の記録と比べて判断する材料にしてください。"
        f'<a href="{L("about/")}">データの集め方と「買い時の目安」の決め方</a></p>'
    )
    description = f"{st.tagline} {tracked:,}商品の最安値を毎日更新。"
    return layout(
        site, L, title=f"{st.site_name}｜自作PCの総額と容量単価を毎日記録", full_title=True,
        description=description[:160], body="\n".join(parts),
        jsonld=[{"@context": "https://schema.org", "@type": "WebSite", "name": st.site_name, "url": L.abs("")}],
    )


def render_category(site: Site, cat: Category) -> str:
    L = site.linker(f"c/{cat.slug}/")
    jans = site.in_category(cat.slug)
    drops = site.drops(cat.slug)
    parts = [
        crumbs(L, [("ホーム", ""), (cat.name, None)]),
        f"<h1>{esc(cat.name)}の最安値・価格推移</h1>",
        f"<p>{esc(cat.description)}</p>" if cat.description else "",
        f'<p class="small muted">{len(jans)}商品を記録中 ・ 最終更新：{updated_text(site)}</p>',
    ]
    if cat.slug in site.units:
        parts.append(
            f'<p><a href="{L(f"units/{cat.slug}/")}">{esc(cat.name)}の容量単価ランキング'
            f"（{site.unit_word(cat.slug)}の価格が安い順）を見る →</a></p>"
        )
    if drops:
        parts.append(f"<h2>今日値下がりした{esc(cat.name)}（{len(drops)}件）</h2>")
        parts.append(cards(site, L, drops[:12], "drop"))
    parts.append(f"<h2>{esc(cat.name)}の一覧（人気順）</h2>")
    parts.append(cards(site, L, jans) if jans else '<p class="muted">まだ記録した商品がありません。</p>')
    trail = [("ホーム", ""), (cat.name, f"c/{cat.slug}/")]
    return layout(
        site, L, title=f"{cat.name}の最安値・価格推移一覧",
        description=f"{cat.name}の通販最安値を毎日記録。{len(jans)}商品の価格推移グラフと、今日値下がりした商品をまとめています。",
        body="\n".join(parts), current_cat=cat.slug, noindex=not jans,
        jsonld=[breadcrumb_ld(L, trail)],
    )


def _shipping(code: int) -> str:
    return {SHIPPING_FREE: "送料無料", SHIPPING_CONDITIONAL: "条件付き送料無料"}.get(code, "送料別")


def render_product(site: Site, jan: str) -> str:
    st = site.settings
    p, s = site.products[jan], site.stats[jan]
    cat = st.category(p.get("category", "")) or Category(slug=p.get("category", ""), name=p.get("category", ""))
    L = site.linker(f"p/{jan}/")
    name = p["name"]
    offers = site.offers.get(jan, []) if s.available else []
    keyword = search_keyword(name, p.get("brand", ""))

    buttons = []
    if offers:
        best = offers[0]
        buttons.append(
            f'<a class="btn btn-primary" href="{esc(yahoo_item(best["url"], st))}" {SPONSORED}>'
            f'最安値のショップで見る<small>（{esc(best.get("shop") or "Yahoo!ショッピング")}）</small></a>'
        )
    r = rakuten_search(keyword, st)
    if r:
        buttons.append(f'<a class="btn" href="{esc(r)}" {SPONSORED}>楽天市場で探す</a>')
    a = amazon_search(keyword, st)
    if a:
        buttons.append(f'<a class="btn" href="{esc(a)}" {SPONSORED}>Amazonで探す</a>')

    if s.available:
        price_box = (
            f'<div class="price-label">通販最安値（{jp_date(s.current_date)}時点・税込）</div>'
            f'<div class="price-hero">{s.current:,}<small>円</small></div>'
            f'<div class="price-sub">{badge(s)}{delta(s, "前回比 ")}</div>'
        )
    else:
        last = f"最後に確認できた最安値：{yen(s.current)}（{jp_date(s.current_date)}）" if s.current else ""
        price_box = (
            '<div class="price-label">通販最安値</div><div class="price-hero">在庫なし</div>'
            f'<div class="price-sub">{badge(s)}<span class="small muted">{last}</span></div>'
        )

    meta = []
    if p.get("brand"):
        meta.append(f"メーカー：{esc(p['brand'])}")
    meta.append(f'カテゴリ：<a href="{L(f"c/{cat.slug}/")}">{esc(cat.name)}</a>')
    meta.append(f"JAN：{esc(jan)}")

    image_box = f'<div class="product-image">{product_image(p, 220)}</div>' if p.get("image") else ""
    head = (
        f'<div class="product-head{"" if image_box else " no-image"}">{image_box}'
        f'<div><h1>{esc(name)}</h1><p class="meta">{" ・ ".join(meta)}</p>'
        f'<div class="price-box">{price_box}</div>'
        f'<div class="cta">{"".join(buttons)}</div></div></div>'
    )

    summary = "".join(f"<p>{esc(t)}</p>" for t in summary_sentences(name, s))
    chart = price_chart(s.rows[-365:], caption="1日1回、その日の最安値を記録しています。線が途切れている日は在庫のあるショップが見つからなかった日です。")

    stats_items = []
    if s.low is not None:
        stats_items.append(("記録開始以来の最安値", yen(s.low), jp_date(s.low_date)))
        stats_items.append(("記録開始以来の最高値", yen(s.high), jp_date(s.high_date)))
    if s.avg30 is not None:
        stats_items.append(("直近30日の平均", yen(s.avg30), ""))
        stats_items.append(("直近7日の平均", yen(s.avg7), ""))
    stats_items.append(("記録した日数", f"{s.days}日", f"{jp_date(s.first_date)}から" if s.first_date else ""))
    if s.available:
        stats_items.append(("在庫のあるショップ", f"{s.offers}店", "新品・JANコード一致"))
    unit = site.units.get(cat.slug)
    ranked = unit.rank_of(jan) if unit else None
    if ranked:
        group, rank, entry = ranked
        stats_items.append(
            (f"1{unit.unit}あたりの価格", unit_text(entry.value),
             f"容量{size_text(entry.capacity_gb)}で計算・{len(group.entries)}商品中{rank}位")
        )
    stats_html = '<dl class="stats">' + "".join(
        f"<div><dt>{esc(k)}</dt><dd>{esc(v)}{f'<small>{esc(sub)}</small>' if sub else ''}</dd></div>"
        for k, v, sub in stats_items
    ) + "</dl>"

    in_builds = [
        f'<a href="{L(f"builds/{r.build.slug}/")}">{esc(r.build.name)}</a>の{esc(part.role)}'
        for r in site.builds if r.today
        for part, pick in zip(r.build.parts, r.today.picks) if pick.jan == jan
    ]
    parts = [
        crumbs(L, [("ホーム", ""), (cat.name, f"c/{cat.slug}/"), (name, None)]),
        f"<article>{head}",
        f'<p class="notice">今日の最安の組み合わせとして、{"、".join(in_builds)}に選ばれています。</p>' if in_builds else "",
        f'<h2>価格推移</h2>{chart}<div class="summary">{summary}</div>',
        f"<h2>価格のまとめ</h2>{stats_html}",
    ]
    if ranked:
        parts.append(
            f'<p><a href="{L(f"units/{cat.slug}/")}">{esc(cat.name)}の容量単価ランキングでほかの商品と比べる →</a></p>'
        )

    if offers:
        rows = []
        for o in offers:
            rate = f"★{o['shop_rate']:.2f}（{o['shop_reviews']:,}件）" if o.get("shop_reviews") else "—"
            rows.append(
                f'<tr><td class="name">{esc(o.get("shop") or "ショップ")}</td><td class="r">{yen(o["price"])}</td>'
                f"<td>{_shipping(o.get('shipping', 1))}</td><td class=\"r\">{rate}</td>"
                f'<td><a href="{esc(yahoo_item(o["url"], st))}" {SPONSORED}>ショップで見る</a></td></tr>'
            )
        parts.append(
            "<h2>ショップ別の価格（安い順）</h2>"
            '<div class="table-wrap"><table><thead><tr><th>ショップ（Yahoo!ショッピング）</th><th class="r">価格</th>'
            '<th>送料</th><th class="r">ショップ評価</th><th><span class="sr">リンク</span></th></tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table></div>"
            f'<p class="small muted">{jp_date(s.current_date)}時点の上位{len(offers)}店。ポイント・クーポンによる値引きは含みません。</p>'
        )

    # 日別の表（グラフの数値をそのまま読める表）
    chron, prev = [], None
    for r in s.rows[-15:]:
        diff = None if r.min is None or prev is None else r.min - prev
        chron.append((r, diff))
        if r.min is not None:
            prev = r.min
    day_rows = []
    for r, diff in reversed(chron[-14:]):
        d = date.fromisoformat(r.date)
        if r.min is None:
            day_rows.append(f'<tr><td>{jp_date(d, weekday=True, year=False)}</td><td class="r">在庫なし</td><td class="r">—</td><td class="r">0</td></tr>')
            continue
        dtxt = "—" if diff is None else ("±0" if diff == 0 else (f"−{abs(diff):,}" if diff < 0 else f"+{diff:,}"))
        day_rows.append(
            f'<tr><td>{jp_date(d, weekday=True, year=False)}</td><td class="r">{yen(r.min)}</td>'
            f'<td class="r">{dtxt}</td><td class="r">{r.offers}</td></tr>'
        )
    parts.append(
        "<h2>日ごとの最安値（直近14日）</h2>"
        '<div class="table-wrap"><table><thead><tr><th>日付</th><th class="r">最安値</th><th class="r">前回比（円）</th>'
        f'<th class="r">ショップ数</th></tr></thead><tbody>{"".join(day_rows)}</tbody></table></div>'
    )

    if s.current is not None:
        related = [
            j for j in site.in_category(cat.slug)
            if j != jan and site.stats[j].available
        ]
        related.sort(key=lambda j: (abs(site.stats[j].current - s.current), j))
        if related:
            parts.append(f"<h2>近い価格帯の{esc(cat.name)}</h2>")
            parts.append(cards(site, L, related[:6]))
    parts.append("</article>")

    if s.available:
        desc = (
            f"{name}の通販最安値は{yen(s.current)}（{jp_date(s.current_date)}時点）。"
            f"{s.days}日分の価格推移グラフ、記録開始以来の最安値{yen(s.low)}、ショップ別の価格を毎日更新しています。"
        )
    else:
        desc = f"{name}の価格推移グラフ。{s.days}日分の最安値の記録と、記録開始以来の最安値{yen(s.low)}を掲載しています。"

    jsonld = [breadcrumb_ld(L, [("ホーム", ""), (cat.name, f"c/{cat.slug}/"), (name, f"p/{jan}/")])]
    if s.available and offers:
        product_ld = {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": name,
            "url": L.abs(f"p/{jan}/"),
            ("gtin13" if len(jan) == 13 else "gtin8"): jan,
            "offers": {
                "@type": "AggregateOffer",
                "priceCurrency": "JPY",
                "lowPrice": s.current,
                "highPrice": max(o["price"] for o in offers),
                "offerCount": s.offers,
            },
        }
        if p.get("image"):
            product_ld["image"] = [p["image"]]
        if p.get("brand"):
            product_ld["brand"] = {"@type": "Brand", "name": p["brand"]}
        jsonld.append(product_ld)

    return layout(
        site, L, title=f"{name} の最安値と価格推移", description=desc[:160], body="\n".join(parts),
        noindex=not site.indexable(jan), jsonld=jsonld, og_image=p.get("image", ""), chart=True,
        current_cat=cat.slug,
    )


def render_drops(site: Site) -> str:
    L = site.linker("drops/")
    drops = site.drops()
    parts = [
        crumbs(L, [("ホーム", ""), ("値下がりランキング", None)]),
        "<h1>今日の値下がりランキング</h1>",
        f"<p>前回の記録から{DROP_MIN_PCT:g}%以上（かつ{DROP_MIN_YEN}円以上）安くなった商品を、下がった割合の大きい順に並べています。"
        f'<span class="muted small">（{updated_text(site)}更新）</span></p>',
    ]
    parts.append(cards(site, L, drops[:200], "drop") if drops else '<p class="muted">今日は大きく値下がりした商品はありませんでした。</p>')
    return layout(
        site, L, title="今日の値下がりランキング",
        description=f"前回の記録から大きく値下がりした商品のランキング（{len(drops)}件）。毎朝自動で更新しています。",
        body="\n".join(parts),
    )


def render_about(site: Site) -> str:
    st = site.settings
    L = site.linker("about/")
    cats = "、".join(c.name for c in st.categories)
    contact = (
        f'<p>ご意見・誤りのご指摘は<a href="{esc(st.contact_url)}">こちら</a>からお寄せください。</p>'
        if st.contact_url else ""
    )
    trail = crumbs(L, [("ホーム", ""), ("このサイトについて", None)])
    privacy_link = L("privacy/")
    builds_about = (
        f'\n<h2><a href="{L("builds/")}">自作PCの総額</a>の出し方</h2>\n<ul>\n'
        "<li>構成ごとに、パーツの条件（CPUの型番、メモリの規格と容量など）を決めています。</li>\n"
        "<li>商品名から型番・容量などを自動で読み取り、条件に合う商品を候補にします。毎朝、候補の中でその日いちばん安い商品を選んで合計します。</li>\n"
        "<li>どれかのパーツで在庫のある商品が見つからなかった日は、総額を出していません。</li>\n"
        "<li>ケース・CPUクーラー・OS・送料は含みません。おすすめの組み合わせではなく、条件に合う中で最も安い組み合わせです。</li>\n"
        "</ul>\n"
        if site.builds else ""
    )
    units_about = (
        "\n<h2>容量単価の出し方</h2>\n<ul>\n"
        "<li>その日の最安値を、商品名から読み取った容量で割っています（1TB＝1000GBとして計算）。</li>\n"
        "<li>メモリは2枚組などの合計容量で割っています。容量を読み取れなかった商品や、まとめ売りはランキングに入れていません。</li>\n"
        "</ul>\n"
        if site.units else ""
    )
    body = f"""{trail}
<div class="prose">
<h1>このサイトについて</h1>
<p>{esc(st.site_name)}は、通販サイトで売られている商品の最安値を毎日自動で記録し、値動きをグラフで見られるようにしたサイトです。現在は{esc(cats)}の価格を記録しています。</p>

<h2>価格データの集め方</h2>
<ul>
<li>毎朝1回、Yahoo!ショッピングの商品検索APIを使って、商品ごとにJANコード（商品の識別番号）が一致する新品・在庫ありの出品を調べます。</li>
<li>その日に見つかったいちばん安い価格（税込）を「その日の最安値」として記録します。送料・ポイント・クーポンは含みません。</li>
<li>ほかのショップの中央値の半額に満たない出品は、付属品や登録ミスの可能性が高いため除外しています。</li>
<li>在庫のあるショップが見つからなかった日は「在庫なし」として記録し、グラフの線を途切れさせています。</li>
<li>記録する商品は、各カテゴリで人気のある商品から自動で選んでいます。</li>
</ul>
{builds_about}{units_about}
<h2>「買い時の目安」の決め方</h2>
<p>記録した価格だけから機械的に判定しています。将来の値動きを予想するものではありません。</p>
<ul>
<li><strong>記録開始以来の最安値</strong>：14日以上記録している商品で、いまの価格が記録の中でいちばん安い</li>
<li><strong>30日間で最安水準</strong>：直近30日の記録の中でいちばん安い</li>
<li><strong>30日平均より安い</strong>：直近30日の平均より3%以上安い</li>
<li><strong>30日平均より高め</strong>：直近30日の平均より5%以上高い</li>
<li><strong>データ収集中</strong>：記録が7日分たまるまでは判定しません</li>
</ul>

<h2>ご注意</h2>
<ul>
<li>価格や在庫は取得した時点のものです。ショップ側で変わっていることがあるので、購入前に必ずリンク先でご確認ください。</li>
<li>当サイトの情報の正確さは保証できません。当サイトの情報を利用して生じた損害について、責任を負いかねます。</li>
<li>商品へのリンクの多くはアフィリエイトリンク（広告）です。詳しくは<a href="{privacy_link}">プライバシーポリシー・広告について</a>をご覧ください。</li>
</ul>

<h2>運営者</h2>
<p>{esc(st.operator or st.site_name)}</p>
{contact}
</div>"""
    return layout(site, L, title="このサイトについて",
                  description=f"{st.site_name}の価格データの集め方と、買い時の目安の決め方について。", body=body)


def render_privacy(site: Site) -> str:
    st = site.settings
    L = site.linker("privacy/")
    programs = ["バリューコマース（Yahoo!ショッピング）"]
    if st.rakuten_affiliate_id:
        programs.append("楽天アフィリエイト")
    if st.amazon_tag:
        programs.append("Amazonアソシエイト・プログラム")
    amazon = (
        "<p>当サイトは、Amazon.co.jpを宣伝しリンクすることによってサイトが紹介料を獲得できる手段を提供することを目的に設定された"
        "アフィリエイトプログラムである、Amazonアソシエイト・プログラムの参加者です。"
        "Amazonのアソシエイトとして、当サイトは適格販売により収入を得ています。</p>"
        if st.amazon_tag else ""
    )
    trail = crumbs(L, [("ホーム", ""), ("プライバシーポリシー・広告について", None)])
    program_names = "、".join(programs)
    body = f"""{trail}
<div class="prose">
<h1>プライバシーポリシー・広告について</h1>

<h2>広告（アフィリエイト）について</h2>
<p>当サイトは、{esc(program_names)}などのアフィリエイトプログラムを利用しています。当サイト内のリンクを経由して商品が購入されると、当サイトに紹介料が支払われることがあります。紹介料の有無によって、掲載する価格や並び順を変えることはありません。並び順は価格や人気などの決まった基準で自動的に決めています。</p>
{amazon}
<h2>Cookie（クッキー）について</h2>
<p>アフィリエイトプログラムの提供事業者は、リンク経由の購入を計測するためにCookieを使用することがあります。Cookieはブラウザの設定で無効にできます。</p>

<h2>アクセス解析について</h2>
<p>当サイトでは、サイトの改善のためにアクセス解析ツールを使用することがあります。これらのツールはCookie等を利用して匿名のアクセス情報を収集しますが、個人を特定する情報は含みません。</p>

<h2>個人情報について</h2>
<p>当サイトには会員登録や入力フォームはなく、当サイトが訪問者の氏名・連絡先などの個人情報を取得することはありません。</p>

<h2>免責事項</h2>
<p>当サイトに掲載している価格・在庫などの情報は、取得した時点のものです。正確さには注意していますが、内容を保証するものではありません。商品の購入はリンク先のショップの案内に従い、ご自身の判断で行ってください。</p>

<h2>改定</h2>
<p>このページの内容は、必要に応じて予告なく変更することがあります。</p>
</div>"""
    return layout(site, L, title="プライバシーポリシー・広告について",
                  description=f"{st.site_name}のプライバシーポリシーと、アフィリエイト広告の利用について。", body=body)


def render_404(site: Site) -> str:
    L = site.linker("404.html", absolute=True)
    body = (
        "<h1>ページが見つかりません</h1>"
        "<p>お探しのページは移動したか、記録を終了した可能性があります。</p>"
        f'<p><a href="{L("")}">トップページへ</a></p>'
    )
    return layout(site, L, title="ページが見つかりません", description="ページが見つかりません。", body=body, noindex=True)
