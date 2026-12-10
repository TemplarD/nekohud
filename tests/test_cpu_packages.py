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
