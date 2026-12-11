import tempfile
import textwrap
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

from nedan.builds import compute_build, describe_part, part_matches
from nedan.config import Build, Category, ConfigError, Part, load_settings
from nedan.demo import make_demo
from nedan.site.build import build_site
from nedan.specs import parse
from nedan.stats import compute
from nedan.store import Row, Store
from nedan.units import compute_units, unit_text, unit_value
from nedan.update import PART_MIN_CANDIDATES, run_update
from tests.helpers import FakeClient, ean13, hit, settings

DAY = date(2026, 12, 10)

CPU = Part(role="CPU", category="cpu", where={"cpu": ("Ryzen 5 9600X", "Ryzen 5 9600")})
SSD = Part(role="SSD", category="ssd", where={"interface": ("NVMe",), "capacity_gb": (1000,)})
BUILD = Build(slug="test", name="テスト構成", parts=[CPU, SSD])


def series(prices: list[int | None], end: date = DAY) -> list[Row]:
    start = end - timedelta(days=len(prices) - 1)
    return [Row((start + timedelta(days=i)).isoformat(), p, p, 1 if p else 0) for i, p in enumerate(prices)]


def world(histories: dict[str, tuple[str, str, list[int | None]]]):
    """{jan: (カテゴリ, 商品名, 価格の列)} から products / stats / specs を作る。"""
    products = {j: {"jan": j, "name": n, "category": c} for j, (c, n, _) in histories.items()}
    stats = {j: compute(series(p)) for j, (_, _, p) in histories.items()}
    specs = {j: parse(p["name"]) for j, p in products.items()}
    return products, stats, specs


class PartMatchTest(unittest.TestCase):
    def test_category_words_and_spec(self):
        cpu = {"name": "AMD Ryzen 5 9600X BOX", "category": "cpu"}
        self.assertTrue(part_matches(CPU, cpu))
        self.assertFalse(part_matches(CPU, {**cpu, "category": "gpu"}))
        self.assertFalse(part_matches(CPU, {"name": "AMD Ryzen 7 9700X BOX", "category": "cpu"}))
        worded = Part(role="CPU", category="cpu", where=CPU.where, words=("BOX",), exclude_words=("トレイ",))
        self.assertTrue(part_matches(worded, cpu))
        self.assertFalse(part_matches(worded, {"name": "Ryzen 5 9600X トレイ BOX", "category": "cpu"}))

    def test_describe(self):
        self.assertEqual(describe_part(CPU), "Ryzen 5 9600X または Ryzen 5 9600")
        mem = Part(role="メモリ", category="memory",
                   where={"ddr": ("DDR5",), "sodimm": (False,), "capacity_gb": (32,), "modules": (2,)})
        self.assertEqual(describe_part(mem), "DDR5・デスクトップ用・32GB（2枚組）")
        psu = Part(role="電源", category="psu", where={"grade": ("Gold",)}, minimum={"watts": 850})
        self.assertEqual(describe_part(psu), "850W以上・80PLUS Gold")


class ComputeBuildTest(unittest.TestCase):
    def test_picks_cheapest_each_day_and_sums(self):
        products, stats, specs = world({
            "1": ("cpu", "Ryzen 5 9600X BOX", [40000, 40000, 39000]),
            "2": ("cpu", "Ryzen 5 9600 BOX", [38000, 41000, 41000]),
            "3": ("ssd", "NVMe SSD 1TB A", [15000, 15000, 14000]),
            "4": ("ssd", "NVMe SSD 2TB B", [9000, 9000, 9000]),     # 容量が違うので候補外
            "5": ("ssd", "SATA SSD 1TB C", [8000, 8000, 8000]),     # SATA なので候補外
            "6": ("cpu", "Ryzen 7 9700X BOX", [1000, 1000, 1000]),  # 型番が違うので候補外
        })
        r = compute_build(BUILD, products, stats, specs, DAY)
        self.assertEqual(r.candidates, [["1", "2"], ["3"]])
        self.assertEqual([d.total for d in r.days], [53000, 55000, 53000])
        self.assertEqual([p.jan for p in r.days[0].picks], ["2", "3"])
        self.assertEqual([p.jan for p in r.today.picks], ["1", "3"])
        self.assertEqual(r.stats.current, 53000)
        self.assertEqual(r.missing_today, [])

    def test_day_without_stock_breaks_the_line(self):
        products, stats, specs = world({
            "1": ("cpu", "Ryzen 5 9600X BOX", [40000, 40000, 40000]),
            "3": ("ssd", "NVMe SSD 1TB A", [15000, 15000, None]),
        })
        r = compute_build(BUILD, products, stats, specs, DAY)
        self.assertIsNone(r.today)
        self.assertEqual(r.last.total, 55000)
        self.assertEqual(r.missing_today, ["SSD"])
        self.assertIsNone(r.rows[-1].min)
        self.assertFalse(r.stats.available)

    def test_change_against_30_days_ago(self):
        cpu = [40000] * 40 + [36000]
        ssd = [15000] * 40 + [17000]
        products, stats, specs = world({
            "1": ("cpu", "Ryzen 5 9600X BOX", cpu),
            "3": ("ssd", "NVMe SSD 1TB A", ssd),
        })
        r = compute_build(BUILD, products, stats, specs, DAY)
        c = r.change(30)
        self.assertEqual((c.diff, c.label, c.part_diffs), (-2000, "30日前", [-4000, 2000]))
        self.assertEqual(c.base.date, DAY - timedelta(days=30))

    def test_short_history_compares_with_first_day(self):
        products, stats, specs = world({
            "1": ("cpu", "Ryzen 5 9600X BOX", [40000, 41000]),
            "3": ("ssd", "NVMe SSD 1TB A", [15000, 15000]),
        })
        c = compute_build(BUILD, products, stats, specs, DAY).change(30)
        self.assertEqual((c.label, c.diff), ("記録開始時", 1000))

    def test_outlier_in_slot_is_ignored(self):
        products, stats, specs = world({
            "1": ("cpu", "Ryzen 5 9600X BOX", [40000]),
            "2": ("cpu", "Ryzen 5 9600X BOX B", [41000]),
            "7": ("cpu", "Ryzen 5 9600X BOX C", [42000]),
            "8": ("cpu", "Ryzen 5 9600X 用 CPUファン", [3000]),
            "3": ("ssd", "NVMe SSD 1TB A", [15000]),
        })
        r = compute_build(BUILD, products, stats, specs, DAY)
        self.assertEqual(r.today.picks[0].jan, "1")

    def test_no_candidates(self):
        r = compute_build(BUILD, {}, {}, {}, DAY)
        self.assertEqual((r.days, r.rows, r.today), ([], [], None))
        self.assertIsNone(r.change(30))


class UnitsTest(unittest.TestCase):
    def test_unit_value_rounding(self):
        self.assertEqual(unit_value(15000, 2000, "TB"), 7500)
        self.assertEqual(unit_value(3980, 256, "GB"), 15.5)
        self.assertEqual(unit_text(15.5), "15.5円")
        self.assertEqual(unit_text(7500), "7,500円")

    def test_ranking_groups_and_daily_min(self):
        cat = Category(slug="memory", name="メモリ", unit="GB")
        products, stats, specs = world({
            "1": ("memory", "DDR5-5600 32GB(16GB×2) デスクトップ用", [60000, 58000]),
            "2": ("memory", "DDR5-5600 16GB(8GB×2) デスクトップ用", [26000, 32000]),
            "3": ("memory", "DDR4-3200 32GB(16GB×2) デスクトップ用", [40000, 40000]),
            "4": ("memory", "DDR5 SO-DIMM 32GB(16GB×2)", [62000, 62000]),
            "5": ("memory", "メモリ 容量不明", [1000, 1000]),
        })
        u = compute_units(cat, products, stats, specs, DAY)
        labels = [g.label for g in u.groups]
        self.assertEqual(labels[0], "DDR5（デスクトップ用）")
        self.assertIn("DDR4（デスクトップ用）", labels)
        self.assertIn("DDR5（ノート用 SO-DIMM）", labels)
        ddr5 = u.groups[0]
        self.assertEqual([e.jan for e in ddr5.entries], ["1", "2"])  # 1,813円/GB < 2,000円/GB
        self.assertEqual([r.min for r in ddr5.rows], [1625, 1812])     # 前日は16GBのほうが安かった
        self.assertEqual(u.rank_of("2")[1], 2)
        self.assertEqual(u.products, 4)


class ConfigBuildsTest(unittest.TestCase):
    BASE = """
    [[categories]]
    slug = "cpu"
    name = "CPU"
    unit = "{unit}"

    [[builds]]
    slug = "b1"
    name = "構成1"

    [[builds.parts]]
    role = "CPU"
    category = "{category}"
    where = {{ {where} }}
    min = {{ {minimum} }}
    """

    def load(self, unit="GB", category="cpu", where='cpu = ["Ryzen 5 9600X"]', minimum=""):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            text = textwrap.dedent(self.BASE).format(unit=unit, category=category, where=where, minimum=minimum)
            path.write_text(text, encoding="utf-8")
            return load_settings(path, env={})

    def test_loads_builds(self):
        s = self.load(minimum="watts = 650")
        self.assertEqual(s.categories[0].unit, "GB")
        part = s.builds[0].parts[0]
        self.assertEqual((part.role, part.where, part.minimum), ("CPU", {"cpu": ("Ryzen 5 9600X",)}, {"watts": 650}))

    def test_rejects_mistakes(self):
        cases = [
            dict(category="gpu"),                       # 存在しないカテゴリ
            dict(where='socket = "AM5"'),               # 使えない項目
            dict(where='capacity_gb = "1TB"'),          # 数字の項目に文字
            dict(where='sodimm = "no"'),                # true/false の項目に文字
            dict(minimum='grade = 1'),                  # min に数字以外の項目
            dict(unit="MB"),
        ]
        for kw in cases:
            with self.subTest(**kw), self.assertRaises(ConfigError):
                self.load(**kw)

    def test_project_config_is_valid(self):
        s = settings()
        self.assertGreaterEqual(len(s.builds), 1)
        self.assertTrue(all(p.query for b in s.builds for p in b.parts))


class SiteWithBuildsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.data = cls.root / "data"
        make_demo(settings(), cls.data, today=DAY)
        cls.out = cls.root / "site"
        cls.status = build_site(settings(), cls.data, cls.out, log=lambda m: None)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def read(self, page):
        return (self.out / page / "index.html").read_text(encoding="utf-8")

    def test_every_demo_build_has_a_total(self):
        for b in settings().builds:
            self.assertIsInstance(self.status["builds"][b.slug], int, b.slug)
            html = self.read(f"builds/{b.slug}")
            self.assertIn("主要パーツの総額", html)
            self.assertIn('class="chart"', html)
            self.assertIn("ケース・CPUクーラー・OS・送料は含みません", html)

    def test_pages_are_linked_and_indexed(self):
        home = self.read("")
        self.assertIn("自作PCの総額（今日）", home)
        self.assertIn("容量単価の最安（今日）", home)
        self.assertIn('href="builds/"', home)
        locs = [e[0].text for e in ET.parse(self.out / "sitemap.xml").getroot()]
        self.assertIn("https://example.github.io/nedan/builds/", locs)
        self.assertIn("https://example.github.io/nedan/units/ssd/", locs)
        self.assertIn("容量単価ランキング", self.read("c/ssd"))

    def test_product_page_mentions_build_and_unit_price(self):
        picked = [p for p in (self.out / "p").iterdir() if "選ばれています" in (p / "index.html").read_text(encoding="utf-8")]
        self.assertTrue(picked)
        ssd_pages = [(p / "index.html").read_text(encoding="utf-8") for p in (self.out / "p").iterdir()]
        self.assertTrue(any("1TBあたりの価格" in h for h in ssd_pages))

    def test_builds_disabled_hides_links(self):
        out = self.root / "nobuilds"
        build_site(settings(builds=[]), self.data, out, log=lambda m: None)
        self.assertFalse((out / "builds").exists())
        self.assertNotIn('href="builds/"', (out / "index.html").read_text(encoding="utf-8"))


class DiscoverForBuildsTest(unittest.TestCase):
    def test_fills_slot_beyond_category_cap_and_stops(self):
        ssd = Category(slug="ssd", name="SSD", queries=(), price_from=3000, exclude_words=("中古",), max_products=0)
        part = Part(role="SSD", category="ssd", where=SSD.where, query="NVMe SSD 1TB")
        build = Build(slug="t", name="t", parts=[part])
        cfg = settings(categories=[ssd], builds=[build], max_products=0)
        hits = [hit(ean13(f"49000000{i:04d}"), 9000 + i, name=f"NVMe SSD 1TB モデル{i}", reviews=100 - i, shop="a")
                for i in range(5)]
        hits.append(hit(ean13("490000009999"), 8000, name="NVMe SSD 2TB 別容量", reviews=999, shop="a"))
        client = FakeClient(by_query={"NVMe SSD 1TB": hits})
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp)).load()
            summary = run_update(cfg, store, client, today=DAY, log=lambda m: None)
            self.assertEqual(summary.added, PART_MIN_CANDIDATES)
            self.assertTrue(all("1TB" in p["name"] for p in store.products.values()))
            calls = len([c for c in client.calls if "query" in c])
            run_update(cfg, store, client, today=DAY + timedelta(days=1), log=lambda m: None)
            self.assertEqual(len([c for c in client.calls if "query" in c]), calls)  # そろったので探さない


if __name__ == "__main__":
    unittest.main()
