import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from nedan.store import Store
from nedan.update import filter_offers, run_update
from nedan.yahoo import ApiError, parse_offers
from tests.helpers import TEST_CATEGORY, FakeClient, ean13, fixture, hit, settings

JAN_A = "4006381333931"
JAN_B = ean13("490000000001")
JAN_C = ean13("490000000002")
JAN_D = ean13("490000000003")


def cfg(**kw):
    base = dict(categories=[TEST_CATEGORY], max_products=10, new_products_per_run=10, retire_after_missing_days=2,
                builds=[])
    base.update(kw)
    return settings(**base)


def discovery_client(**kw):
    return FakeClient(
        by_query={
            "NVMe SSD 1TB": [
                hit(JAN_A, 9980, name="【送料無料】Crucial P3 Plus 1TB CT1000P3PSSD8JP", reviews=500, shop="a"),
                hit(JAN_A, 10480, name="Crucial P3 Plus 1TB CT1000P3PSSD8JP", reviews=500, shop="b"),
                hit(JAN_B, 7980, name="テスト SSD 1TB TS1000NVME", reviews=300, shop="a"),
                hit(JAN_C, 12980, name="別のSSD 2TB XX2000NV 中古", reviews=900, shop="a"),  # 除外語
                hit(JAN_D, 1500, name="安すぎる SSD 1TB AB1000CD", reviews=999, shop="a"),  # 価格下限未満
                hit("2012345678906", 9000, name="店内コードの商品 IN1000STORE", reviews=999, shop="a"),
                hit("", 9000, name="JANなし PQ1000RSTU", reviews=999, shop="a"),
            ]
        },
        **kw,
    )


class FilterTest(unittest.TestCase):
    def test_filters_used_accessories_and_outliers(self):
        offers = filter_offers(parse_offers(fixture("yahoo_jan.json")), JAN_A, ("中古", "ヒートシンク"))
        self.assertEqual([o.price for o in offers], [9980, 10480])

    def test_outlier_removed_with_three_or_more(self):
        offers = parse_offers({"hits": [hit(JAN_A, p) for p in (10000, 10500, 11000, 3000)]})
        self.assertEqual([o.price for o in filter_offers(offers, JAN_A)], [10000, 10500, 11000])

    def test_mismatched_jan_dropped(self):
        offers = parse_offers({"hits": [hit(JAN_A, 10000), hit(JAN_B, 9000)]})
        self.assertEqual([o.jan for o in filter_offers(offers, JAN_A)], [JAN_A])


class RunUpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.day = date(2026, 12, 10)

    def tearDown(self):
        self.tmp.cleanup()

    def run_once(self, client, day=None, **kw):
        store = Store(self.data).load()
        summary = run_update(cfg(**kw), store, client, today=day or self.day, log=lambda m: None)
        return summary, Store(self.data).load()

    def test_discovers_and_records(self):
        client = discovery_client(by_jan={
            JAN_A: [hit(JAN_A, 10480, shop="b"), hit(JAN_A, 9980, shop="a")],
            JAN_B: [hit(JAN_B, 7980)],
        })
        summary, store = self.run_once(client)
        self.assertEqual(sorted(store.products), sorted([JAN_A, JAN_B]))
        self.assertEqual(store.products[JAN_A]["name"], "Crucial P3 Plus 1TB CT1000P3PSSD8JP")
        self.assertEqual(store.products[JAN_A]["category"], "ssd")
        self.assertEqual(summary.added, 2)
        self.assertEqual(summary.recorded, 2)
        rows = store.history(JAN_A)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].date, rows[0].min, rows[0].offers), ("2026-12-10", 9980, 2))
        self.assertEqual([o["price"] for o in store.offers[JAN_A]], [9980, 10480])
        self.assertEqual(len(store.runs), 1)
        # 検索の条件
        q = [c for c in client.calls if "query" in c][0]
        self.assertEqual((q["in_stock"], q["condition"], q["price_from"]), (True, "new", 3000))

    def test_same_day_rerun_overwrites(self):
        by_jan = {JAN_A: [hit(JAN_A, 9980)], JAN_B: [hit(JAN_B, 7980)]}
        self.run_once(discovery_client(by_jan=by_jan))
        by_jan[JAN_A] = [hit(JAN_A, 9480)]
        _, store = self.run_once(discovery_client(by_jan=by_jan))
        rows = store.history(JAN_A)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].min, 9480)

    def test_respects_category_limit(self):
        self.run_once(discovery_client(by_jan={}), max_products=1)
        store = Store(self.data).load()
        self.assertEqual(len(store.products), 1)
        self.assertIn(JAN_A, store.products)  # 人気の高いほうが先

    def test_missing_then_retired_then_revived(self):
        self.run_once(discovery_client(by_jan={JAN_A: [hit(JAN_A, 9980)], JAN_B: [hit(JAN_B, 7980)]}))
        empty = discovery_client(by_jan={JAN_B: [hit(JAN_B, 7980)]})
        s1, store = self.run_once(empty, day=self.day + timedelta(days=1))
        self.assertEqual(store.products[JAN_A]["missing_days"], 1)
        self.assertEqual(store.history(JAN_A)[-1].min, None)
        s2, store = self.run_once(empty, day=self.day + timedelta(days=2))
        self.assertEqual(store.products[JAN_A]["status"], "retired")
        self.assertEqual(s2.retired, 1)
        # 休止中は週1回だけ確認する
        s3, _ = self.run_once(empty, day=self.day + timedelta(days=3))
        self.assertNotIn(JAN_A, [c.get("jan_code") for c in empty.calls[-3:]])
        back = discovery_client(by_jan={JAN_A: [hit(JAN_A, 9000)], JAN_B: [hit(JAN_B, 7980)]})
        s4, store = self.run_once(back, day=self.day + timedelta(days=9))
        self.assertEqual(store.products[JAN_A]["status"], "active")
        self.assertEqual(s4.revived, 1)

    def test_transient_error_skips_product(self):
        client = discovery_client(by_jan={JAN_B: [hit(JAN_B, 7980)]}, fail_jans={JAN_A})
        summary, store = self.run_once(client)
        self.assertEqual(store.history(JAN_A), [])
        self.assertEqual(len(store.history(JAN_B)), 1)
        self.assertEqual(summary.errors, 1)
        self.assertFalse(summary.fatal)

    def test_fatal_error_stops_but_saves(self):
        class Broken(FakeClient):
            def search(self, **params):
                self.requests += 1
                raise ApiError("HTTP 403: invalid appid", status=403, fatal=True)

        summary, store = self.run_once(Broken())
        self.assertIn("403", summary.fatal)
        self.assertEqual(len(store.runs), 1)

    def test_time_limit_defers_rest(self):
        by_jan = {JAN_A: [hit(JAN_A, 9980)], JAN_B: [hit(JAN_B, 7980)]}
        self.run_once(discovery_client(by_jan=by_jan))
        ticks = iter([0, 0, 10_000, 10_000, 10_000])
        store = Store(self.data).load()
        summary = run_update(cfg(), store, discovery_client(by_jan=by_jan), today=self.day + timedelta(days=1),
                             discover_enabled=False, max_minutes=1, log=lambda m: None, clock=lambda: next(ticks))
        self.assertEqual(summary.checked, 1)
        self.assertEqual(summary.skipped_for_time, 1)


if __name__ == "__main__":
    unittest.main()
