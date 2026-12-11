import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

from nedan.check import check_site
from nedan.demo import make_demo
from nedan.site.build import BuildError, build_site
from nedan.site.pages import Linker
from tests.helpers import settings

DAY = date(2026, 12, 10)


class LinkerTest(unittest.TestCase):
    def test_relative_links(self):
        L = Linker("p/123/", site_url="https://x.example/sub/")
        self.assertEqual(L(""), "../../")
        self.assertEqual(L("c/ssd/"), "../../c/ssd/")
        self.assertEqual(L("assets/style.css"), "../../assets/style.css")
        self.assertEqual(L("p/123/"), "./")
        self.assertEqual(L.abs("p/123/"), "https://x.example/sub/p/123/")

    def test_local_links_point_to_files(self):
        L = Linker("", site_url="https://x.example/", pretty=False)
        self.assertEqual(L(""), "index.html")
        self.assertEqual(L("c/ssd/"), "c/ssd/index.html")

    def test_absolute_mode(self):
        L = Linker("404.html", site_url="https://x.example/r/", absolute=True)
        self.assertEqual(L("about/"), "https://x.example/r/about/")


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.data = cls.root / "data"
        make_demo(settings(), cls.data, today=DAY)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def build(self, name, *, demo=False, pretty=True, **overrides):
        out = self.root / name
        status = build_site(settings(**overrides), self.data, out, pretty=pretty, demo=demo, log=lambda m: None)
        return out, status

    def test_site_has_no_broken_links(self):
        for pretty in (True, False):
            out, _ = self.build(f"site-{pretty}", pretty=pretty)
            self.assertEqual(check_site(out), [])

    def test_demo_is_hidden_from_search_engines(self):
        out, _ = self.build("demo", demo=True)
        self.assertIn("Disallow: /", (out / "robots.txt").read_text(encoding="utf-8"))
        home = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn('content="noindex,follow"', home)
        self.assertIn("架空のデータ", home)
        urls = ET.parse(out / "sitemap.xml").getroot()
        self.assertEqual(len(list(urls)), 0)

    def test_sitemap_skips_thin_pages(self):
        out, status = self.build("real")
        locs = [e[0].text for e in ET.parse(out / "sitemap.xml").getroot()]
        self.assertIn("https://example.github.io/nedan/", locs)
        products = [u for u in locs if "/p/" in u]
        self.assertEqual(len(products), status["indexed_products"])
        self.assertLess(status["indexed_products"], status["products"])  # データ収集中の商品は載せない
        for page in (out / "p").iterdir():
            html = (page / "index.html").read_text(encoding="utf-8")
            indexed = f"https://example.github.io/nedan/p/{page.name}/" in locs
            self.assertEqual('content="noindex,follow"' not in html, indexed, page.name)

    def test_required_notices(self):
        out, _ = self.build("notices")
        html = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn("【PR】", html)  # ステマ規制への対応（広告であることの表示）
        self.assertIn("Web Services by Yahoo! JAPAN", html)  # APIのクレジット表示
        self.assertIn('<a href="https://developer.yahoo.co.jp/sitemap/">', html)

    def test_affiliate_links_follow_settings(self):
        out, _ = self.build("plain")
        page = next((out / "p").iterdir()) / "index.html"
        html = page.read_text(encoding="utf-8")
        self.assertNotIn("valuecommerce", html)
        self.assertNotIn("hb.afl.rakuten.co.jp", html)
        self.assertNotIn("amazon.co.jp", html)

        out, _ = self.build("aff", vc_sid="111", vc_pid="222", rakuten_affiliate_id="aaaa.bbbb.cccc.dddd",
                            amazon_tag="test-22")
        htmls = [p.read_text(encoding="utf-8") for p in (out / "p").glob("*/index.html")]
        joined = "".join(htmls)
        self.assertIn("https://ck.jp.ap.valuecommerce.com/servlet/referral?sid=111&amp;pid=222&amp;vc_url=https%3A%2F%2Fexample.com", joined)
        self.assertIn("https://hb.afl.rakuten.co.jp/hgc/aaaa.bbbb.cccc.dddd/?pc=https%3A%2F%2Fsearch.rakuten.co.jp", joined)
        self.assertIn("tag=test-22", joined)
        self.assertTrue(all('rel="sponsored noopener"' in h for h in htmls if "valuecommerce" in h))
        privacy = (out / "privacy" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Amazonのアソシエイトとして", privacy)

    def test_product_page_contents(self):
        out, _ = self.build("product")
        pages = list((out / "p").glob("*/index.html"))
        html = max((p.read_text(encoding="utf-8") for p in pages), key=len)
        self.assertIn('class="chart"', html)
        self.assertIn("chart.js", html)
        self.assertIn('"@type":"BreadcrumbList"', html)
        self.assertRegex(html, r"通販最安値（\d{4}年\d+月\d+日時点・税込）")

    def test_refuses_to_wipe_foreign_folder(self):
        target = self.root / "precious"
        target.mkdir()
        (target / "important.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(BuildError):
            build_site(settings(), self.data, target, log=lambda m: None)
        self.assertTrue((target / "important.txt").exists())

    def test_empty_data_builds(self):
        out = self.root / "empty-out"
        status = build_site(settings(), self.root / "no-data", out, log=lambda m: None)
        self.assertEqual(status["products"], 0)
        self.assertEqual(check_site(out), [])
        self.assertIn("まだ価格データがありません", (out / "index.html").read_text(encoding="utf-8"))

    def test_feed_lists_drops(self):
        out, status = self.build("feed")
        root = ET.parse(out / "feed.xml").getroot()
        ns = {"a": "http://www.w3.org/2005/Atom"}
        entries = root.findall("a:entry", ns)
        self.assertEqual(len(entries), min(30, status["drops_today"]))
        self.assertTrue(all(re.match(r"tag:example\.github\.io,", e.find("a:id", ns).text) for e in entries))


if __name__ == "__main__":
    unittest.main()
