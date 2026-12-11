"""自作PCの総額トラッカーと、容量単価ランキングのページ。"""

from __future__ import annotations

from datetime import date, timedelta
from html import escape as esc

from ..affiliate import yahoo_item
from ..builds import BuildResult, Change, describe_part
from ..specs import size_text
from ..textutil import jp_date, pct_signed, yen, yen_signed
from ..units import UnitGroup, UnitResult, unit_text
from .chart import price_chart, sparkline
from .pages import NAV_BUILDS, SPONSORED, Linker, Site, badge, breadcrumb_ld, crumbs, delta, layout, updated_text

BUILD_NOTE = (
    "ケース・CPUクーラー・OS・送料は含みません。価格はYahoo!ショッピングで見つかった最安値（税込）で、"
    "ほかの通販サイトのほうが安いこともあります。条件に合う商品の中からその日いちばん安いものを機械的に選んでいるため、"
    "おすすめの組み合わせという意味ではありません。"
)


def _signed_cell(diff: int | None) -> str:
    if diff is None:
        return '<td class="r muted">—</td>'
    cls = "down" if diff < 0 else "up" if diff > 0 else "flat"
    return f'<td class="r"><span class="delta {cls}">{"±0円" if diff == 0 else yen_signed(diff)}</span></td>'


def change_html(c: Change | None) -> str:
    if c is None:
        return ""
    if c.diff == 0:
        return f'<span class="delta flat">{c.label}から変化なし</span>'
    cls, icon = ("down", "▼") if c.diff < 0 else ("up", "▲")
    return f'<span class="delta {cls}">{c.label}から {icon}{yen(abs(c.diff))}（{pct_signed(c.pct)}）</span>'


def _offer_link(site: Site, jan: str, text: str = "ショップで見る") -> str:
    offers = site.offers.get(jan) or []
    if not offers or not site.stats[jan].is_fresh(site.latest):
        return ""
    return f'<a href="{esc(yahoo_item(offers[0]["url"], site.settings))}" {SPONSORED}>{text}</a>'


# ---------------------------------------------------------------------------
# 自作PCの総額
# ---------------------------------------------------------------------------

def build_card(site: Site, L: Linker, r: BuildResult) -> str:
    if r.today:
        price = f'<span class="price">{yen(r.today.total)}</span>{change_html(r.change(30))}'
    elif r.last:
        price = (
            '<span class="price">今日は算出できず</span>'
            f'<span class="small muted">最後にそろった{jp_date(r.last.date, year=False)}：{yen(r.last.total)}</span>'
        )
    else:
        price = '<span class="price">データ収集中</span>'
    foot = (badge(r.stats) + sparkline([v for _, v in r.stats.observed[-60:]])) if r.days else ""
    return (
        f'<li class="card card-build"><a href="{L(f"builds/{r.build.slug}/")}">'
        f'<span class="card-name">{esc(r.build.name)}</span>'
        f'<span class="card-price">{price}</span>'
        f'<span class="card-foot">{foot}</span></a></li>'
    )


def build_cards(site: Site, L: Linker, results: list[BuildResult]) -> str:
    return '<ul class="cards">' + "".join(build_card(site, L, r) for r in results) + "</ul>"


def build_sentences(r: BuildResult, c30: Change | None) -> list[str]:
    out = []
    t = r.today
    if t:
        out.append(
            f"{jp_date(t.date)}時点で、この構成の主要パーツ{len(t.picks)}点をYahoo!ショッピングのその日の最安値で揃えると、"
            f"総額は{yen(t.total)}です。"
        )
    elif r.last:
        out.append(
            f"今日は{'・'.join(r.missing_today)}の在庫が見つからず、総額を出せませんでした。"
            f"最後にそろった{jp_date(r.last.date)}の総額は{yen(r.last.total)}です。"
        )
    else:
        out.append("まだ全パーツの価格がそろっていません。毎朝の更新で候補の商品が集まると、ここに総額が出ます。")
        return out
    if c30:
        if c30.diff == 0:
            out.append(f"{c30.label}（{jp_date(c30.base.date)}）と同じ金額です。")
        else:
            word = "上がりました" if c30.diff > 0 else "下がりました"
            out.append(
                f"{c30.label}（{jp_date(c30.base.date)}）の{yen(c30.base.total)}から"
                f"{yen(abs(c30.diff))}（{pct_signed(c30.pct)}）{word}。"
            )
        i = max(range(len(c30.part_diffs)), key=lambda k: abs(c30.part_diffs[k]))
        d = c30.part_diffs[i]
        if d:
            out.append(f"いちばん大きく{'上がった' if d > 0 else '下がった'}のは{r.build.parts[i].role}で、{yen_signed(d)}です。")
    s = r.stats
    if s.days >= 2 and s.low is not None:
        out.append(
            f"記録を始めた{jp_date(s.first_date)}以降の最安は{yen(s.low)}（{jp_date(s.low_date)}）、"
            f"最高は{yen(s.high)}（{jp_date(s.high_date)}）です。"
        )
    return out


def render_build(site: Site, r: BuildResult) -> str:
    b = r.build
    L = site.linker(f"builds/{b.slug}/")
    t = r.today
    c30 = r.change(30)

    if t:
        box = (
            f'<div class="price-label">主要パーツの総額（{jp_date(t.date)}時点・税込）</div>'
            f'<div class="price-hero">{t.total:,}<small>円</small></div>'
            f'<div class="price-sub">{badge(r.stats)}{delta(r.stats, "前回比 ")}{change_html(c30)}</div>'
        )
    else:
        last = f"最後にそろった{jp_date(r.last.date)}の総額：{yen(r.last.total)}" if r.last else "データ収集中"
        box = (
            '<div class="price-label">主要パーツの総額</div><div class="price-hero">—</div>'
            f'<div class="price-sub"><span class="small muted">{esc(last)}</span></div>'
        )

    day = t or r.last
    rows = []
    for i, part in enumerate(b.parts):
        n = len(r.candidates[i])
        pick = day.picks[i] if day else None
        if pick is None:
            rows.append(
                f'<tr><th scope="row">{esc(part.role)}</th><td class="name muted">条件に合う商品の価格がまだそろっていません'
                f"<small>候補 {n}商品</small></td>"
                '<td class="r">—</td><td class="r">—</td><td></td></tr>'
            )
            continue
        p = site.products[pick.jan]
        rows.append(
            f'<tr><th scope="row">{esc(part.role)}</th>'
            f'<td class="name"><a href="{L(f"p/{pick.jan}/")}">{esc(p["name"])}</a>'
            f"<small>条件に合う{n}商品の中で最安</small></td>"
            f'<td class="r">{yen(pick.price)}</td>{_signed_cell(c30.part_diffs[i] if c30 else None)}'
            f"<td>{_offer_link(site, pick.jan) if t else ''}</td></tr>"
        )
    diff_head = f"{c30.label}から" if c30 else "前との差"
    total_row = (
        f'<tr><th scope="row">合計</th><td></td><td class="r">{yen(day.total)}</td>'
        f"{_signed_cell(c30.diff if c30 else None)}<td></td></tr>"
        if day else ""
    )
    when = f"（{jp_date(day.date)}時点）" if day else ""
    table = (
        f"<h2>{'今日' if t else '最後にそろった日'}の最安の組み合わせ{when}</h2>"
        '<div class="table-wrap"><table class="parts"><thead><tr><th>パーツ</th><th>商品</th><th class="r">最安値</th>'
        f'<th class="r">{esc(diff_head)}</th><th><span class="sr">リンク</span></th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody><tfoot>{total_row}</tfoot></table></div>"
        f'<p class="small muted">{BUILD_NOTE}</p>'
    )

    s = r.stats
    stats_items = []
    if s.low is not None:
        stats_items += [
            ("記録開始以来の最安", yen(s.low), jp_date(s.low_date)),
            ("記録開始以来の最高", yen(s.high), jp_date(s.high_date)),
        ]
    if s.avg30 is not None:
        stats_items.append(("直近30日の平均", yen(s.avg30), ""))
    stats_items.append(("総額を出せた日数", f"{s.days}日", f"{jp_date(s.first_date)}から" if s.first_date else ""))
    stats_html = '<dl class="stats">' + "".join(
        f"<div><dt>{esc(k)}</dt><dd>{esc(v)}{f'<small>{esc(sub)}</small>' if sub else ''}</dd></div>"
        for k, v, sub in stats_items
    ) + "</dl>"

    conds = "".join(
        f"<div><dt>{esc(part.role)}</dt><dd>{esc(describe_part(part))}</dd></div>" for part in b.parts
    )
    chart = price_chart(
        r.rows[-365:], label="総額の推移グラフ",
        caption="全パーツの価格がそろった日の総額です。線が途切れている日は、どれかのパーツの在庫が見つからなかった日です。",
    )
    others = [o for o in site.builds if o is not r]
    parts = [
        crumbs(L, [("ホーム", ""), ("自作PCの総額", "builds/"), (b.name, None)]),
        f"<article><h1>{esc(b.name)}の総額と価格推移</h1>",
        f"<p>{esc(b.description)}</p>" if b.description else "",
        f'<div class="price-box">{box}</div>',
        '<div class="summary">' + "".join(f"<p>{esc(x)}</p>" for x in build_sentences(r, c30)) + "</div>",
        table,
        f"<h2>総額の推移</h2>{chart}" if chart else "",
        f"<h2>総額のまとめ</h2>{stats_html}",
        f'<h2>この構成の条件</h2><dl class="conds">{conds}</dl>'
        '<p class="small muted">商品名から型番・容量などを自動で読み取り、条件に合う商品を候補にしています。</p>',
        "</article>",
    ]
    if others:
        parts.append("<h2>ほかの構成</h2>" + build_cards(site, L, others))

    if t:
        desc = (
            f"{b.name}を主要パーツの通販最安値で揃えると、{jp_date(t.date)}時点で総額{yen(t.total)}。"
            "パーツごとの価格と、総額の推移グラフを毎日更新しています。"
        )
    else:
        desc = f"{b.name}を主要パーツの通販最安値で揃えたときの総額と、その推移グラフ。毎日更新しています。"
    return layout(
        site, L, title=f"{b.name}の総額と価格推移", description=desc[:160], body="\n".join(parts),
        noindex=not site.build_indexable(r), chart=bool(chart), current_cat=NAV_BUILDS,
        jsonld=[breadcrumb_ld(L, [("ホーム", ""), ("自作PCの総額", "builds/"), (b.name, f"builds/{b.slug}/")])],
    )


def render_builds_index(site: Site) -> str:
    L = site.linker("builds/")
    rows = []
    for r in site.builds:
        c7, c30 = r.change(7), r.change(30)
        rows.append(
            f'<tr><td class="name"><a href="{L(f"builds/{r.build.slug}/")}">{esc(r.build.name)}</a></td>'
            f'<td class="r">{yen(r.today.total) if r.today else "—"}</td>'
            f"{_signed_cell(c7.diff if c7 else None)}{_signed_cell(c30.diff if c30 else None)}"
            f'<td class="r">{yen(r.stats.low)}</td></tr>'
        )
    parts = [
        crumbs(L, [("ホーム", ""), ("自作PCの総額", None)]),
        "<h1>自作PCの総額トラッカー</h1>",
        "<p>定番の構成をいくつか決めておき、CPU・マザーボード・メモリ・SSD・グラフィックボード・電源を、"
        "毎朝その日の通販最安値で揃えたときの総額を記録しています。"
        f'「いま組むといくらかかるのか」「先月より高いのか安いのか」を確かめる材料にしてください。<span class="muted small">（{updated_text(site)}更新）</span></p>',
        build_cards(site, L, site.builds),
        "<h2>構成ごとの比較</h2>"
        '<div class="table-wrap"><table><thead><tr><th>構成</th><th class="r">今日の総額</th>'
        '<th class="r">7日前から</th><th class="r">30日前から</th><th class="r">記録開始以来の最安</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>",
        "<h2>総額の出し方</h2><ul>"
        "<li>構成ごとに、パーツの条件（CPUの型番、メモリの規格と容量など）を決めています。条件は各構成のページに載せています。</li>"
        "<li>毎朝、条件に合う商品それぞれのYahoo!ショッピングでの最安値（税込・新品）を記録し、パーツごとにいちばん安いものを選んで合計します。</li>"
        "<li>どれかのパーツで在庫のある商品が1つも見つからなかった日は、総額を出していません。</li>"
        f"<li>{BUILD_NOTE}</li>"
        "</ul>",
    ]
    return layout(
        site, L, title="自作PCの総額トラッカー（定番構成がいま総額いくらか）",
        description="定番の自作PC構成を、主要パーツの通販最安値で揃えると今いくらかを毎日記録。総額の推移と、値上がり・値下がりしたパーツが分かります。",
        body="\n".join(parts), noindex=not any(site.build_indexable(r) for r in site.builds), current_cat=NAV_BUILDS,
        jsonld=[breadcrumb_ld(L, [("ホーム", ""), ("自作PCの総額", "builds/")])],
    )


# ---------------------------------------------------------------------------
# 容量単価
# ---------------------------------------------------------------------------

def _group_change(g: UnitGroup, days_back: int) -> tuple[date, int | float] | None:
    """最新の最安単価と比べる、days_back 日前（なければ記録開始時）の値。"""
    obs = g.stats.observed
    if not g.stats.available or len(obs) < 2:
        return None
    target = obs[-1][0] - timedelta(days=days_back)
    base = None
    for d, v in obs[:-1]:
        if d > target:
            break
        base = (d, v)
    return base or obs[0]


def unit_summary_rows(site: Site, L: Linker) -> str:
    """トップページ用：カテゴリごとの今日の最安単価。"""
    rows = []
    for slug, u in site.units.items():
        for g in u.groups:
            e = g.best
            if e is None:
                continue
            p = site.products[e.jan]
            label = u.category.name + (f" {g.label}" if g.label else "")
            rows.append(
                f'<tr><td><a href="{L(f"units/{slug}/")}">{esc(label)}</a></td>'
                f'<td class="r">{unit_text(e.value)}<small class="muted">／1{u.unit}</small></td>'
                f'<td class="name"><a href="{L(f"p/{e.jan}/")}">{esc(p["name"])}</a></td></tr>'
            )
    if not rows:
        return ""
    return (
        '<div class="table-wrap"><table><thead><tr><th>種類</th><th class="r">最安の容量単価</th><th>商品</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _ranking_table(site: Site, L: Linker, u: UnitResult, g: UnitGroup, limit: int = 30) -> str:
    word = f"1{u.unit}あたり"
    rows = []
    for i, e in enumerate(g.entries[:limit], start=1):
        p = site.products[e.jan]
        rows.append(
            f'<tr><td class="r">{i}</td><td class="name"><a href="{L(f"p/{e.jan}/")}">{esc(p["name"])}</a></td>'
            f'<td class="r"><strong>{unit_text(e.value)}</strong></td>'
            f'<td class="r">{size_text(e.capacity_gb)}</td><td class="r">{yen(e.price)}</td>'
            f"<td>{_offer_link(site, e.jan)}</td></tr>"
        )
    return (
        '<div class="table-wrap"><table><thead><tr><th class="r">順位</th><th>商品</th>'
        f'<th class="r">{word}</th><th class="r">容量</th><th class="r">最安値</th>'
        '<th><span class="sr">リンク</span></th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _by_capacity_table(site: Site, L: Linker, u: UnitResult, g: UnitGroup) -> str:
    best: dict[int, object] = {}
    for e in g.entries:
        if e.capacity_gb not in best or e.price < best[e.capacity_gb].price:
            best[e.capacity_gb] = e
    rows = []
    for cap in sorted(best):
        e = best[cap]
        p = site.products[e.jan]
        rows.append(
            f'<tr><td class="r">{size_text(cap)}</td><td class="name"><a href="{L(f"p/{e.jan}/")}">{esc(p["name"])}</a></td>'
            f'<td class="r">{yen(e.price)}</td><td class="r">{unit_text(e.value)}</td></tr>'
        )
    return (
        '<div class="table-wrap"><table><thead><tr><th class="r">容量</th><th>いちばん安い商品</th><th class="r">最安値</th>'
        f'<th class="r">1{u.unit}あたり</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )


def render_unit(site: Site, u: UnitResult) -> str:
    cat = u.category
    L = site.linker(f"units/{cat.slug}/")
    word = f"1{u.unit}あたり"
    title = f"{cat.name}の容量単価ランキング（{word}の価格）"
    parts = [
        crumbs(L, [("ホーム", ""), (cat.name, f"c/{cat.slug}/"), ("容量単価ランキング", None)]),
        f"<h1>{esc(title)}</h1>",
        f"<p>{esc(cat.name)}の通販最安値を容量で割った「{word}の価格」が安い順に並べています。"
        "容量は商品名から自動で読み取っており、読み取れなかった商品とまとめ売りは除いています。"
        f'<span class="muted small">（{updated_text(site)}更新・{u.products}商品）</span></p>',
    ]
    groups = [g for g in u.groups if g.entries or g.stats.observed]
    if not groups:
        parts.append('<p class="notice">まだ容量を読み取れた商品の価格がありません。毎朝の更新でデータがたまると、ここにランキングが並びます。</p>')
    h = "h3" if any(g.label for g in groups) else "h2"
    has_chart = False
    for g in groups:
        if g.label:
            parts.append(f"<h2>{esc(g.label)}</h2>")
        e = g.best
        lines = []
        if e:
            p = site.products[e.jan]
            lines.append(
                f"今日いちばん安いのは「{p['name']}」で、{word}{unit_text(e.value)}"
                f"（{size_text(e.capacity_gb)}・{yen(e.price)}）です。"
            )
            base = _group_change(g, 30)
            if base:
                bd, bv = base
                diff = (g.stats.current - bv) / bv * 100 if bv else 0
                if abs(diff) < 0.5:
                    lines.append(f"{jp_date(bd)}の最安単価（{unit_text(bv)}）とほぼ同じ水準です。")
                else:
                    word2 = "高く" if diff > 0 else "安く"
                    lines.append(f"{jp_date(bd)}の最安単価（{unit_text(bv)}）より{abs(diff):.1f}%{word2}なっています。")
        else:
            lines.append("今日は在庫のある商品が見つかりませんでした。")
        parts.append('<div class="summary">' + "".join(f"<p>{esc(x)}</p>" for x in lines) + "</div>")
        chart = price_chart(
            g.rows[-365:], label=f"{word}の最安値の推移グラフ",
            caption=f"毎日、記録しているすべての商品の中でいちばん安かった「{word}の価格」です。",
        )
        if chart:
            has_chart = True
            parts.append(f"<{h}>{word}の最安値の推移</{h}>{chart}")
        if g.entries and not g.label:
            parts.append(f"<{h}>容量別のいちばん安い商品</{h}>" + _by_capacity_table(site, L, u, g))
        if g.entries:
            shown = min(30, len(g.entries))
            parts.append(f"<{h}>{word}の価格が安い順（上位{shown}商品）</{h}>" + _ranking_table(site, L, u, g))
    parts.append(
        f'<p class="small muted">価格はYahoo!ショッピングの最安値（税込・新品）です。送料・ポイントは含みません。'
        f'<a href="{L(f"c/{cat.slug}/")}">{esc(cat.name)}の一覧（人気順）</a></p>'
    )
    desc = f"{cat.name}を{word}の価格で比べたランキング。{u.products}商品の通販最安値を毎日記録し、容量単価の推移もグラフで公開しています。"
    trail = [("ホーム", ""), (cat.name, f"c/{cat.slug}/"), ("容量単価ランキング", f"units/{cat.slug}/")]
    return layout(
        site, L, title=title, description=desc[:160], body="\n".join(parts),
        noindex=not site.unit_indexable(u), chart=has_chart, current_cat=cat.slug,
        jsonld=[breadcrumb_ld(L, trail)],
    )
