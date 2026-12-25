"""Путь снимка: XDG-папка изображений и запасной вариант."""

import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("nekohud", os.path.join(HERE, "..", "nekohud.py"))
nh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nh)


class TestPicturesDir(unittest.TestCase):
    def test_xdg_pictures_dir(self):
        old = os.environ.get("XDG_CONFIG_HOME")
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "user-dirs.dirs"), "w", encoding="utf-8") as fh:
                fh.write('XDG_PICTURES_DIR="$HOME/Мои Фото"\n')
            os.environ["XDG_CONFIG_HOME"] = d
            try:
                self.assertEqual(nh.pictures_dir(), os.path.join(nh.HOME, "Мои Фото"))
            finally:
                if old is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = old

    def test_fallback_pictures(self):
        old = os.environ.get("XDG_CONFIG_HOME")
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_CONFIG_HOME"] = d
            try:
                self.assertEqual(nh.pictures_dir(), os.path.join(nh.HOME, "Pictures"))
            finally:
                if old is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = old

    def test_core_numbers_default(self):
        self.assertEqual(nh.DEFAULTS["core_numbers"], "hover")

    def test_grid_hit(self):
        grids = [(10, 20, 100, 12, [0, 1])]
        self.assertEqual(nh.Hud._grid_hit((50, 25), grids), 0)
        self.assertEqual(nh.Hud._grid_hit((5, 25), grids), -1)
        self.assertEqual(nh.Hud._grid_hit(None, grids), -1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
