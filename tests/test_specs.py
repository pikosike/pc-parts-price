import unittest

from nedan.specs import matches, parse, size_text


class ParseStorageTest(unittest.TestCase):
    def test_ssd_capacity_and_interface(self):
        self.assertEqual(
            parse("Crucial P3 Plus 1TB 3D NAND NVMe PCIe4.0 M.2 SSD CT1000P3PSSD8JP"),
            {"capacity_gb": 1000, "interface": "NVMe"},
        )
        self.assertEqual(parse("Crucial MX500 1TB 3D NAND SATA 2.5インチ 内蔵SSD")["interface"], "SATA")

    def test_endurance_and_speed_are_not_capacity(self):
        self.assertEqual(parse("WD_BLACK SN850X 4TB NVMe SSD 2400TBW")["capacity_gb"], 4000)
        self.assertEqual(parse("Samsung 990 EVO Plus 2TB NVMe 最大7,250MB/秒 1200TBW")["capacity_gb"], 2000)
        self.assertEqual(parse("WD Red Plus 8TB 3.5インチ キャッシュ256MB SATA 6Gb/s")["capacity_gb"], 8000)

    def test_ambiguous_or_multipack_has_no_capacity(self):
        self.assertNotIn("capacity_gb", parse("SSD 1TB 2TB 4TB 選べる NVMe"))
        self.assertNotIn("capacity_gb", parse("microSDXC 256GB 2枚セット"))
        self.assertNotIn("capacity_gb", parse("NVMe SSD 1TB×2 まとめ買い"))

    def test_microsd(self):
        self.assertEqual(parse("SanDisk Extreme microSDXC 1TB UHS-I U3 V30 A2 最大読込190MB/s"), {"capacity_gb": 1000})


class ParseMemoryTest(unittest.TestCase):
    def test_kit_notations(self):
        for name in (
            "Kingston FURY Beast 32GB(16GB×2) DDR5 5600MT/s デスクトップ用",
            "Crucial Pro 32GB Kit (2x16GB) DDR5-6000 CP2K16G60C36U5B",
            "CFD Standard DDR5-5600 デスクトップ用 メモリ 16GB 2枚組",
        ):
            spec = parse(name)
            self.assertEqual((spec["ddr"], spec["capacity_gb"], spec["modules"], spec["sodimm"]),
                             ("DDR5", 32, 2, False), name)

    def test_sodimm_and_ddr4(self):
        spec = parse("ノートPC用メモリ DDR4-3200 16GB×2枚 260pin SO-DIMM")
        self.assertEqual((spec["ddr"], spec["sodimm"], spec["capacity_gb"]), ("DDR4", True, 32))
        self.assertEqual(parse("Team PC4-25600 8GBx2 デスクトップ用")["ddr"], "DDR4")

    def test_gddr_is_not_system_memory(self):
        self.assertNotIn("ddr", parse("GeForce RTX 5060 8GB GDDR7"))


class ParseCpuGpuBoardPsuTest(unittest.TestCase):
    def test_cpu_models(self):
        self.assertEqual(parse("AMD Ryzen 5 9600X BOX without cooler")["cpu"], "Ryzen 5 9600X")
        self.assertEqual(parse("AMD Ryzen™ 7 9800X3D BOX")["cpu"], "Ryzen 7 9800X3D")
        self.assertEqual(parse("インテル Core Ultra 5 プロセッサー 225 BOX")["cpu"], "Core Ultra 5 225")
        self.assertEqual(parse("Intel Core i5-14400F BOX")["cpu"], "Core i5-14400F")
        self.assertNotIn("cpu", parse("AMD Ryzen 9000シリーズ対応 B850 マザーボード"))

    def test_gpu_models_and_vram(self):
        self.assertEqual(parse("ASUS DUAL-RTX5060-O8G GeForce RTX 5060 8GB"), {"gpu": "RTX 5060", "vram_gb": 8})
        self.assertEqual(parse("MSI GeForce RTX 5060 Ti 16G VENTUS 2X 16GB")["gpu"], "RTX 5060 Ti")
        self.assertEqual(parse("GG-RTX5070Ti-E16GB/OC/TP GeForce RTX 5070 Ti 16GB")["gpu"], "RTX 5070 Ti")
        self.assertEqual(parse("ZOTAC RTX 5060 Twin Edge 8GB")["gpu"], "RTX 5060")  # 「Twin」の Ti ではない
        self.assertEqual(parse("SAPPHIRE PULSE Radeon RX 9060 XT 16GB GDDR6")["gpu"], "RX 9060 XT")

    def test_complete_pcs_and_bundles_are_not_parts(self):
        # 実際に検索結果に混ざっていた完成品のパソコン（2026年12月）
        self.assertEqual(parse("ゲーミングデスクトップパソコン G TUNE(RTX 5060) Core i7-14700F 16GB 1TB SSD"), {})
        self.assertEqual(parse("GIGABYTE GAMING A18 PRO DXJG3JPBC4JH (Core7, 16Gx2, 1TB, RTX 5070 Ti)"), {})
        self.assertEqual(parse("ゲーミングPC G-GEAR GE7A-L261BPH/CP9 Ryzen7 9800X3D /RTX5080 /64GBメモリ"), {})
        bundle = parse("MICRO CENTER AMD Ryzen 5 9600X CPUプロセッサー GIGABYTE B850 ゲーミングWiFiマザーボード")
        self.assertNotIn("cpu", bundle)
        self.assertEqual(bundle["chipset"], "B850")
        # 部品そのものは今までどおり読み取れる
        self.assertEqual(parse("AMD Ryzen 5 9600 Box クーラー付き 100-100000718BOX")["cpu"], "Ryzen 5 9600")
        self.assertEqual(parse("PNY GeFORCE RTX 5070 Ti 16GB Overclocked")["gpu"], "RTX 5070 Ti")

    def test_motherboards(self):
        self.assertEqual(parse("GIGABYTE B650M D3HP AM5"), {"chipset": "B650", "board_form": "MicroATX"})
        self.assertEqual(parse("MSI MAG X870E TOMAHAWK WIFI ATX")["chipset"], "X870E")
        self.assertEqual(parse("ASRock B650I Lightning WiFi")["board_form"], "Mini-ITX")
        self.assertEqual(parse("MSI PRO B760M-A DDR4 II")["ddr"], "DDR4")

    def test_power_supplies(self):
        self.assertEqual(parse("玄人志向 KRPW-BK750W/85+ 80PLUS BRONZE 750W"), {"watts": 750, "grade": "Bronze"})
        spec = parse("Corsair RM850e 850W 80PLUS GOLD ATX3.1 12V-2x6 600W")
        self.assertEqual((spec["watts"], spec["grade"]), (850, "Gold"))
        self.assertEqual(parse("1000W 80 PLUS Gold RTX 5090対応")["watts"], 1000)


class MatchTest(unittest.TestCase):
    def test_where_any_of_and_text_normalization(self):
        spec = parse("Intel Core i5-14400F BOX")
        self.assertTrue(matches(spec, {"cpu": ("Core i5 14400F",)}))
        self.assertFalse(matches(spec, {"cpu": ("Core i5-14400",)}))

    def test_numeric_bool_and_ranges(self):
        spec = parse("Kingston FURY Beast 32GB(16GB×2) DDR5 5600MT/s")
        self.assertTrue(matches(spec, {"ddr": ("DDR5",), "sodimm": (False,), "capacity_gb": (32,), "modules": (2,)}))
        self.assertFalse(matches(spec, {"sodimm": (True,)}))
        psu = parse("80PLUS BRONZE 750W ATX電源")
        self.assertTrue(matches(psu, {}, {"watts": 650}))
        self.assertFalse(matches(psu, {}, {"watts": 850}))
        self.assertFalse(matches(psu, {}, None, {"watts": 700}))

    def test_missing_key_never_matches(self):
        self.assertFalse(matches({}, {"gpu": ("RTX 5060",)}))
        self.assertFalse(matches({}, {}, {"watts": 650}))

    def test_size_text(self):
        self.assertEqual(size_text(1000), "1TB")
        self.assertEqual(size_text(1500), "1.5TB")
        self.assertEqual(size_text(512), "512GB")


if __name__ == "__main__":
    unittest.main()
