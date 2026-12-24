"""Тесты сокетов CPU: потоки пакета покрывают все логические CPU, ядра считаются."""

import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("nekohud", os.path.join(HERE, "..", "nekohud.py"))
nh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nh)


class TestPackages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cpu = nh.sample_cpu()

    def test_threads_cover_all_cpus(self):
        idxs = []
        for pk in self.cpu["packages"]:
            idxs.extend(pk.get("threads") or [])
        self.assertEqual(sorted(idxs), list(range(len(self.cpu["cpus"]))))

    def test_phys_cores_sane(self):
        for pk in self.cpu["packages"]:
            self.assertIn("threads", pk)
            self.assertTrue(pk["threads"])
            if pk.get("phys_cores"):
                self.assertLessEqual(pk["phys_cores"], pk["cores"])

    def test_model_present(self):
        # на реальном железе модель должна читаться из /proc/cpuinfo
        self.assertTrue(self.cpu.get("model"))
        self.assertTrue(all(pk.get("model") for pk in self.cpu["packages"])
                        or not self.cpu.get("models"))

    def test_logic_flags(self):
        lg = self.cpu.get("logical")
        self.assertEqual(len(lg), len(self.cpu["cpus"]))
        for pk in self.cpu["packages"]:
            n_log = sum(1 for i in pk["threads"] if i < len(lg) and lg[i])
            phys = pk.get("phys_cores") or pk["cores"]
            self.assertEqual(phys, pk["cores"] - n_log)

    def test_logical_color_always_cold_blue(self):
        import colorsys
        def hue(rgb):
            return colorsys.rgb_to_hsv(*rgb)[0] * 360
        hot_phys = nh.thread_square_color(1.0, 85.0, False, 20, 60)
        hot_log = nh.thread_square_color(1.0, 85.0, True, 20, 60)
        self.assertTrue(280 < hue(hot_phys) < 320)   # физическое при 85 °C — розово-фиолетовое
        self.assertTrue(190 < hue(hot_log) < 210)    # логическое — всегда голубое (не синее)
        r, g, b = hot_log
        self.assertGreater(g, 0.65)                  # светлее/голубее чистого синего
        self.assertLess(r, 0.45)

    def test_core_temp_color_scale(self):
        import colorsys
        def hue(t, lo, hi):
            r, g, b = nh.core_temp_color(t, lo, hi)
            return colorsys.rgb_to_hsv(r, g, b)[0] * 360
        self.assertTrue(100 < hue(40, 20, 60) < 140)     # середина 20..60 — зелёный
        self.assertTrue(160 < hue(40, 30, 70) < 200)     # при сдвиге шкалы — циан
        self.assertLess(hue(70, 30, 70), 10)             # hi = красный


if __name__ == "__main__":
    unittest.main(verbosity=2)
