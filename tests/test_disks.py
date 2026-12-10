"""Тесты блока дисков: формат скоростей, discovery, активность, температуры."""

import importlib.util
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("nekohud", os.path.join(HERE, "..", "nekohud.py"))
nh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nh)


class TestRates(unittest.TestCase):
    def test_human_rate(self):
        self.assertEqual(nh.human_rate(None), "—")
        self.assertEqual(nh.human_rate(0), "0")
        self.assertEqual(nh.human_rate(0.5), "512K")
        self.assertEqual(nh.human_rate(12.4), "12M")
        self.assertEqual(nh.human_rate(2048), "2.0G")

    def test_parse_mem_units(self):
        self.assertEqual(nh._parse_mem("drm-total-vram:\t1032 KiB"), 1032)
        self.assertEqual(nh._parse_mem("drm-resident-gtt:\t2 MiB"), 2 * 1024)
        self.assertEqual(nh._parse_mem("drm-total-vram:\t1 GiB"), 1024 * 1024)
        self.assertEqual(nh._parse_mem("drm-engine-gfx:\t189026984 ns"), 184596)

    def test_human_bytes(self):
        self.assertEqual(nh.human_bytes(0), "0 B")
        self.assertIn("GiB", nh.human_bytes(3 * 1024 ** 3))


class TestDiscovery(unittest.TestCase):
    def test_disk_list(self):
        disks = nh.disk_list()
        self.assertTrue(disks, "ни одного физического диска не найдено")
        names = [d["name"] for d in disks]
        for bad in ("loop", "ram", "zram", "sr"):
            self.assertFalse(any(n.startswith(bad) for n in names), (bad, names))
        for d in disks:
            self.assertIn("model", d)
            self.assertIn("size", d)
            self.assertIsInstance(d["rota"], bool)

    def test_temps_map_is_subset(self):
        names = {d["name"] for d in nh.disk_list()}
        self.assertTrue(set(nh.disk_temps()) <= names)


class TestSampling(unittest.TestCase):
    def test_second_sample_has_activity(self):
        first = nh.sample_disks()
        self.assertTrue(first)
        time.sleep(0.3)
        second = nh.sample_disks()
        self.assertTrue(any(d["busy"] is not None for d in second),
                        "после второго замера активность должна быть числом")
        for d in second:
            if d["busy"] is not None:
                self.assertGreaterEqual(d["busy"], 0.0)
                self.assertLessEqual(d["busy"], 100.0)
            if d["read_mbs"] is not None:
                self.assertGreaterEqual(d["read_mbs"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
