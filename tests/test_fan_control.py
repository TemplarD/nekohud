"""Тесты универсального слоя кулеров на фейковом sysfs.

Запуск: /usr/bin/python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "plugins"))

import fan_control as fc  # noqa: E402


def write(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(str(value))


class FakeSysfs:
    """Дерево, повторяющее /sys/class/hwmon + PCI-устройства."""

    def __init__(self, root):
        self.root = root
        self.n = 0

    def add_card(self, addr, driver, pwm_max, *, rpm=True, crit=89, temp=55,
                 pwm=75, enable=2, channel=1):
        hw_name = "hwmon%d" % self.n
        self.n += 1
        pci = os.path.join(self.root, "devices", "pci0000:00", addr)
        write(os.path.join(pci, "vendor"), "0x1002\n")
        write(os.path.join(pci, "device"), "0x7300\n")
        hw = os.path.join(pci, "hwmon", hw_name)
        write(os.path.join(hw, "name"), driver + "\n")
        write(os.path.join(hw, "pwm%d" % channel), pwm)
        write(os.path.join(hw, "pwm%d_max" % channel), pwm_max)
        write(os.path.join(hw, "pwm%d_enable" % channel), enable)
        write(os.path.join(hw, "temp1_input"), int(temp * 1000))
        write(os.path.join(hw, "temp1_label"), "edge\n")
        write(os.path.join(hw, "temp1_crit"), int(crit * 1000))
        if rpm:
            write(os.path.join(hw, "fan%d_input" % channel), 2100)
            write(os.path.join(hw, "fan%d_max" % channel), 4200)
        # symlink, как в /sys/class/hwmon
        os.makedirs(os.path.join(self.root, "class", "hwmon"), exist_ok=True)
        link = os.path.join(self.root, "class", "hwmon", hw_name)
        os.symlink(os.path.relpath(hw, os.path.join(self.root, "class", "hwmon")), link)
        # hwmon/device -> PCI-устройство
        os.symlink(os.path.relpath(pci, hw), os.path.join(hw, "device"))
        return hw

    def read(self, hw, name):
        with open(os.path.join(hw, name), "r", encoding="utf-8") as fh:
            return fh.read().strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "sys")
        self.cfgdir = os.path.join(self.tmp.name, "cfg")
        os.makedirs(os.path.join(self.root, "class", "hwmon"), exist_ok=True)
        self.fake = FakeSysfs(self.root)
        self.old_env = {k: os.environ.get(k) for k in ("NEKOHUD_SYSFS", "NEKOHUD_FAN_MAX_PCT")}
        os.environ["NEKOHUD_SYSFS"] = self.root
        os.environ["NEKOHUD_FAN_MAX_PCT"] = "54"

    def tearDown(self):
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def engine(self, demo=False):
        eng = fc.Engine(self.cfgdir, demo=demo)
        eng.discover()
        eng.load()
        return eng


class TestDiscovery(Base):
    def test_amdgpu_and_nouveau(self):
        self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        self.fake.add_card("0000:03:00.0", "nouveau", 100, rpm=False)
        eng = self.engine()
        ids = sorted(ch.id for ch in eng.channels)
        self.assertEqual(ids, ["pci:0000:03:00.0/pwm1", "pci:0000:81:00.0/pwm1"])
        nd = [ch for ch in eng.channels if ch.driver == "nouveau"][0]
        self.assertEqual(nd.pwm_max, 100)      # не хардкодим 255
        self.assertEqual(nd.rpm_max, None)     # тахометра нет

    def test_pwm_range_from_pwm_max(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255, pwm=128)
        eng = self.engine()
        r = eng.read_all()[0]
        self.assertAlmostEqual(r["pwm_pct"], 100.0 * 128 / 255, places=2)
        self.assertEqual(os.path.realpath(os.path.join(hw, "pwm1")),
                         os.path.realpath(os.path.join(eng.channels[0].hwmon, "pwm1")))


class TestCurve(unittest.TestCase):
    def test_interpolation(self):
        pts = [[20, 30], [60, 70], [80, 100]]
        self.assertAlmostEqual(fc.curve_pct(pts, 20), 30)
        self.assertAlmostEqual(fc.curve_pct(pts, 40), 50)
        self.assertAlmostEqual(fc.curve_pct(pts, 60), 70)
        self.assertAlmostEqual(fc.curve_pct(pts, 80), 100)
        self.assertAlmostEqual(fc.curve_pct(pts, 95), 100)   # выше последней точки
        self.assertAlmostEqual(fc.curve_pct(pts, 5), 30)     # ниже первой

    def test_floor_ceiling(self):
        pts = [[20, 30], [80, 100]]
        self.assertAlmostEqual(fc.curve_pct(pts, 95, floor=25, ceil=70), 70)
        self.assertAlmostEqual(fc.curve_pct(pts, 0, floor=25, ceil=100), 30)

    def test_parse(self):
        self.assertEqual(fc.parse_curve("20:30, 50:45"), [[20.0, 30.0], [50.0, 45.0]])
        self.assertEqual(fc.parse_curve("50=45;20=30"), [[20.0, 30.0], [50.0, 45.0]])
        with self.assertRaises(ValueError):
            fc.parse_curve("20-30")
        with self.assertRaises(ValueError):
            fc.parse_curve("20:130")


class TestWrite(Base):
    def test_apply_and_restore(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        eng = self.engine()
        ch = eng.channels[0]
        self.assertTrue(ch.writable)
        ch.apply(54)
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "1")
        self.assertEqual(self.fake.read(hw, "pwm1"), str(round(255 * 0.54)))
        ch.restore()
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "2")

    def test_manual_mode_sets_and_caps(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        eng = self.engine()
        cid = eng.channels[0].id
        eng.set_mode(cid, "manual", 90)
        # NEKOHUD_FAN_MAX_PCT=54 — жёсткий потолок для тестов
        self.assertLessEqual(int(self.fake.read(hw, "pwm1")), 138)
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "1")

    def test_auto_restores(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        eng = self.engine()
        cid = eng.channels[0].id
        eng.set_mode(cid, "manual", 40)
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "1")
        eng.set_mode(cid, "auto")
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "2")
        self.assertNotIn(cid, eng.controlled)

    def test_curve_mode_tick_writes_and_hysteresis(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255, temp=55)
        eng = self.engine()
        cid = eng.channels[0].id
        c = eng.ch_cfg(eng.channels[0])
        c["curve"] = [[20, 30], [50, 40], [65, 60], [85, 100]]
        c["floor_pct"] = 25
        eng.set_mode(cid, "curve")
        first = self.fake.read(hw, "pwm1")
        # при той же температуре (в пределах гистерезиса) запись не меняется
        for _ in range(3):
            eng.tick()
        self.assertEqual(self.fake.read(hw, "pwm1"), first)
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "1")

    def test_emergency_near_crit(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255, temp=86, crit=89)
        eng = self.engine()
        cid = eng.channels[0].id
        c = eng.ch_cfg(eng.channels[0])
        c["curve"] = [[20, 20], [85, 30]]
        c["floor_pct"] = 20
        eng.set_mode(cid, "curve")
        # 86°C >= crit-5 -> цель 100%, но тестовый потолок 54%
        self.assertEqual(int(self.fake.read(hw, "pwm1")), 138)

    def test_demo_never_writes(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255, pwm=75)
        eng = self.engine(demo=True)
        eng.set_mode(eng.channels[0].id, "manual", 90)
        eng.tick()
        self.assertEqual(self.fake.read(hw, "pwm1"), "75")
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "2")


class TestExitPolicy(Base):
    def test_default_saved_and_validated(self):
        self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        eng = self.engine()
        self.assertEqual(eng.on_exit_policy(), "hold")
        eng.set_on_exit("auto")
        self.assertEqual(self.engine().on_exit_policy(), "auto")   # пережило перезагрузку конфига
        with self.assertRaises(ValueError):
            eng.set_on_exit("nope")

    def test_active_channels(self):
        self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        self.fake.add_card("0000:03:00.0", "nouveau", 100, rpm=False)
        eng = self.engine()
        self.assertEqual(eng.active_channels(), [])
        eng.set_mode(eng.channels[0].id, "manual", 40)
        self.assertEqual([ch.id for ch in eng.active_channels()], [eng.channels[0].id])


class TestPluginTeardown(Base):
    class Ctx:
        def __init__(self, config_dir):
            self.config_dir = config_dir
            self.demo = False
            self.lang = "ru"

        def t(self, key):
            return key

    def test_policy_auto_restores(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        p = fc.Plugin()
        p.setup(self.Ctx(self.cfgdir))
        p.engine.discover()
        p.engine.load()
        p.engine.set_on_exit("auto")
        p.engine.set_mode(p.engine.channels[0].id, "manual", 40)
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "1")
        p.teardown()
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "2")

    def test_policy_keep_leaves_speed(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        p = fc.Plugin()
        p.setup(self.Ctx(self.cfgdir))
        p.engine.discover()
        p.engine.load()
        p.engine.set_on_exit("keep")
        p.engine.set_mode(p.engine.channels[0].id, "manual", 40)
        p.teardown()
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "1")

    def test_hold_falls_back_to_auto_without_script(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        p = fc.Plugin()
        p.setup(self.Ctx(self.cfgdir))
        p.engine.discover()
        p.engine.load()
        p.engine.set_on_exit("hold")
        p.engine.set_mode(p.engine.channels[0].id, "manual", 40)
        p.teardown()          # sys.argv[0] тестового раннера не умеет --fan-hold
        self.assertEqual(self.fake.read(hw, "pwm1_enable"), "2")


class TestPermission(Base):
    def test_readonly_channel_is_reported(self):
        hw = self.fake.add_card("0000:81:00.0", "amdgpu", 255)
        os.chmod(os.path.join(hw, "pwm1"), 0o444)
        eng = self.engine()
        self.assertFalse(eng.channels[0].writable)
        r = eng.read_all()[0]
        self.assertFalse(r["writable"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
