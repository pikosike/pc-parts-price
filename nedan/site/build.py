"""data/ の記録から静的サイト一式を書き出す。"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse
from xml.sax.saxutils import escape as xesc

from ..builds import compute_build
from ..config import Settings
from ..specs import parse as parse_spec
from ..stats import compute
from ..store import Store
from ..textutil import pct_signed, yen
from ..units import compute_units
from ..update import JST, now_jst
from . import pages, tracker
from .pages import Site

ASSETS = Path(__file__).resolve().parent / "assets"
MARKER = ".nedan-build"


class BuildError(Exception):
    pass


def _prepare(out: Path) -> None:
    if out.exists():
        if any(out.iterdir()) and not (out / MARKER).exists():
            raise BuildError(f"{out} は空ではなく、このツールの出力先でもないため削除しません。別のフォルダを指定してください。")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / MARKER).write_text("", encoding="utf-8")


def _write(out: Path, page: str, html: str) -> None:
    path = out / page / "index.html" if page == "" or page.endswith("/") else out / page
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8", newline="\n")


def _updated_at(store: Store) -> datetime:
    for run in reversed(store.runs):
        stamp = run.get("finished") or run.get("started")
        if stamp:
            try:
                return datetime.fromisoformat(stamp).astimezone(JST)
            except ValueError:
                continue
    return now_jst()


def sitemap(site: Site, entries: list[tuple[str, date | None]]) -> str:
    rows = []
    for page, mod in entries:
        lastmod = f"<lastmod>{mod.isoformat()}</lastmod>" if mod else ""
        rows.append(f"<url><loc>{xesc(site.settings.site_url + page)}</loc>{lastmod}</url>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(rows) + "\n</urlset>\n"
    )


def feed(site: Site) -> str:
    st = site.settings
    base = st.site_url
    host = urlparse(base).hostname or "localhost"
    updated = site.updated_at.isoformat(timespec="seconds")
    entries = []
    for jan in site.drops()[:30]:
        p, s = site.products[jan], site.stats[jan]
        title = f"{p['name']}が{pct_signed(s.change_pct)}（{yen(s.prev)}→{yen(s.current)}）"
        url = f"{base}p/{jan}/"
        entries.append(
            "<entry>"
            f"<title>{xesc(title)}</title>"
            f'<link href="{xesc(url)}"/>'
            f"<id>tag:{xesc(host)},{s.current_date.isoformat()}:{jan}</id>"
            f"<updated>{updated}</updated>"
            f"<summary>{xesc(f'最安値が{yen(s.prev)}から{yen(s.current)}に下がりました。')}</summary>"
            "</entry>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        f"<title>{xesc(st.site_name)} 値下がり速報</title>"
        f'<link href="{xesc(base)}"/>'
        f'<link rel="self" href="{xesc(base)}feed.xml"/>'
        f"<id>{xesc(base)}</id>"
        f"<updated>{updated}</updated>"
        f"<author><name>{xesc(st.operator or st.site_name)}</name></author>"
        + "".join(entries)
        + "</feed>\n"
    )


def build_site(settings: Settings, data_dir: Path, out_dir: Path, *, pretty: bool = True, demo: bool = False,
               log=print) -> dict:
    store = Store(data_dir).load()
    stats = {}
    for jan in store.products:
        s = compute(store.history(jan))
        if s.observed:
            stats[jan] = s
    latest_str = store.latest_date()
    latest = date.fromisoformat(latest_str) if latest_str else None
    specs = {jan: parse_spec(p.get("name", "")) for jan, p in store.products.items()}
    css = (ASSETS / "style.css").read_bytes() + (ASSETS / "chart.js").read_bytes()
    site = Site(
        settings=settings,
        products=store.products,
        stats=stats,
        offers=store.offers,
        latest=latest,
        updated_at=_updated_at(store),
        pretty=pretty,
        demo=demo,
        css_version=hashlib.sha256(css).hexdigest()[:10],
        specs=specs,
        builds=[compute_build(b, store.products, stats, specs, latest) for b in settings.builds],
        units={c.slug: compute_units(c, store.products, stats, specs, latest) for c in settings.categories if c.unit},
    )

    out = Path(out_dir)
    _prepare(out)
    shutil.copytree(ASSETS, out / "assets")

    count = 0
    sitemap_entries: list[tuple[str, date | None]] = []

    def emit(page: str, html: str, indexed: bool = True, mod: date | None = None) -> None:
        nonlocal count
        _write(out, page, html)
        count += 1
        if indexed:
            sitemap_entries.append((page, mod or site.latest))

    emit("", pages.render_home(site))
    if site.builds:
        emit("builds/", tracker.render_builds_index(site), indexed=any(site.build_indexable(r) for r in site.builds))
        for r in site.builds:
            emit(f"builds/{r.build.slug}/", tracker.render_build(site, r), indexed=site.build_indexable(r))
    for slug, u in site.units.items():
        emit(f"units/{slug}/", tracker.render_unit(site, u), indexed=site.unit_indexable(u))
    emit("drops/", pages.render_drops(site))
    for cat in settings.categories:
        emit(f"c/{cat.slug}/", pages.render_category(site, cat), indexed=bool(site.in_category(cat.slug)))
    for jan in sorted(stats):
        emit(f"p/{jan}/", pages.render_product(site, jan), indexed=site.indexable(jan), mod=stats[jan].current_date)
    emit("about/", pages.render_about(site), mod=None)
    emit("privacy/", pages.render_privacy(site), mod=None)
    _write(out, "404.html", pages.render_404(site))

    if demo:
        robots = "User-agent: *\nDisallow: /\n"
        sitemap_entries = []
    else:
        robots = f"User-agent: *\nAllow: /\n\nSitemap: {settings.site_url}sitemap.xml\n"
    (out / "robots.txt").write_text(robots, encoding="utf-8")
    (out / "sitemap.xml").write_text(sitemap(site, sitemap_entries), encoding="utf-8")
    (out / "feed.xml").write_text(feed(site), encoding="utf-8")

    last_run = store.runs[-1] if store.runs else {}
    status = {
        "updated_at": site.updated_at.isoformat(timespec="seconds"),
        "latest_data_date": latest_str,
        "products": len(stats),
        "indexed_products": sum(1 for j in stats if site.indexable(j)),
        "drops_today": len(site.drops()),
        # 構成ごとの今日の総額（null は今日そろわなかった構成。続くようなら条件か検索語を見直す）
        "builds": {r.build.slug: (r.today.total if r.today else None) for r in site.builds},
        "builds_missing_parts": {r.build.slug: r.missing_today for r in site.builds if r.missing_today},
        "last_run": {k: last_run.get(k) for k in ("date", "requests", "errors", "added", "recorded", "missing", "fatal")},
    }
    (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")

    log(f"サイトを書き出しました: {count}ページ（商品 {len(stats)}件、検索エンジン向け {len(sitemap_entries)}ページ） → {out}")
    return status
