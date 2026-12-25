#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
NEKOHUD — маленький HUD-монитор для CPU и НЕСКОЛЬКИХ GPU.

Показывает:
  * загрузку / температуру / частоту CPU и RAM;
  * каждую GPU отдельно: загрузку, температуру, обороты кулера (если есть датчик),
    питание, VRAM, частоты, активных клиентов (по /dev/dri/renderD*);
  * какая карта реально выводит изображение (по подключённым выходам DRM);
  * каким рендерером работает OpenGL (аппаратный / llvmpipe) и какие Vulkan-устройства есть.

Работает поверх всех окон, перетаскивается ЛКМ, меню — ПКМ, Esc — скрыть.
Второй запуск того же бинарника показывает/скрывает окно (можно повесить на горячую клавишу).

Только stdlib + PyGObject (python3-gi) + psutil. Без личных данных в коде.
"""

import os
import sys
import glob
import json
import time
import signal
import shutil
import socket
import subprocess
import traceback
import threading
import importlib.util
import fcntl
from collections import deque

APP_ID = "io.github.templard.NekoHud"
APP_NAME = "NEKOHUD"
VERSION = "1.5.4"

HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config")), "nekohud")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
DATA_DIR = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.join(HOME, ".local", "share")), "nekohud")
SYSTEM_DIR = "/usr/share/nekohud"
# порядок: пользовательские плагины перекрывают установленные, системные — последние
PLUGIN_DIRS = (os.path.join(CONFIG_DIR, "plugins"),
               os.path.join(DATA_DIR, "plugins"),
               os.path.join(SYSTEM_DIR, "plugins"))
PLUGIN_API = 1

DEFAULTS = {
    "interval_ms": 1000,
    "scale": 1.0,
    "opacity": 0.86,
    "lang": "auto",          # auto | ru | en
    "compact": False,
    "width": 390,
    "position": None,        # [x, y]
    "always_on_top": True,
    "tray": True,
    "disks_expanded": False,
    "cpu_expanded": {},      # {"0": true, "1": false} — раскрытые сокеты
    "gpu_clients_expanded": {},   # {"0000:81:00.0": true} — раскрытые клиенты GPU
    "cpu_temp_min": 20,      # °C: синий на шкале цвета ядер
    "cpu_temp_max": 60,      # °C: красный
    "core_numbers": "hover",  # off | hover | always — номера потоков под квадратиками
    "plugins": {},           # {"fan_control": {"enabled": true, ...}}
    "modules": {
        "cpu": True,
        "ram": True,
        "gpus": True,
        "disks": True,
        "clients": True,
        "footer": True,
        "sparkline": True,
        "cores": True,
        "sockets": True,
    },
}

# ──────────────────────────────────────────────────────────────────────────────
#  i18n
# ──────────────────────────────────────────────────────────────────────────────

STRINGS = {
    "ru": {
        "screen": "Вывод",
        "soft": "софт",
        "hw": "hw",
        "cpu": "CPU",
        "ram": "RAM",
        "gpu": "GPU",
        "disks": "ДИСКИ",
        "disk": "диск",
        "temp": "t",
        "fan": "вент",
        "fan_pwm": "вент. ШИМ",
        "power": "PPT",
        "vram": "VRAM",
        "load": "нагр",
        "clocks": "част",
        "clients": "клиенты",
        "no_clients": "нет",
        "outputs": "выходы",
        "no_outputs": "нет выходов",
        "no_load": "нет счётчика",
        "nouveau_note": "nouveau: нагрузка недоступна",
        "footer": "ЛКМ — тащить · 2×ЛКМ — свернуть · ПКМ — меню · Esc — скрыть в трей",
        "menu_refresh": "Обновить сейчас",
        "menu_hide": "Скрыть в трей",
        "menu_show": "Показать",
        "menu_quit": "Выход",
        "menu_keep_above": "Поверх всех окон",
        "menu_disks_show": "Диски: развернуть",
        "menu_disks_hide": "Диски: свернуть",
        "menu_cpu_colors": "Цвета ядер…",
        "menu_core_numbers": "Номера ядер",
        "core_num_off": "Без номеров",
        "core_num_hover": "При наведении",
        "core_num_always": "Показывать всегда",
        "cpu_tmin": "Синий при, °C",
        "cpu_tmax": "Красный при, °C",
        "apply": "Применить",
        "cancel": "Отмена",
        "bad_temp_range": "Максимум должен быть больше минимума",
        "menu_compact": "Компактный режим",
        "menu_full": "Полный режим",
        "menu_opacity": "Прозрачность",
        "menu_interval": "Интервал",
        "menu_lang": "Язык",
        "menu_info": "Обновить инфо о рендере",
        "menu_snapshot": "Снимок в PNG…",
        "snapshot_saved": "Снимок сохранён: %s",
        "snapshot_failed": "Не удалось сохранить снимок",
        "menu_config": "Открыть папку конфига",
        "rpm": "об/мин",
        "pkg": "пакет",
        "cores": "ядер",
        "threads": "потоков",
        "master": "master",
        "compute": "compute",
        "present": "ВЫВОД",
        "gl": "GL",
        "vk": "VK",
    },
    "en": {
        "screen": "Display",
        "soft": "soft",
        "hw": "hw",
        "cpu": "CPU",
        "ram": "RAM",
        "gpu": "GPU",
        "disks": "DISKS",
        "disk": "disk",
        "temp": "t",
        "fan": "fan",
        "fan_pwm": "fan PWM",
        "power": "PPT",
        "vram": "VRAM",
        "load": "load",
        "clocks": "clk",
        "clients": "clients",
        "no_clients": "none",
        "outputs": "outputs",
        "no_outputs": "no outputs",
        "no_load": "no counter",
        "nouveau_note": "nouveau: no load counter",
        "footer": "LMB drag · 2×LMB collapse · RMB menu · Esc hide to tray",
        "menu_refresh": "Refresh now",
        "menu_hide": "Hide to tray",
        "menu_show": "Show",
        "menu_quit": "Quit",
        "menu_keep_above": "Always on top",
        "menu_disks_show": "Disks: expand",
        "menu_disks_hide": "Disks: collapse",
        "menu_cpu_colors": "Core colors…",
        "menu_core_numbers": "Core numbers",
        "core_num_off": "No numbers",
        "core_num_hover": "On hover",
        "core_num_always": "Always show",
        "cpu_tmin": "Blue at, °C",
        "cpu_tmax": "Red at, °C",
        "apply": "Apply",
        "cancel": "Cancel",
        "bad_temp_range": "Maximum must be greater than minimum",
        "menu_compact": "Compact mode",
        "menu_full": "Full mode",
        "menu_opacity": "Opacity",
        "menu_interval": "Interval",
        "menu_lang": "Language",
        "menu_info": "Refresh renderer info",
        "menu_snapshot": "Save PNG…",
        "snapshot_saved": "Snapshot saved: %s",
        "snapshot_failed": "Could not save snapshot",
        "menu_config": "Open config folder",
        "rpm": "rpm",
        "pkg": "pkg",
        "cores": "cores",
        "threads": "threads",
        "master": "master",
        "compute": "compute",
        "present": "DISPLAY",
        "gl": "GL",
        "vk": "VK",
    },
}


def detect_lang(pref):
    if pref in ("ru", "en"):
        return pref
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(var, "")
        if v.lower().startswith("ru"):
            return "ru"
        if v.lower().startswith("en"):
            return "en"
    return "en"


class T:
    def __init__(self, lang):
        self.lang = lang if lang in STRINGS else "en"
        self.table = STRINGS[self.lang]

    def __call__(self, key, *args):
        s = self.table.get(key, STRINGS["en"].get(key, key))
        return s.format(*args) if args else s


# ──────────────────────────────────────────────────────────────────────────────
#  sysfs / proc helpers
# ──────────────────────────────────────────────────────────────────────────────

def read_text(path, default=None):
    """sysfs-чтение через os.read: не держит GIL на медленных файлах (amdgpu power1_average)."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
    except OSError:
        return default
    try:
        data = os.read(fd, 512)
    except OSError:
        return default
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    return data.decode("utf-8", "replace").strip()


def read_int(path, default=None):
    v = read_text(path)
    if v is None or v == "":
        return default
    try:
        return int(float(v))
    except ValueError:
        return default


def read_link(path):
    try:
        return os.path.realpath(path)
    except OSError:
        return None


def human_bytes(n):
    if n is None:
        return "—"
    step = 1024.0
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < step or unit == "TiB":
            return ("%.1f %s" % (n, unit)) if unit != "B" else ("%d B" % n)
        n /= step
    return "—"


def human_hz(hz):
    if hz is None:
        return "—"
    if hz >= 1e9:
        return "%.2f GHz" % (hz / 1e9)
    return "%d MHz" % (hz / 1e6)


def human_rate(mbs):
    """Мегабайты/с -> компактно: 0, 340K, 12M, 1.2G."""
    if mbs is None:
        return "—"
    if mbs >= 1024:
        return "%.1fG" % (mbs / 1024.0)
    if mbs >= 10:
        return "%.0fM" % mbs
    if mbs >= 1:
        return "%.1fM" % mbs
    if mbs >= 0.05:
        return "%.0fK" % (mbs * 1024)
    return "0"


def human_size_short(n):
    """Байты -> коротко: 14.6G, 466G, 512M."""
    if not n:
        return "—"
    step = 1024.0
    for unit in ("B", "K", "M", "G", "T"):
        if abs(n) < step or unit == "T":
            if unit in ("G", "T") and n < 100:
                return "%.1f%s" % (n, unit)
            return "%.0f%s" % (n, unit)
        n /= step
    return "—"


# vendor id -> accent colour (R,G,B 0..1) for the section
VENDOR_COLORS = {
    "0x1002": (0.95, 0.36, 0.30),   # AMD
    "0x10de": (0.52, 0.78, 0.10),   # NVIDIA
    "0x8086": (0.30, 0.62, 0.95),   # Intel
}

GPU_ROLE_COLORS = {
    "present": (0.20, 0.82, 0.98),
}


class Gpu:
    """Одна DRM-карта + всё, что про неё можно узнать из sysfs/proc."""

    def __init__(self, card_path):
        self.card = os.path.basename(card_path)                 # card1
        self.dev_path = read_link(os.path.join(card_path, "device")) or ""
        self.driver = read_text(os.path.join(card_path, "device", "driver", "module", "uevent")) or ""
        if not self.driver:
            d = read_link(os.path.join(card_path, "device", "driver"))
            self.driver = os.path.basename(d) if d else "?"
        self.vendor_id = (read_text(os.path.join(card_path, "device", "vendor")) or "").lower()
        self.device_id = (read_text(os.path.join(card_path, "device", "device")) or "").lower()
        self.pci_addr = os.path.basename(self.dev_path) if self.dev_path else "?"
        if not self.pci_addr:
            # pci address = "0000:81:00.0" — последние 3 компонента пути
            parts = self.dev_path.split("/")
            self.pci_addr = ":".join(parts[-3:]) if len(parts) >= 3 else "?"
        self.accent = VENDOR_COLORS.get(self.vendor_id, (0.45, 0.72, 0.90))
        self.hwmon = self._find_hwmon(card_path)
        self.name = self._lookup_name()
        self.card_node = "/dev/dri/" + self.card
        self.render_node = self._find_render_node()
        self.outputs = self._find_outputs()
        self.boot_vga = read_text(os.path.join(card_path, "device", "boot_vga")) == "1"
        self.caps = {
            "busy": os.path.exists(os.path.join(card_path, "device", "gpu_busy_percent")),
            "vram": os.path.exists(os.path.join(card_path, "device", "mem_info_vram_total")),
            "fan_rpm": os.path.exists(os.path.join(self.hwmon or "/nonexistent", "fan1_input")),
            "fan_pwm": os.path.exists(os.path.join(self.hwmon or "/nonexistent", "pwm1")),
            "power": os.path.exists(os.path.join(self.hwmon or "/nonexistent", "power1_average")),
            "sclk": os.path.exists(os.path.join(self.hwmon or "/nonexistent", "freq1_input")),
            "mclk": os.path.exists(os.path.join(self.hwmon or "/nonexistent", "freq2_input")),
            "temp": os.path.exists(os.path.join(self.hwmon or "/nonexistent", "temp1_input")),
        }
        self.clients = []          # [(pid, comm)]
        self.last_sample = {}
        self.history = deque(maxlen=180)
        # hwmon на старых amdgpu читается до ~0.5 с и атрибуты блокируют друг друга,
        # поэтому все они читаются одним фоновым потоком, а UI берёт готовый снимок
        self._hw = {}
        self._busy_hist = deque(maxlen=4)
        self._hw_lock = threading.Lock()
        self._hw_seq = 0
        self._hw_stop = False
        self._hw_worker = None
        self._hw_worker = threading.Thread(target=self._hw_loop, daemon=True,
                                           name="hwmon-%s" % self.card)
        self._hw_worker.start()

    # -- discovery ------------------------------------------------------------
    @staticmethod
    def _find_hwmon(card_path):
        cands = glob.glob(os.path.join(card_path, "device", "hwmon", "hwmon*"))
        return cands[0] if cands else None

    def _find_render_node(self):
        for r in glob.glob("/sys/class/drm/renderD*"):
            if read_link(os.path.join(r, "device")) == self.dev_path:
                return "/dev/dri/" + os.path.basename(r)
        return None

    def _find_outputs(self):
        outs = []
        prefix = self.card + "-"
        for p in sorted(glob.glob("/sys/class/drm/%s-*" % self.card)):
            name = os.path.basename(p)
            if not name.startswith(prefix):
                continue
            if read_text(os.path.join(p, "status")) == "connected":
                outs.append(name[len(prefix):])
        return outs

    def _lookup_name(self):
        # 1) lspci -mm — поля: class, vendor, device, rev, subvendor, subdevice
        try:
            out = subprocess.run(
                ["lspci", "-s", self.pci_addr, "-mm"],
                capture_output=True, text=True, timeout=2,
            ).stdout.strip()
            if out:
                chunks, buf, inq = [], "", False
                for ch in out:
                    if ch == '"':
                        inq = not inq
                        continue
                    if ch == " " and not inq:
                        if buf:
                            chunks.append(buf)
                            buf = ""
                        continue
                    buf += ch
                if buf:
                    chunks.append(buf)
                if len(chunks) >= 4:
                    device = chunks[3] or chunks[2]
                    # "Vendor [Series Name]" -> содержимое последней скобки
                    if "[" in device and device.rstrip().endswith("]"):
                        inner = device[device.rfind("[") + 1:].rstrip("]").strip()
                        if inner:
                            device = inner
                    for junk in ("Series",):
                        device = device.replace(junk, "")
                    return " ".join(device.split())
        except (OSError, subprocess.SubprocessError):
            pass
        # 2) fallback — id + драйвер
        return "%s %s" % (self.driver, self.device_id or "?")

    # -- фоновое чтение hwmon -------------------------------------------------
    HW_FAST = ("temp1_input", "fan1_input", "fan1_max", "pwm1", "pwm1_max",
               "freq1_input", "freq2_input", "in0_input")
    HW_SLOW = ("power1_average", "power1_cap")

    DEV_ATTRS = ("gpu_busy_percent", "mem_info_vram_used", "mem_info_vram_total",
                 "mem_info_gtt_used", "mem_info_gtt_total")

    def _hw_loop(self):
        d = os.path.join("/sys/class/drm", self.card, "device")
        tick = 0
        while not self._hw_stop:
            vals = {}
            for name in self.DEV_ATTRS:
                v = read_int(os.path.join(d, name))
                if v is not None:
                    vals[name] = v
            if self.hwmon:
                for name in self.HW_FAST:
                    v = read_int(os.path.join(self.hwmon, name))
                    if v is not None:
                        vals[name] = v
                if tick % 3 == 0:          # медленное питание — раз в ~2 с
                    for name in self.HW_SLOW:
                        v = read_int(os.path.join(self.hwmon, name))
                        if v is not None:
                            vals[name] = v
            b = vals.get("gpu_busy_percent")
            if b is not None:
                self._busy_hist.append(b)
                vals["busy_avg"] = sum(self._busy_hist) / len(self._busy_hist)
            with self._hw_lock:
                self._hw.update(vals)
                self._hw_seq += 1
            tick += 1
            time.sleep(0.6)

    def stop(self):
        self._hw_stop = True

    def wait_hw(self, timeout=1.6):
        t0 = time.time()
        while self._hw_seq == 0 and (time.time() - t0) < timeout:
            time.sleep(0.02)

    # -- снимок ---------------------------------------------------------------
    def sample(self, clients_scan=None):
        with self._hw_lock:
            hw = dict(self._hw)
        s = {}
        s["busy_now"] = hw.get("gpu_busy_percent")
        s["busy"] = hw.get("busy_avg", s["busy_now"])
        temp = hw.get("temp1_input")
        s["temp"] = temp / 1000.0 if temp is not None else None
        s["fan_rpm"] = hw.get("fan1_input")
        s["fan_max"] = hw.get("fan1_max")
        pwm, pwm_max = hw.get("pwm1"), hw.get("pwm1_max") or 255
        s["fan_pwm"] = (100.0 * pwm / pwm_max) if pwm is not None else None
        pw = hw.get("power1_average")
        cap = hw.get("power1_cap")
        s["power"] = pw / 1e6 if pw is not None else None
        s["power_cap"] = (cap / 1e6) if cap else None
        s["sclk"] = hw.get("freq1_input")
        s["mclk"] = hw.get("freq2_input")
        vdd = hw.get("in0_input")
        s["vdd"] = vdd / 1000.0 if vdd is not None else None
        s["vram_used"] = hw.get("mem_info_vram_used")
        s["vram_total"] = hw.get("mem_info_vram_total")
        s["gtt_used"] = hw.get("mem_info_gtt_used")
        s["gtt_total"] = hw.get("mem_info_gtt_total")
        if clients_scan is not None:
            self.clients = clients_scan.get(self.render_node, [])
            self.card_clients = clients_scan.get(self.card_node, [])
        self.history.append(max(0, min(100, s["busy"]))) if s["busy"] is not None else self.history.append(0)
        self.last_sample = s
        return s


_GPU_CACHE = {"gpus": [], "at": 0.0}
_CLIENT_CACHE = {"map": {}, "at": 0.0}


def discover_gpus(force=False):
    """Кэш на 10 с: lspci/hwmon недёшевы, а горячее подключение — редкость."""
    now = time.time()
    if not force and _GPU_CACHE["at"] and (now - _GPU_CACHE["at"]) < 10:
        return _GPU_CACHE["gpus"]
    old = {g.card: g for g in _GPU_CACHE["gpus"]}
    cards = sorted(glob.glob("/sys/class/drm/card[0-9]"))
    gpus = []
    for c in cards:
        card = os.path.basename(c)
        g = old.get(card)
        if g is None:
            try:
                g = Gpu(c)
            except Exception:
                traceback.print_exc()
                continue
        else:
            g.outputs = g._find_outputs()        # выходы могут поменяться
        gpus.append(g)
    for card, g in old.items():
        if card not in [x.card for x in gpus]:
            g.stop()
    _GPU_CACHE["gpus"] = gpus
    _GPU_CACHE["at"] = now
    return gpus


def scan_drm_clients(force=False):
    """Возвращает {node: [(pid, comm, nfds)]} по /proc/*/fd — кто держит /dev/dri/*."""
    now = time.time()
    if not force and _CLIENT_CACHE["at"] and (now - _CLIENT_CACHE["at"]) < 10.0:
        return _CLIENT_CACHE["map"]
    result = {}
    for p in glob.glob("/proc/[0-9]*"):
        try:
            pid = int(os.path.basename(p))
        except ValueError:
            continue
        try:
            fds = os.listdir(os.path.join(p, "fd"))
        except OSError:
            continue
        comm = read_text(os.path.join(p, "comm"), "?")
        seen = set()
        for fd in fds:
            try:
                tgt = os.readlink(os.path.join(p, "fd", fd))
            except OSError:
                continue
            if not tgt.startswith("/dev/dri/"):
                continue
            if tgt in seen:
                continue
            seen.add(tgt)
            result.setdefault(tgt, []).append((pid, comm, 1))
    # dedupe by (pid, comm)
    out = {}
    for node, items in result.items():
        d = {}
        for pid, comm, n in items:
            key = (pid, comm)
            d[key] = d.get(key, 0) + n
        out[node] = sorted(((pid, comm, n) for (pid, comm), n in d.items()))
    _CLIENT_CACHE["map"] = out
    _CLIENT_CACHE["at"] = now
    return out


# ──────────────────────────────────────────────────────────────────────────────
#  Диски: список, температуры, активность (раскрываемый блок HUD)
# ──────────────────────────────────────────────────────────────────────────────

_DISK_LIST = {"items": [], "at": 0.0}
_DISK_TEMPS = {"map": {}, "at": 0.0}
_DISK_PREV = {}
_DISK_SKIP = ("loop", "ram", "zram", "sr", "fd", "dm-", "md")


def disk_list():
    """Физические диски (без loop/ram/разделов). Кэш 60 с."""
    now = time.time()
    if _DISK_LIST["items"] and (now - _DISK_LIST["at"]) < 60:
        return _DISK_LIST["items"]
    items = []
    try:
        out = subprocess.run(["lsblk", "-J", "-b", "-d", "-o",
                              "NAME,MODEL,VENDOR,SIZE,ROTA,RM,TYPE,TRAN"],
                             capture_output=True, text=True, timeout=4).stdout
        for d in json.loads(out).get("blockdevices", []):
            name = d.get("name") or ""
            if d.get("type") != "disk" or name.startswith(_DISK_SKIP):
                continue
            try:
                size = int(d.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            items.append({
                "name": name,
                "model": " ".join(str(d.get("model") or "").split()),
                "vendor": " ".join(str(d.get("vendor") or "").split()),
                "size": size,
                "rota": str(d.get("rota")) in ("1", "True", "true"),
                "rm": str(d.get("rm")) in ("1", "True", "true"),
                "tran": str(d.get("tran") or "").lower(),
            })
    except (OSError, ValueError, subprocess.SubprocessError):
        items = []
    if not items:
        for p in sorted(glob.glob("/sys/block/*")):
            name = os.path.basename(p)
            if name.startswith(_DISK_SKIP):
                continue
            items.append({
                "name": name,
                "model": " ".join((read_text(os.path.join(p, "device", "model")) or "").split()),
                "vendor": " ".join((read_text(os.path.join(p, "device", "vendor")) or "").split()),
                "size": (read_int(os.path.join(p, "size")) or 0) * 512,
                "rota": read_int(os.path.join(p, "queue", "rotational")) == 1,
                "rm": read_int(os.path.join(p, "removable")) == 1,
                "tran": "",
            })
    items.sort(key=lambda d: d["name"])
    _DISK_LIST["items"] = items
    _DISK_LIST["at"] = now
    return items


def disk_temps():
    """{имя диска: путь hwmon} — nvme, drivetemp, любой hwmon с temp1."""
    now = time.time()
    if _DISK_TEMPS["map"] and (now - _DISK_TEMPS["at"]) < 60:
        return _DISK_TEMPS["map"]
    mapping = {}
    blocks = {}
    for p in glob.glob("/sys/block/*"):
        blocks[os.path.basename(p)] = os.path.realpath(os.path.join(p, "device"))
    for h in glob.glob("/sys/class/hwmon/hwmon*"):
        if not os.path.exists(os.path.join(h, "temp1_input")):
            continue
        dev = os.path.realpath(os.path.join(h, "device"))
        if not dev or dev == "/" or "/hwmon/" in dev:
            continue
        for name, b in blocks.items():
            if not b:
                continue
            if dev == b or dev.startswith(b + "/") or b.startswith(dev + "/"):
                mapping.setdefault(name, h)
                break
    _DISK_TEMPS["map"] = mapping
    _DISK_TEMPS["at"] = now
    return mapping


_UDISKS = {"drives": {}, "at": 0.0, "vals": {}, "vals_at": 0.0}


def udisks_temps():
    """{устройство: °C} из UDisks2 Drive.Ata.SmartTemperature — SMART без root."""
    now = time.time()
    if _UDISKS["vals_at"] and (now - _UDISKS["vals_at"]) < 5.0:
        return _UDISKS["vals"]
    try:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        if not _UDISKS["drives"] or (now - _UDISKS["at"]) > 300:
            res = bus.call_sync("org.freedesktop.UDisks2", "/org/freedesktop/UDisks2",
                                "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
                                None, None, Gio.DBusCallFlags.NONE, 2000, None)
            objs = res.unpack()[0]
            drives = {}
            for path, ifaces in objs.items():
                if not path.startswith("/org/freedesktop/UDisks2/block_devices/"):
                    continue
                name = path.rsplit("/", 1)[-1]
                blk = ifaces.get("org.freedesktop.UDisks2.Block") or {}
                drv = blk.get("Drive")
                if drv is None:
                    continue
                dp = drv.unpack() if hasattr(drv, "unpack") else drv
                if dp and objs.get(dp, {}).get("org.freedesktop.UDisks2.Drive.Ata") is not None:
                    drives[name] = dp
            _UDISKS["drives"] = drives
            _UDISKS["at"] = now
        out = {}
        for name, dp in _UDISKS["drives"].items():
            try:
                r = bus.call_sync("org.freedesktop.UDisks2", dp,
                                  "org.freedesktop.DBus.Properties", "Get",
                                  GLib.Variant("(ss)", ("org.freedesktop.UDisks2.Drive.Ata",
                                                        "SmartTemperature")),
                                  None, Gio.DBusCallFlags.NONE, 800, None)
                kelvin = float(r.unpack()[0])
                if kelvin > 0:
                    out[name] = kelvin - 273.15
            except Exception:
                continue
        _UDISKS["vals"] = out
        _UDISKS["vals_at"] = now
        return out
    except Exception:
        return {}


def sample_disks():
    """Список дисков с температурой, занятостью (io_ticks) и R/W МБ/с."""
    disks = disk_list()
    temps = disk_temps()
    smart = udisks_temps()
    now = time.time()
    stats = {}
    try:
        with open("/proc/diskstats", "r", encoding="utf-8") as fh:
            for line in fh:
                f = line.split()
                if len(f) >= 14:
                    stats[f[2]] = (int(f[5]), int(f[9]), int(f[12]))
    except (OSError, ValueError):
        pass
    out = []
    for d in disks:
        name = d["name"]
        cur = stats.get(name)
        busy = rmb = wmb = None
        prev = _DISK_PREV.get(name)
        if cur is not None and prev is not None:
            dt = now - prev[3]
            if dt > 0:
                busy = min(100.0, max(0.0, 100.0 * (cur[2] - prev[2]) / (dt * 1000.0)))
                rmb = max(0.0, 512.0 * (cur[0] - prev[0]) / dt / 1e6)
                wmb = max(0.0, 512.0 * (cur[1] - prev[1]) / dt / 1e6)
        if cur is not None:
            _DISK_PREV[name] = (cur[0], cur[1], cur[2], now)
        hw = temps.get(name)
        temp = None
        if hw:
            v = read_int(os.path.join(hw, "temp1_input"))
            if v is not None:
                temp = v / 1000.0
        if temp is None and name in smart:
            temp = smart[name]
        out.append(dict(d, temp=temp, busy=busy, read_mbs=rmb, write_mbs=wmb))
    return out


_CLIENT_DETAILS = {}


def _parse_kib(line):
    try:
        return int(float(line.split(":", 1)[1].strip().split()[0]))
    except (IndexError, ValueError):
        return 0


def _parse_mem(line):
    """'drm-total-vram: 1032 KiB' / '2 MiB' -> КиБ."""
    parts = line.split(":", 1)[1].strip().split()
    if not parts:
        return 0
    try:
        val = float(parts[0])
    except ValueError:
        return 0
    unit = parts[1].lower() if len(parts) > 1 else "b"
    if unit.startswith("k"):
        return int(val)
    if unit.startswith("m"):
        return int(val * 1024)
    if unit.startswith("g"):
        return int(val * 1024 * 1024)
    return int(val / 1024)


def gpu_client_details(g):
    """Детали клиентов для раскрытого списка: VRAM и загрузка движка по fdinfo."""
    key = getattr(g, "pci_addr", None) or getattr(g, "card", "?")
    now = time.time()
    cached = _CLIENT_DETAILS.get(key)
    if cached and (now - cached[0]) < 1.0:
        return cached[1]
    if getattr(g, "demo_details", None) is not None:
        _CLIENT_DETAILS[key] = (now, g.demo_details)
        return g.demo_details
    node = getattr(g, "render_node", None)
    card_node = getattr(g, "card_node", None)
    pids = {}
    for pid, comm, _n in (list(getattr(g, "clients", []) or []) +
                          list(getattr(g, "card_clients", []) or [])):
        pids.setdefault(pid, comm)
    total = ((getattr(g, "last_sample", {}) or {}).get("vram_total") or 0)
    rows = []
    for pid, comm in sorted(pids.items()):
        eng = 0
        vram_res = vram_tot = gtt_res = gtt_tot = 0
        have_eng = False
        try:
            fds = os.listdir("/proc/%d/fd" % pid)
        except OSError:
            fds = []
        for fd in fds:
            fp = "/proc/%d/fd/%s" % (pid, fd)
            try:
                tgt = os.readlink(fp)
            except OSError:
                continue
            if tgt not in (node, card_node):
                continue
            try:
                with open("/proc/%d/fdinfo/%s" % (pid, fd), "r",
                          encoding="utf-8", errors="replace") as fh:
                    info = fh.read()
            except OSError:
                info = ""
            for line in info.splitlines():
                if line.startswith("drm-resident-vram:"):
                    vram_res += _parse_mem(line)
                elif line.startswith("drm-total-vram:"):
                    vram_tot += _parse_mem(line)
                elif line.startswith("drm-memory-vram:"):      # старый формат
                    vram_tot += _parse_mem(line)
                elif line.startswith("drm-resident-gtt:"):
                    gtt_res += _parse_mem(line)
                elif line.startswith("drm-total-gtt:"):
                    gtt_tot += _parse_mem(line)
                elif line.startswith("drm-memory-gtt:"):
                    gtt_tot += _parse_mem(line)
                elif line.startswith("drm-engine-"):
                    eng += _parse_kib(line)
                    have_eng = True
        vram = vram_res or vram_tot
        gtt = gtt_res or gtt_tot
        prev = _CLIENT_DETAILS.get(("engine", node, pid))
        epct = None
        if have_eng:
            if prev:
                dt = now - prev[0]
                if dt > 0:
                    epct = min(100.0, 100.0 * max(0, eng - prev[1]) / (dt * 1e9))
            _CLIENT_DETAILS[("engine", node, pid)] = (now, eng)
        rows.append({
            "pid": pid,
            "comm": comm,
            "vram_kib": vram,
            "gtt_kib": gtt,
            "vram_pct": (100.0 * vram * 1024 / total) if total else None,
            "engine_pct": epct,
        })
    _CLIENT_DETAILS[key] = (now, rows)
    return rows


class RenderInfo:
    """Кто рендерит OpenGL и какие Vulkan-устройства есть (обновляется редко)."""

    def __init__(self):
        self.gl = "?"
        self.gl_soft = False
        self.vk = []
        self.loaded_at = 0
        self.ttl = 15
        self._lock = threading.Lock()

    def refresh(self, force=False, blocking=False):
        now = time.time()
        if not force and (now - self.loaded_at) < self.ttl:
            return
        if blocking:
            self._do_refresh()
            return
        if not self._lock.acquire(blocking=False):
            return                      # уже опрашиваем в фоне
        threading.Thread(target=self._do_refresh, daemon=True).start()

    def _do_refresh(self):
        try:
            gl, soft = self._probe_gl()
            vk = self._probe_vk()
            self.loaded_at = time.time()
            self.gl, self.gl_soft, self.vk = gl, soft, vk
        except Exception:
            traceback.print_exc()
        finally:
            try:
                self._lock.release()
            except RuntimeError:
                pass

    @staticmethod
    def _probe_gl():
        exe = shutil.which("glxinfo")
        if not exe:
            return "?", False
        try:
            out = subprocess.run([exe, "-B"], capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            return "?", False
        dev = None
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("Device:"):
                dev = line.split(":", 1)[1].strip()
                dev = dev.rsplit("(", 1)[0].strip()
                break
            if line.startswith("OpenGL renderer string:"):
                dev = line.split(":", 1)[1].strip()
        soft = bool(dev and "llvmpipe" in dev.lower()) or bool(dev and "softpipe" in dev.lower())
        return dev or "?", soft

    @staticmethod
    def _probe_vk():
        exe = shutil.which("vulkaninfo")
        if not exe:
            return []
        try:
            out = subprocess.run([exe, "--summary"], capture_output=True, text=True, timeout=6).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        names = []
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("deviceName"):
                name = line.split("=", 1)[1].strip()
                if name and name not in names:
                    names.append(name)
        return names


_CPU_TOPOLOGY = {"pkgs": [], "at": 0.0}


def cpu_packages():
    """Номер физического пакета (сокета) для каждого логического CPU."""
    now = time.time()
    if _CPU_TOPOLOGY["pkgs"] and (now - _CPU_TOPOLOGY["at"]) < 300:
        return _CPU_TOPOLOGY["pkgs"]
    n = os.cpu_count() or 0
    pkgs = []
    for i in range(n):
        v = read_int("/sys/devices/system/cpu/cpu%d/topology/physical_package_id" % i)
        pkgs.append(v if v is not None else 0)
    if not any(pkgs):
        pkgs = [0] * n
    _CPU_TOPOLOGY["pkgs"] = pkgs
    _CPU_TOPOLOGY["at"] = now
    return pkgs


_CPU_MODELS = {"map": {}, "at": 0.0}


def cpu_models():
    """{физический сокет: 'model name'} из /proc/cpuinfo. Кэш 5 минут."""
    now = time.time()
    if _CPU_MODELS["map"] and (now - _CPU_MODELS["at"]) < 300:
        return _CPU_MODELS["map"]
    models, cur, fallback = {}, {}, None

    def flush(block):
        nonlocal fallback
        name = block.get("model name")
        if not name:
            return
        pkg = block.get("physical id")
        pkg = int(pkg) if pkg and pkg.isdigit() else 0
        models.setdefault(pkg, name)
        fallback = fallback or name

    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    flush(cur)
                    cur = {}
                    continue
                key, _, val = line.partition(":")
                key = key.strip()
                if key in ("model name", "physical id"):
                    cur[key] = " ".join(val.split())
        flush(cur)
    except OSError:
        pass
    if not models and fallback:
        models = {0: fallback}
    _CPU_MODELS["map"] = models
    _CPU_MODELS["at"] = now
    return models


_CPU_CORE_IDS = {"ids": [], "at": 0.0}


def cpu_core_ids():
    """Номер физического ядра внутри сокета для каждого логического CPU."""
    now = time.time()
    if _CPU_CORE_IDS["ids"] and (now - _CPU_CORE_IDS["at"]) < 300:
        return _CPU_CORE_IDS["ids"]
    n = os.cpu_count() or 0
    ids = [read_int("/sys/devices/system/cpu/cpu%d/topology/core_id" % i) for i in range(n)]
    _CPU_CORE_IDS["ids"] = ids
    _CPU_CORE_IDS["at"] = now
    return ids


_CPU_LOGICAL = {"flags": [], "at": 0.0}


def cpu_logical():
    """True для логических (SMT) потоков: второй и следующие sibling одного ядра.

    Физическое ядро (первый CPU в группе core_id) красится по температуре,
    логические потоки — всегда холодным синим: температура у них общая.
    """
    now = time.time()
    if _CPU_LOGICAL["flags"] and (now - _CPU_LOGICAL["at"]) < 300:
        return _CPU_LOGICAL["flags"]
    n = os.cpu_count() or 0
    pkgs = cpu_packages()
    cids = cpu_core_ids()
    seen = {}
    flags = [False] * n
    for i in range(n):
        cid = cids[i] if i < len(cids) else None
        if cid is None:
            continue
        key = (pkgs[i] if i < len(pkgs) else 0, cid)
        if key in seen:
            flags[i] = True
        else:
            seen[key] = i
    _CPU_LOGICAL["flags"] = flags
    _CPU_LOGICAL["at"] = now
    return flags


_FREQ_PATHS = {"paths": [], "at": 0.0}


def cpu_freq_paths():
    now = time.time()
    if _FREQ_PATHS["paths"] and (now - _FREQ_PATHS["at"]) < 300:
        return _FREQ_PATHS["paths"]
    paths = glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq")

    def num(p):
        try:
            return int(p.split("/cpu")[-1].split("/")[0])
        except ValueError:
            return 0

    paths.sort(key=num)
    _FREQ_PATHS["paths"] = paths
    _FREQ_PATHS["at"] = now
    return paths


def cpu_freqs_mhz():
    out = []
    for p in cpu_freq_paths():
        v = read_int(p)                       # kHz
        out.append(v / 1000.0 if v else None)
    return out


class CpuStat:
    """Загрузка из /proc/stat — один источник правды для среднего и для сокетов."""

    FIELDS = 8          # user nice system idle iowait irq softirq steal

    def __init__(self):
        self.prev = None

    @staticmethod
    def _read():
        per, agg = [], None
        try:
            with open("/proc/stat", "r", encoding="utf-8") as fh:
                for line in fh:
                    if not line.startswith("cpu"):
                        break
                    parts = line.split()
                    if parts[0] == "cpu":
                        agg = [int(x) for x in parts[1:9]]
                    elif parts[0][3:].isdigit():
                        per.append([int(x) for x in parts[1:9]])
        except (OSError, ValueError):
            return None, None
        return per, agg

    @staticmethod
    def _busy(v):
        return v[0] + v[1] + v[2] + v[5] + v[6] + v[7]

    @staticmethod
    def _total(v):
        return v[0] + v[1] + v[2] + v[3] + v[4] + v[5] + v[6] + v[7]

    def prime(self):
        per, agg = self._read()
        if per is not None:
            self.prev = (per, agg)

    def sample(self):
        """(per_core[(busy,total)], (busy,total)) за интервал; None на первом вызове."""
        per, agg = self._read()
        if per is None or agg is None:
            return None
        prev, self.prev = self.prev, (per, agg)
        if prev is None:
            return None
        pp, pa = prev
        deltas = []
        for cur, old in zip(per, pp):
            deltas.append((max(0, self._busy(cur) - self._busy(old)),
                           max(0, self._total(cur) - self._total(old))))
        return deltas, (max(0, self._busy(agg) - self._busy(pa)),
                        max(0, self._total(agg) - self._total(pa)))


def pct(db, dt):
    return (100.0 * db / dt) if dt > 0 else 0.0


def fmt_mhz(v):
    if not v:
        return None
    return ("%.2f GHz" % (v / 1000.0)) if v >= 1000 else ("%.0f MHz" % v)


_CPULOAD = CpuStat()
_CPULOAD.prime()


_CPU_TEMP_CACHE = {"paths": [], "at": 0.0}


def cpu_package_temps():
    """Температуры пакетов CPU напрямую из hwmon (без psutil: тот лезет и в GPU-hwmon,
    где чтение на старых amdgpu блокируется на полсекунды). Пути кэшируются на минуту."""
    now = time.time()
    if not _CPU_TEMP_CACHE["paths"] or (now - _CPU_TEMP_CACHE["at"]) > 60:
        paths = []
        for h in glob.glob("/sys/class/hwmon/hwmon*"):
            chip = read_text(os.path.join(h, "name"))
            if chip not in ("coretemp", "k10temp", "zenpower"):
                continue
            for p in glob.glob(os.path.join(h, "temp*_input")):
                label = read_text(p[:-6] + "_label") or ""
                if "Package" in label:
                    tail = label.strip().split()[-1]
                    pkg = int(tail) if tail.isdigit() else 0
                elif label in ("Tdie", "Tctl"):
                    pkg = 0
                elif label.startswith("Tccd"):
                    pkg = int(label[4:]) if label[4:].isdigit() else 0
                else:
                    continue
                paths.append((pkg, p))
        _CPU_TEMP_CACHE["paths"] = paths
        _CPU_TEMP_CACHE["at"] = now
    temps = {}
    for pkg, p in _CPU_TEMP_CACHE["paths"]:
        v = read_int(p)
        if v is not None:
            temps[int(pkg)] = v / 1000.0
    return temps


_CORE_TEMP_PATHS = {"paths": {}, "at": 0.0}


def cpu_core_temp_paths():
    """{(пакет, ядро): путь temp*_input} из coretemp. Кэш на минуту."""
    now = time.time()
    if _CORE_TEMP_PATHS["paths"] and (now - _CORE_TEMP_PATHS["at"]) < 60:
        return _CORE_TEMP_PATHS["paths"]
    paths = {}
    for h in glob.glob("/sys/class/hwmon/hwmon*"):
        chip = read_text(os.path.join(h, "name"))
        if chip != "coretemp":
            continue
        pkg = None
        inputs = glob.glob(os.path.join(h, "temp*_input"))
        for p in inputs:
            label = read_text(p[:-6] + "_label") or ""
            if label.startswith("Package id "):
                tail = label[len("Package id "):].strip()
                if tail.isdigit():
                    pkg = int(tail)
                break
        if pkg is None:
            continue
        for p in inputs:
            label = read_text(p[:-6] + "_label") or ""
            if label.startswith("Core "):
                tail = label[len("Core "):].strip()
                if tail.isdigit():
                    paths[(pkg, int(tail))] = p
    _CORE_TEMP_PATHS["paths"] = paths
    _CORE_TEMP_PATHS["at"] = now
    return paths


def cpu_core_temps():
    """{(пакет, ядро): °C} — для цвета квадратиков потоков."""
    out = {}
    for key, p in cpu_core_temp_paths().items():
        v = read_int(p)
        if v is not None:
            out[key] = v / 1000.0
    return out


def sample_cpu(delay=None):
    import psutil
    if delay:
        _CPULOAD.prime()
        time.sleep(delay)
    data = _CPULOAD.sample()
    pkgs = cpu_packages()
    if data is None:
        deltas, (tdb, tdt) = [], (0, 0)
        cpus = [0.0] * len(pkgs)
    else:
        deltas, (tdb, tdt) = data
        cpus = [pct(db, dt) for db, dt in deltas]
    total = pct(tdb, tdt)

    freqs = cpu_freqs_mhz()
    temps = cpu_package_temps()
    core_t = cpu_core_temps()
    core_ids = cpu_core_ids()
    logical = cpu_logical()
    models = cpu_models()
    cpu_temps = []
    for i in range(len(pkgs)):
        cid = core_ids[i] if i < len(core_ids) else None
        cpu_temps.append(core_t.get((pkgs[i], cid)) if cid is not None else None)

    # агрегируем по физическим сокетам (по сумме тиков, а не средним процентов)
    group = {}
    for i, _v in enumerate(cpus):
        pkg = pkgs[i] if i < len(pkgs) else 0
        g = group.setdefault(pkg, {"cores": 0, "db": 0.0, "dt": 0.0, "freqs": [],
                                   "threads": [], "phys": set()})
        g["cores"] += 1
        g["threads"].append(i)
        cid = core_ids[i] if i < len(core_ids) else None
        if cid is not None:
            g["phys"].add(cid)
        if i < len(deltas):
            g["db"] += deltas[i][0]
            g["dt"] += deltas[i][1]
        if i < len(freqs) and freqs[i]:
            g["freqs"].append(freqs[i])

    packages = []
    for pkg in sorted(group):
        g = group[pkg]
        fl = g["freqs"]
        packages.append({
            "id": pkg,
            "load": pct(g["db"], g["dt"]),
            "temp": temps.get(pkg),
            "cores": g["cores"],
            "threads": g["threads"],
            "phys_cores": len(g["phys"]) or None,
            "freq": (sum(fl) / len(fl)) if fl else None,
            "model": models.get(pkg),
        })

    valid = [f for f in freqs if f]
    vm = psutil.virtual_memory()
    return {
        "cpus": cpus,
        "total": total,
        "freq": (sum(valid) / len(valid)) if valid else None,
        "temps": temps,
        "cpu_temps": cpu_temps,
        "logical": logical,
        "model": models.get(0) or (sorted(models.values())[0] if models else None),
        "models": models,
        "packages": packages,
        "ram_used": vm.used,
        "ram_total": vm.total,
        "ram_pct": getattr(vm, "percent", 0),
    }


RENDER = RenderInfo()

# ──────────────────────────────────────────────────────────────────────────────
#  Демо-данные (--demo): скриншоты и проверка раскладки без железа
# ──────────────────────────────────────────────────────────────────────────────

class DemoGpu:
    def __init__(self, name, driver, accent, outputs, sample, history, clients):
        self.card = "cardX"
        self.pci_addr = "0000:00:00.0"
        self.card_node = None
        self.render_node = None
        self.card_clients = []
        self.driver = driver
        self.name = name
        self.outputs = outputs
        self.boot_vga = bool(outputs)
        self.accent = accent
        self.clients = clients
        self.demo_details = [
            {"pid": pid, "comm": comm, "vram_kib": 0, "gtt_kib": 0,
             "vram_pct": 34.0 + i * 18, "engine_pct": 62.0 + i * 9}
            for i, (pid, comm, _n) in enumerate(clients)
        ]
        self.history = deque(history, maxlen=180)
        self.last_sample = sample
        self.caps = {"busy": sample.get("busy") is not None}


class DemoRender:
    def __init__(self):
        self.gl = "llvmpipe (LLVM, 256 bits)"
        self.gl_soft = True
        self.vk = ["Sample GPU A (RADV)", "llvmpipe"]

    def refresh(self, *a, **kw):
        return None


class DemoSnapshot:
    def __init__(self):
        self.cpu = {
            "total": 37.0,
            "cpus": [12, 44, 8, 61, 3, 27, 55, 9, 18, 72, 5, 33, 41, 7, 23, 64,
                     11, 38, 2, 49, 15, 58, 6, 29, 44, 10, 66, 21, 4, 35, 52, 8,
                     25, 61, 13, 47, 3, 31, 56, 9],
            "cpu_temps": [14, 22, 24, 31, 35, 38, 41, 44, 46, 48, 50, 52, 54, 56, 58, 59,
                          61, 63, 64, 66, 67, 68, 69, 70, 71, 72, 73, 74, 75, 76, 78, 80,
                          82, 84, 27, 29, 33, 36, 43, 47],
            "logical": [False] * 10 + [True] * 10 + [False] * 10 + [True] * 10,
            "freq": 3120.0,
            "temps": {0: 47.0, 1: 49.0},
            "model": "Example CPU @ 3.20GHz",
            "models": {0: "Example CPU @ 3.20GHz",
                       1: "Example CPU @ 3.20GHz"},
            "packages": [
                {"id": 0, "load": 41.0, "temp": 47.0, "cores": 20, "phys_cores": 10,
                 "threads": list(range(0, 20)), "freq": 3180.0,
                 "model": "Example CPU @ 3.20GHz"},
                {"id": 1, "load": 33.0, "temp": 49.0, "cores": 20, "phys_cores": 10,
                 "threads": list(range(20, 40)), "freq": 3040.0,
                 "model": "Example CPU @ 3.20GHz"},
            ],
            "ram_used": 36 * 1024 ** 3,
            "ram_total": 126 * 1024 ** 3,
            "ram_pct": 28.6,
        }
        self.disks = [
            {"name": "nvme0n1", "model": "Sample NVMe 512G", "size": 512 * 1024 ** 3,
             "rota": False, "tran": "nvme", "temp": 47.0, "busy": 3.0,
             "read_mbs": 12.4, "write_mbs": 0.6},
            {"name": "sda", "model": "Sample SSD 500G", "size": 466 * 1024 ** 3,
             "rota": False, "tran": "sata", "temp": 38.0, "busy": 0.0,
             "read_mbs": 0.0, "write_mbs": 0.0},
            {"name": "sdb", "model": "Sample SSD 480G", "size": 447 * 1024 ** 3,
             "rota": False, "tran": "sata", "temp": 41.0, "busy": 12.0,
             "read_mbs": 1.8, "write_mbs": 22.0},
            {"name": "sdc", "model": "Flash Drive", "vendor": "",
             "size": 15 * 1024 ** 3, "rota": True, "rm": True, "tran": "usb",
             "temp": None, "busy": 0.0, "read_mbs": 0.0, "write_mbs": 0.0},
        ]
        self.render = DemoRender()
        self.gpus = [
            DemoGpu("Sample GPU A", "amdgpu", (0.95, 0.36, 0.30), [],
                    {"busy": 87, "temp": 71.0, "fan_rpm": 2740, "fan_max": 4200,
                     "fan_pwm": 78.0, "power": 168.0, "power_cap": 275.0,
                     "sclk": 1050000000, "mclk": 500000000, "vdd": 1.21,
                     "vram_used": int(3.4 * 1024 ** 3), "vram_total": 4 * 1024 ** 3,
                     "gtt_used": 0, "gtt_total": 0},
                    [20, 35, 60, 88, 72, 91, 85, 64, 92, 78],
                    [(1000, "game-engine", 1), (1001, "video-editor", 1)]),
            DemoGpu("Sample GPU B", "nouveau", (0.52, 0.78, 0.10), ["DVI-I-1", "VGA-1"],
                    {"busy": None, "temp": 52.0, "fan_rpm": None, "fan_max": None,
                     "fan_pwm": 34.0, "power": None, "power_cap": None,
                     "sclk": None, "mclk": None, "vdd": None,
                     "vram_used": None, "vram_total": None,
                     "gtt_used": None, "gtt_total": None},
                    [], []),
        ]
        self.gpus[0].pci_addr = "0000:01:00.0"
        self.gpus[1].pci_addr = "0000:02:00.0"

    def presenting_gpus(self):
        return [g for g in self.gpus if g.outputs]





# ──────────────────────────────────────────────────────────────────────────────
#  Snapshot (используется и в GUI, и в --once / --json)
# ──────────────────────────────────────────────────────────────────────────────

class Snapshot:
    def __init__(self, cpu_delay=None, blocking_render=False, with_clients=True):
        self.cpu = sample_cpu(cpu_delay)
        self.gpus = discover_gpus()
        self.disks = sample_disks()
        clients = scan_drm_clients() if with_clients else {}
        for g in self.gpus:
            if blocking_render:
                g.wait_hw()
            g.sample(clients)
        self.render = RENDER
        self.render.refresh(blocking=blocking_render)

    def presenting_gpus(self):
        return [g for g in self.gpus if g.outputs]

    def as_dict(self):
        return {
            "cpu": {
                "total": round(self.cpu["total"], 1),
                "freq_mhz": self.cpu["freq"],
                "model": self.cpu.get("model"),
                "models": {str(k): v for k, v in (self.cpu.get("models") or {}).items()},
                "temp_c": self.cpu["temps"],
                "cpu_temps": self.cpu.get("cpu_temps"),
                "logical": self.cpu.get("logical"),
                "packages": self.cpu.get("packages", []),
                "ram": {
                    "used": self.cpu["ram_used"],
                    "total": self.cpu["ram_total"],
                    "percent": self.cpu["ram_pct"],
                },
            },
            "render": {"gl": self.render.gl, "software": self.render.gl_soft, "vulkan": self.render.vk},
            "disks": self.disks,
            "gpus": [
                {
                    "card": g.card,
                    "pci": g.pci_addr,
                    "driver": g.driver,
                    "name": g.name,
                    "outputs": g.outputs,
                    "boot_vga": g.boot_vga,
                    "stats": g.last_sample,
                    "clients": [{"pid": p, "name": c} for p, c, _ in g.clients],
                }
                for g in self.gpus
            ],
        }

    def as_text(self, t):
        lines = []
        lines.append("%s %s" % (APP_NAME, VERSION))
        cpu = self.cpu
        temps = [v for v in cpu["temps"].values() if v]
        tstr = ("/".join("%.0f" % v for v in sorted(temps)[:2]) + "°C") if temps else "—"
        fstr = "%.2f GHz" % (cpu["freq"] / 1000.0) if cpu["freq"] else "—"
        lines.append("%-4s %5.1f%%  %s  %s" % (t("cpu"), cpu["total"], tstr, fstr))
        if cpu.get("model"):
            lines.append("     %s" % cpu["model"])
        if len(cpu.get("packages") or []) > 1:
            for pk in cpu["packages"]:
                extra = ("  %.0f°C" % pk["temp"]) if pk.get("temp") is not None else ""
                fq = ("  %s" % fmt_mhz(pk["freq"])) if pk.get("freq") else ""
                lines.append("     CPU%d %5.1f%%%s%s" % (pk["id"], pk["load"], fq, extra))
        lines.append("%-4s %5.1f%%  %s / %s" % (
            t("ram"), cpu["ram_pct"], human_bytes(cpu["ram_used"]), human_bytes(cpu["ram_total"])))
        if self.disks:
            parts = []
            for d in self.disks:
                bits = [d["name"]]
                bits.append(("%.0f°C" % d["temp"]) if d.get("temp") is not None else "—")
                if d.get("busy") is not None:
                    bits.append("%.0f%%" % d["busy"])
                parts.append(" ".join(bits))
            lines.append("%s: %s" % (t("disks"), " | ".join(parts)))
        pres = ", ".join("%s" % a.name for a in self.presenting_gpus()) or "—"
        lines.append("%s: %s | GL: %s%s" % (
            t("screen"), pres, self.render.gl, " (%s)" % t("soft") if self.render.gl_soft else ""))
        for g in self.gpus:
            s = g.last_sample
            bits = []
            bits.append("%5s%%" % (("%d" % s["busy"]) if s.get("busy") is not None else "—"))
            if s.get("temp") is not None:
                bits.append("%.0f°C" % s["temp"])
            if s.get("fan_rpm"):
                bits.append("%d %s" % (s["fan_rpm"], t("rpm")))
            elif s.get("fan_pwm") is not None:
                bits.append("%.0f%% %s" % (s["fan_pwm"], t("fan_pwm")))
            if s.get("power"):
                bits.append("%.0f W" % s["power"])
            if s.get("vram_total"):
                bits.append("VRAM %s/%s" % (human_bytes(s.get("vram_used")), human_bytes(s["vram_total"])))
            lines.append("%s [%s] %s | %s | %s" % (
                t("gpu"), g.driver, g.name, " ".join(bits),
                "out: " + ",".join(g.outputs) if g.outputs else t("no_outputs")))
            if g.clients:
                lines.append("     %s: %s" % (t("clients"),
                                              ", ".join(sorted({c for _, c, _ in g.clients}))))
        return "\n".join(lines)


# ──────────────────────────────────────────────────────────────────────────────
#  Config
# ──────────────────────────────────────────────────────────────────────────────

def load_config():
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            user = json.load(fh)
        if isinstance(user, dict):
            for k, v in user.items():
                if k == "modules" and isinstance(v, dict):
                    cfg["modules"].update({kk: bool(vv) for kk, vv in v.items()})
                elif k == "plugins" and isinstance(v, dict):
                    for pid, pcfg in v.items():
                        if isinstance(pcfg, dict) and isinstance(cfg["plugins"].get(pid), dict):
                            cfg["plugins"][pid].update(pcfg)
                        else:
                            cfg["plugins"][pid] = pcfg
                elif k in cfg:
                    cfg[k] = v
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)
    except OSError:
        pass


# ──────────────────────────────────────────────────────────────────────────────
#  Плагины
# ──────────────────────────────────────────────────────────────────────────────

class PluginContext:
    """Стабильное API плагина: конфиг, язык, лог, каталоги. Без внутренностей HUD."""

    def __init__(self, cfg, t, demo=False):
        self.cfg = cfg
        self.t = t
        self.lang = getattr(t, "lang", "ru")
        self.demo = demo
        self.config_dir = CONFIG_DIR
        self.data_dir = DATA_DIR

    def settings(self, pid):
        return (self.cfg.get("plugins") or {}).get(pid) or {}

    def log(self, *args):
        dprint("[plugin]", *args)


class PluginHost:
    """Плагины из ~/.local/share/nekohud/plugins (установленные) и ~/.config/nekohud/plugins.

    Контракт: PLUGIN = {"id", "name", "api", "version"} + class Plugin с
    необязательными setup(ctx) / tick(snap) / block(canvas, snap) / menu() /
    cli(argv) / teardown(). Любая ошибка выключает только этот плагин.
    """

    def __init__(self, cfg, t, demo=False):
        self.cfg = cfg
        self.ctx = PluginContext(cfg, t, demo)
        self.items = []
        self.errors = []

    def load(self):
        seen = set()
        for d in PLUGIN_DIRS:
            for path in sorted(glob.glob(os.path.join(d, "*.py"))):
                name = os.path.basename(path)[:-3]
                if name.startswith("_") or name in seen:
                    continue
                seen.add(name)          # пользовательский каталог перекрывает установленный
                self._load_one(path, name)
        return self

    def _load_one(self, path, name):
        try:
            spec = importlib.util.spec_from_file_location("nekohud_plugin_%s" % name, path)
            if spec is None or spec.loader is None:
                raise RuntimeError("не удалось создать import spec")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            meta = getattr(mod, "PLUGIN", None)
            if not isinstance(meta, dict) or not meta.get("id"):
                raise RuntimeError("нет манифеста PLUGIN = {...}")
            if int(meta.get("api", 0)) != PLUGIN_API:
                raise RuntimeError("api=%s, поддерживается %s" % (meta.get("api"), PLUGIN_API))
            settings = (self.cfg.get("plugins") or {}).get(meta["id"]) or {}
            if settings.get("enabled", True) is False:
                dprint("[plugin] %s отключён в config.json" % meta["id"])
                return
            cls = getattr(mod, "Plugin", None)
            if cls is None:
                raise RuntimeError("нет class Plugin")
            obj = cls()
            setup = getattr(obj, "setup", None)
            if callable(setup):
                setup(self.ctx)
            self.items.append({"id": meta["id"], "meta": meta, "plugin": obj, "path": path})
            dprint("[plugin] %s <- %s" % (meta["id"], path))
        except Exception as exc:
            self.errors.append((name, str(exc)))
            print("не загружен плагин %s: %s" % (name, exc), file=sys.stderr)

    def _drop(self, it, where):
        traceback.print_exc()
        self.errors.append((it["id"], where))
        try:
            it["plugin"].teardown(emergency=True)
        except TypeError:
            try:
                it["plugin"].teardown()
            except Exception:
                traceback.print_exc()
        except Exception:
            traceback.print_exc()
        if it in self.items:
            self.items.remove(it)

    def tick(self, snap):
        for it in list(self.items):
            try:
                it["plugin"].tick(snap)
            except Exception:
                self._drop(it, "tick")

    def draw(self, canvas, snap):
        for it in list(self.items):
            try:
                it["plugin"].block(canvas, snap)
            except Exception:
                self._drop(it, "block")

    def menu(self):
        out = []
        for it in list(self.items):
            try:
                for entry in it["plugin"].menu() or []:
                    out.append(entry)
            except Exception:
                self._drop(it, "menu")
        return out

    def cli(self, argv):
        """Первый плагин, вернувший число, задаёт код выхода."""
        for it in list(self.items):
            fn = getattr(it["plugin"], "cli", None)
            if not callable(fn):
                continue
            try:
                rc = fn(argv)
            except SystemExit as exc:
                return int(exc.code or 0)
            except Exception:
                traceback.print_exc()
                return 2
            if rc is not None:
                return int(rc)
        return None

    def teardown(self):
        for it in list(self.items):
            try:
                it["plugin"].teardown()
            except Exception:
                traceback.print_exc()
        self.items = []


# ──────────────────────────────────────────────────────────────────────────────
#  GUI
# ──────────────────────────────────────────────────────────────────────────────

def _gui_imports():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Gtk, Gdk, GLib, Gio, Pango, PangoCairo
    return Gtk, Gdk, GLib, Gio, Pango, PangoCairo


Gtk = Gdk = GLib = Gio = Pango = PangoCairo = None
WEIGHTS = {}


def load_gui():
    global Gtk, Gdk, GLib, Gio, Pango, PangoCairo, WEIGHTS
    Gtk, Gdk, GLib, Gio, Pango, PangoCairo = _gui_imports()
    WEIGHTS = {
        400: Pango.Weight.NORMAL,
        500: Pango.Weight.MEDIUM,
        600: Pango.Weight.SEMIBOLD,
        700: Pango.Weight.BOLD,
        800: Pango.Weight.HEAVY,
    }


class Palette:
    bg = (0.043, 0.055, 0.075)
    border = (1, 1, 1, 0.10)
    text = (0.91, 0.94, 0.98)
    dim = (0.58, 0.66, 0.78)
    faint = (0.35, 0.41, 0.50)
    cpu = (0.29, 0.66, 1.00)
    ram = (0.22, 0.78, 0.64)
    warn = (1.00, 0.70, 0.28)
    crit = (1.00, 0.30, 0.41)
    track = (1, 1, 1, 0.10)


class Canvas:
    """Маленький рисовальщик: текст (Pango), полоски, спарклайны. Умеет мерить высоту."""

    def __init__(self, cr, width, scale, fonts, draw=True):
        self.cr = cr
        self.w = width
        self.s = scale
        self.fonts = fonts
        self.draw_enabled = draw
        self.y = 0.0
        self._layouts = {}
        self._measure_surface = None
        self._measure_cr = None
        if not draw:
            import cairo
            self._measure_surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)
            self._measure_cr = cairo.Context(self._measure_surface)

    # -- text -----------------------------------------------------------------
    def px(self, v):
        return v * self.s

    def font(self, size):
        return "%s %d" % (self.fonts["family"], max(6, int(round(size * self.s))))

    def layout(self, text, size=10.5, weight=400, mono=False, px=False):
        key = (text, size, weight, mono, px)
        lay = self._layouts.get(key)
        if lay is not None:
            return lay
        cr = self.cr if self.draw_enabled else self._measure_cr
        lay = PangoCairo.create_layout(cr)
        if px:
            fam = self.fonts["mono"] if (mono and self.fonts.get("mono")) else self.fonts["family"]
            desc = Pango.FontDescription(fam)
            desc.set_absolute_size(max(4.0, size * self.s) * Pango.SCALE)
        else:
            desc = Pango.FontDescription(self.font(size))
            if mono and self.fonts.get("mono"):
                desc.set_family(self.fonts["mono"])
        desc.set_weight(WEIGHTS[int(weight)] if int(weight) in WEIGHTS else Pango.Weight.NORMAL)
        lay.set_font_description(desc)
        lay.set_text(text, -1)
        self._layouts[key] = lay
        return lay

    def text_size(self, text, size, weight, mono=False, px=False):
        lay = self.layout(text, size, weight, mono, px)
        ext = lay.get_pixel_extents().logical_rect
        return ext.width, ext.height

    def text(self, x, y, text, size=10.5, color=None, weight=400, align="left",
             width=None, ellipsize=False, mono=False, px=False):
        lay = self.layout(text, size, weight, mono, px)
        if ellipsize and width:
            lay.set_width(int(width * Pango.SCALE))
            lay.set_ellipsize(Pango.EllipsizeMode.END)
        else:
            lay.set_width(-1)
        tw = lay.get_pixel_extents().logical_rect.width
        if align == "right":
            x = x - tw
        elif align == "center":
            x = x - tw / 2.0
        if self.draw_enabled:
            r, g, b = color[:3]
            a = color[3] if len(color) > 3 else 1.0
            self.cr.set_source_rgba(r, g, b, a)
            self.cr.move_to(x, y)
            PangoCairo.show_layout(self.cr, lay)
        return tw

    # -- shapes ---------------------------------------------------------------
    def _rrect(self, x, y, w, h, r):
        cr = self.cr
        r = min(r, h / 2.0, w / 2.0)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -1.5708, 0)
        cr.arc(x + w - r, y + h - r, r, 0, 1.5708)
        cr.arc(x + r, y + h - r, r, 1.5708, 3.1416)
        cr.arc(x + r, y + r, r, 3.1416, 4.7124)
        cr.close_path()

    def bar(self, x, y, w, h, frac, color, track=True):
        if not self.draw_enabled:
            return
        if track:
            self.cr.set_source_rgba(*Palette.track)
            self._rrect(x, y, w, h, h / 2.0)
            self.cr.fill()
        frac = max(0.0, min(1.0, frac if frac is not None else 0.0))
        if frac <= 0:
            return
        self.cr.set_source_rgba(*color)
        self._rrect(x, y, max(h, w * frac), h, h / 2.0)
        self.cr.fill()

    def spark(self, x, y, w, h, values, color):
        if not self.draw_enabled or not values:
            return
        n = len(values)
        if n < 2:
            return
        self.cr.set_source_rgba(color[0], color[1], color[2], 0.20)
        self.cr.move_to(x, y + h)
        for i, v in enumerate(values):
            px = x + w * i / (n - 1)
            py = y + h - (h * max(0.0, min(100.0, v)) / 100.0)
            self.cr.line_to(px, py)
        self.cr.line_to(x + w, y + h)
        self.cr.close_path()
        self.cr.fill()
        self.cr.set_source_rgba(color[0], color[1], color[2], 0.85)
        self.cr.set_line_width(max(1.0, self.s))
        first = True
        for i, v in enumerate(values):
            px = x + w * i / (n - 1)
            py = y + h - (h * max(0.0, min(100.0, v)) / 100.0)
            if first:
                self.cr.move_to(px, py)
                first = False
            else:
                self.cr.line_to(px, py)
        self.cr.stroke()


def core_color(fr):
    """Загрузка потока -> цвет: синий (простой) -> циан -> янтарь (100%)."""
    fr = max(0.0, min(1.0, fr))
    if fr < 0.5:
        t = fr / 0.5
        return (0.24 + 0.08 * t, 0.46 + 0.40 * t, 0.88 + 0.10 * t)
    t = (fr - 0.5) / 0.5
    return (0.32 + 0.68 * t, 0.86 - 0.14 * t, 0.98 - 0.72 * t)


def logical_core_color():
    """Голубой «светового меча» для логических (SMT) потоков: яркий, небесно-циановый."""
    import colorsys
    return colorsys.hsv_to_rgb(200.0 / 360.0, 0.68, 1.0)   # ~#52C5FF


def thread_square_color(fr, tv, is_logical, lo=20.0, hi=60.0):
    """Цвет квадратика потока: логический всегда голубой, физический — по температуре."""
    if is_logical:
        return logical_core_color()
    return core_temp_color(tv, lo, hi) if tv is not None else core_color(fr)


def core_temp_color(t, lo=20.0, hi=60.0):
    """Температура ядра -> цвет квадратика.

    lo — «синий» (по умолчанию 20 °C), hi — «красный» (60 °C); ниже lo уходит
    в голубой и белый, выше hi — в фиолетовый и розовый. Границы настраиваются.
    """
    import colorsys
    if t is None:
        return Palette.dim
    lo = float(lo)
    hi = float(hi)
    span = max(1.0, hi - lo)
    tail = 0.375 * span                      # 15 °C при 20..60
    if t < lo:
        k = max(0.0, min(1.0, (lo - t) / tail))
        h = (240.0 - 45.0 * k) / 360.0       # 240 синий -> 195 голубой
        s = 1.0 - 0.88 * k
        v = 1.0
    elif t <= hi:
        h = (240.0 - 240.0 * (t - lo) / span) / 360.0  # синий -> циан -> зелёный -> жёлтый -> красный
        s, v = 0.95, 1.0
    elif t <= hi + tail:
        h = (360.0 - 60.0 * (t - hi) / tail) / 360.0    # красный -> малиновый -> фиолетовый
        s = 0.95 - 0.15 * (t - hi) / tail
        v = 1.0
    else:
        h, v = 300.0 / 360.0, 1.0                       # фиолетовый -> розовый
        s = max(0.45, 0.80 - 0.35 * (t - hi - tail) / tail)
    return colorsys.hsv_to_rgb(h % 1.0, s, v)


def temp_color(v, warn=75.0, crit=90.0):
    if v is None:
        return Palette.dim
    if v >= crit:
        return Palette.crit
    if v >= warn:
        return Palette.warn
    return Palette.text


def pictures_dir():
    """Папка изображений пользователя: XDG_PICTURES_DIR из user-dirs.dirs, иначе ~/Pictures."""
    cfg = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config")),
                       "user-dirs.dirs")
    path = None
    try:
        with open(cfg, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("XDG_PICTURES_DIR="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    val = val.replace("${HOME}", HOME).replace("$HOME", HOME)
                    if val.startswith("~"):
                        val = HOME + val[1:]
                    if os.path.isabs(val) and os.path.normpath(val) != os.path.normpath(HOME):
                        path = val
                    break
    except OSError:
        pass
    return path or os.path.join(HOME, "Pictures")


class Hud:
    """Окно HUD. Строит раскладку, рисует, обновляется по таймеру."""

    M = 12          # внешний отступ
    GAP = 8         # отступ между блоками
    ROW = 17        # высота текстовой строки
    BAR = 5         # толщина полоски
    SIZE = 10.0     # базовый кегль
    SIZE_SMALL = 8.6
    CORE_NUM_H = 9.0   # высота полоски с номерами потоков, px при scale=1

    def __init__(self, app, cfg, t, demo=False):
        self.app = app
        self.cfg = cfg
        self.t = t
        self.scale = float(cfg.get("scale", 1.0))
        self.width = int(cfg.get("width", 390) * self.scale)
        self.snapshot = None
        self.cpu_hist = deque(maxlen=180)
        self._drag = None
        self._pressed = False
        self._moved = False          # позиция сохраняется только после реального перетаскивания
        self._layouts_epoch = 0
        self.plugins = PluginHost(cfg, t, demo=demo)
        try:
            self.plugins.load()
        except Exception:
            traceback.print_exc()
        self.demo = demo
        self.always_on_top = bool(cfg.get("always_on_top", True))
        self.tray = None
        self._tray_item = None
        self._tray_menu_obj = None
        self._disk_hit = None
        self._cpu_hits = []
        self._client_hits = []
        self._colors_win = None
        self._mouse = None
        self._core_grids = []

        fonts = {
            "family": "DejaVu Sans",
            "mono": "DejaVu Sans Mono",
        }
        self.fonts = fonts

        self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.win.set_title(APP_NAME)
        self.win.set_decorated(False)
        self.win.set_resizable(False)
        self.win.set_keep_above(self.always_on_top)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        self.win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.win.set_app_paintable(True)
        self.win.stick()
        screen = self.win.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.win.set_visual(visual)
        self.win.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.win.connect("draw", self.on_draw)
        self.win.connect("button-press-event", self.on_button_press)
        self.win.connect("button-release-event", self.on_button_release)
        self.win.connect("motion-notify-event", self.on_motion)
        self.win.connect("leave-notify-event", self.on_leave)
        self.win.connect("key-press-event", self.on_key)
        self.win.connect("delete-event", self.on_delete)

        self.apply_size()
        self.refresh(initial=True)
        # GNOME игнорирует позицию, заданную до map: двигаем после появления окна
        self._placed = False
        self.win.connect("map-event", self._on_map)
        self.timer = GLib.timeout_add(int(cfg.get("interval_ms", 1000)), self.tick)
        self._init_tray()
        if self.tray is None:
            # без трея скрытое окно не вернуть — оставляем его в списке задач
            self.win.set_skip_taskbar_hint(False)

    def _on_map(self, *_a):
        self._sync_tray()
        if not self._placed:
            self._placed = True
            GLib.timeout_add(60, self._place_delayed)
        return False

    def _place_delayed(self):
        self._place()
        return False

    def apply_size(self):
        """Нерастягиваемое окно: размер задаётся через size request."""
        h = self.measure_height()
        if h != getattr(self, "_last_h", None):
            self._last_h = h
            self.win.set_size_request(self.width, h)

    # -- tray / visibility -----------------------------------------------------
    def _icon_dir(self):
        d = os.path.join(os.environ.get("XDG_DATA_HOME",
                         os.path.join(HOME, ".local", "share")),
                         "icons", "hicolor", "scalable", "apps")
        if os.path.exists(os.path.join(d, "nekohud.svg")):
            return d
        return os.path.dirname(os.path.abspath(__file__))

    def _tray_menu(self):
        menu = Gtk.Menu()
        it = Gtk.MenuItem(label=self.t("menu_hide") if self.win.get_visible()
                          else self.t("menu_show"))
        it.connect("activate", lambda *_: self.toggle())
        menu.append(it)
        self._tray_item = it

        ka = Gtk.CheckMenuItem(label=self.t("menu_keep_above"))
        ka.set_active(self.always_on_top)
        ka.connect("toggled", self._on_keep_above_toggled)
        self._tray_ka = ka
        menu.append(ka)

        menu.append(Gtk.SeparatorMenuItem())
        q = Gtk.MenuItem(label=self.t("menu_quit"))
        q.connect("activate", lambda *_: self.quit())
        menu.append(q)
        menu.show_all()
        return menu

    def _init_tray(self):
        if self.demo or not self.cfg.get("tray", True):
            return
        try:
            import gi
            try:
                gi.require_version("AyatanaAppIndicator3", "0.1")
                from gi.repository import AyatanaAppIndicator3 as AppInd
            except Exception:
                gi.require_version("AppIndicator3", "0.1")
                from gi.repository import AppIndicator3 as AppInd
            ind = AppInd.Indicator.new(APP_ID, "nekohud",
                                       AppInd.IndicatorCategory.APPLICATION_STATUS)
            ind.set_icon_theme_path(self._icon_dir())
            ind.set_status(AppInd.IndicatorStatus.ACTIVE)
            ind.set_title(APP_NAME)
            self._tray_menu_obj = self._tray_menu()
            ind.set_menu(self._tray_menu_obj)
            self.tray = ind
            dprint("tray: appindicator")
        except Exception as exc:
            dprint("tray: appindicator недоступен:", exc)
            try:
                icon = os.path.join(self._icon_dir(), "nekohud.svg")
                st = (Gtk.StatusIcon.new_from_file(icon) if os.path.exists(icon)
                      else Gtk.StatusIcon.new_from_icon_name("applications-system"))
                st.set_tooltip_text(APP_NAME)
                st.connect("activate", lambda *_: self.toggle())
                st.connect("popup-menu", self._tray_popup)
                st.set_visible(True)
                self.tray = st
                self._tray_menu_obj = self._tray_menu()
                dprint("tray: Gtk.StatusIcon")
            except Exception:
                traceback.print_exc()
                self.tray = None

    def _tray_popup(self, icon, button, when):
        menu = self._tray_menu_obj
        if menu is not None:
            try:
                menu.popup_at_pointer(None)
            except Exception:
                menu.popup(None, None, None, None, button, when)

    def _on_keep_above_toggled(self, w):
        if getattr(self, "_ka_sync", False):
            return
        self.set_keep_above(w.get_active())

    def _sync_tray(self):
        it = self._tray_item
        if it is not None:
            try:
                it.set_label(self.t("menu_hide") if self.win.get_visible()
                             else self.t("menu_show"))
            except Exception:
                pass

    def _hide_to_tray(self):
        self.win.hide()
        self._sync_tray()

    def _show_window(self):
        self.win.show_all()
        self.win.present()
        self._sync_tray()

    def set_keep_above(self, on):
        self.always_on_top = bool(on)
        self.cfg["always_on_top"] = self.always_on_top
        self.win.set_keep_above(self.always_on_top)
        ka = getattr(self, "_tray_ka", None)
        if ka is not None and ka.get_active() != self.always_on_top:
            self._ka_sync = True
            try:
                ka.set_active(self.always_on_top)
            finally:
                self._ka_sync = False
        save_config(self.cfg)

    def set_disks_expanded(self, on):
        self.cfg["disks_expanded"] = bool(on)
        save_config(self.cfg)
        self.apply_size()
        self.win.queue_draw()

    def set_cpu_expanded(self, pkg_id, on):
        d = dict(self.cfg.get("cpu_expanded") or {})
        d[str(pkg_id)] = bool(on)
        self.cfg["cpu_expanded"] = d
        save_config(self.cfg)
        self.apply_size()
        self.win.queue_draw()

    def set_gpu_clients_expanded(self, key, on):
        d = dict(self.cfg.get("gpu_clients_expanded") or {})
        d[str(key)] = bool(on)
        self.cfg["gpu_clients_expanded"] = d
        save_config(self.cfg)
        self.apply_size()
        self.win.queue_draw()

    def set_core_numbers(self, mode):
        if mode not in ("off", "hover", "always"):
            return
        self.cfg["core_numbers"] = mode
        save_config(self.cfg)
        self.apply_size()
        self.win.queue_draw()

    def open_cpu_colors(self):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        if self._colors_win is not None:
            self._colors_win.present()
            return
        win = Gtk.Window(title=self.t("menu_cpu_colors"))
        win.set_default_size(320, 170)
        win.set_keep_above(True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)
        win.add(box)
        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        box.pack_start(grid, False, False, 0)

        lo = Gtk.SpinButton.new_with_range(0, 80, 1)
        lo.set_value(float(self.cfg.get("cpu_temp_min", 20)))
        hi = Gtk.SpinButton.new_with_range(30, 110, 1)
        hi.set_value(float(self.cfg.get("cpu_temp_max", 60)))
        l1 = Gtk.Label(label=self.t("cpu_tmin"))
        l1.set_xalign(0.0)
        l2 = Gtk.Label(label=self.t("cpu_tmax"))
        l2.set_xalign(0.0)
        grid.attach(l1, 0, 0, 1, 1)
        grid.attach(lo, 1, 0, 1, 1)
        grid.attach(l2, 0, 1, 1, 1)
        grid.attach(hi, 1, 1, 1, 1)

        status = Gtk.Label()
        status.set_xalign(0.0)
        status.set_line_wrap(True)
        box.pack_start(status, False, False, 0)
        btns = Gtk.Box(spacing=8)
        applyb = Gtk.Button(label=self.t("apply"))
        cancel = Gtk.Button(label=self.t("cancel"))
        btns.pack_end(applyb, False, False, 0)
        btns.pack_end(cancel, False, False, 0)
        box.pack_start(btns, False, False, 0)

        def do_apply(*_a):
            a = int(round(lo.get_value()))
            b = int(round(hi.get_value()))
            if b <= a + 1:
                status.set_text(self.t("bad_temp_range"))
                return
            self.cfg["cpu_temp_min"] = a
            self.cfg["cpu_temp_max"] = b
            save_config(self.cfg)
            self.win.queue_draw()
            win.destroy()

        applyb.connect("clicked", do_apply)
        cancel.connect("clicked", lambda *_: win.destroy())
        win.connect("destroy", lambda *_: setattr(self, "_colors_win", None))
        self._colors_win = win
        win.show_all()

    # -- placement ------------------------------------------------------------
    def _place(self):
        pos = self.cfg.get("position")
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            x, y = int(pos[0]), int(pos[1])
        else:
            disp = Gdk.Display.get_default()
            mon = disp.get_primary_monitor() if hasattr(disp, "get_primary_monitor") else None
            if mon is None and disp.get_n_monitors() > 0:
                mon = disp.get_monitor(0)
            wa = mon.get_workarea() if mon else None
            x = (wa.x + wa.width - self.width - 24) if wa else 40
            y = (wa.y + 24) if wa else 40
        disp = Gdk.Display.get_default()
        mon = disp.get_monitor_at_point(x, y) if disp and disp.get_n_monitors() > 0 else None
        if mon is not None:
            wa = mon.get_workarea()
            x = max(wa.x, min(x, wa.x + wa.width - self.width))
            y = max(wa.y, min(y, wa.y + wa.height - 40))
        self.win.move(x, y)

    # -- data -----------------------------------------------------------------
    def refresh(self, initial=False):
        mods = self.cfg.get("modules", {})
        try:
            snap = Snapshot(with_clients=bool(mods.get("clients", True)))
        except Exception:
            traceback.print_exc()
            return
        self.snapshot = snap
        self.cpu_hist.append(snap.cpu["total"])
        self.plugins.tick(snap)
        self._layouts_epoch += 1
        if self._layouts_epoch > 4:
            self._layouts_epoch = 0
        self.apply_size()
        self.win.queue_draw()

    def tick(self):
        _t0 = time.perf_counter()
        self.refresh()
        dprint("tick %.1f ms" % ((time.perf_counter() - _t0) * 1000))
        return True

    # -- menu -----------------------------------------------------------------
    def build_menu(self):
        m = Gtk.Menu()
        visible = self.win.get_visible()

        def item(label, cb):
            it = Gtk.MenuItem(label=label)
            it.connect("activate", lambda *_: cb())
            m.append(it)
            return it

        item(self.t("menu_refresh"), lambda: self.refresh())
        item(self.t("menu_hide") if visible else self.t("menu_show"), self.toggle)
        m.append(Gtk.SeparatorMenuItem())
        ka = Gtk.CheckMenuItem(label=self.t("menu_keep_above"))
        ka.set_active(self.always_on_top)
        ka.connect("toggled", lambda w: self.set_keep_above(w.get_active()))
        m.append(ka)
        item(self.t("menu_disks_hide") if self.cfg.get("disks_expanded")
             else self.t("menu_disks_show"),
             lambda: self.set_disks_expanded(not self.cfg.get("disks_expanded")))
        item(self.t("menu_cpu_colors"), self.open_cpu_colors)
        cn = Gtk.MenuItem(label=self.t("menu_core_numbers"))
        sub = Gtk.Menu()
        cur = self.cfg.get("core_numbers", "hover")
        if cur not in ("off", "hover", "always"):
            cur = "hover"
        first = None
        for val, key in (("off", "core_num_off"), ("hover", "core_num_hover"),
                         ("always", "core_num_always")):
            if first is None:
                it = Gtk.RadioMenuItem(label=self.t(key))
                first = it
            else:
                it = Gtk.RadioMenuItem.new_with_label_from_widget(first, self.t(key))
            it.set_active(cur == val)
            it.connect("toggled",
                       lambda w, v=val: self.set_core_numbers(v) if w.get_active() else None)
            sub.append(it)
        cn.set_submenu(sub)
        m.append(cn)
        m.append(Gtk.SeparatorMenuItem())
        if self.cfg.get("compact"):
            item(self.t("menu_full"), lambda: self.set_compact(False))
        else:
            item(self.t("menu_compact"), lambda: self.set_compact(True))

        op = Gtk.MenuItem(label=self.t("menu_opacity"))
        sub = Gtk.Menu()
        for val in (0.55, 0.70, 0.86, 1.0):
            it = Gtk.MenuItem(label="%d%%" % int(val * 100))
            it.connect("activate", lambda _w, v=val: self.set_opacity(v))
            sub.append(it)
        op.set_submenu(sub)
        m.append(op)

        iv = Gtk.MenuItem(label=self.t("menu_interval"))
        sub = Gtk.Menu()
        for ms in (250, 500, 1000, 2000, 5000):
            it = Gtk.MenuItem(label="%d ms" % ms)
            it.connect("activate", lambda _w, v=ms: self.set_interval(v))
            sub.append(it)
        iv.set_submenu(sub)
        m.append(iv)

        lg = Gtk.MenuItem(label=self.t("menu_lang"))
        sub = Gtk.Menu()
        for code, label in (("ru", "Русский"), ("en", "English")):
            it = Gtk.MenuItem(label=label)
            it.connect("activate", lambda _w, c=code: self.set_lang(c))
            sub.append(it)
        lg.set_submenu(sub)
        m.append(lg)

        m.append(Gtk.SeparatorMenuItem())
        pmenu = self.plugins.menu()
        if pmenu:
            for label, cb in pmenu:
                item(label, cb)
            m.append(Gtk.SeparatorMenuItem())
        item(self.t("menu_info"), self.refresh_render_info)
        item(self.t("menu_snapshot"), self.save_snapshot)
        item(self.t("menu_config"), self.open_config_dir)
        m.append(Gtk.SeparatorMenuItem())
        item(self.t("menu_quit"), self.quit)
        m.show_all()
        return m

    def on_button_press(self, _w, ev):
        if ev.button == 3:
            menu = self.build_menu()
            menu.popup_at_pointer(ev)
            return True
        if ev.button == 1:
            for pkg_id, rect in self._cpu_hits:
                x0, y0, w0, h0 = rect
                if x0 <= ev.x <= x0 + w0 and y0 <= ev.y <= y0 + h0:
                    cur = bool((self.cfg.get("cpu_expanded") or {}).get(str(pkg_id)))
                    self.set_cpu_expanded(pkg_id, not cur)
                    return True
            for key, rect in self._client_hits:
                x0, y0, w0, h0 = rect
                if x0 <= ev.x <= x0 + w0 and y0 <= ev.y <= y0 + h0:
                    cur = bool((self.cfg.get("gpu_clients_expanded") or {}).get(key))
                    self.set_gpu_clients_expanded(key, not cur)
                    return True
            hit = self._disk_hit
            if hit:
                x0, y0, w0, h0 = hit
                if x0 <= ev.x <= x0 + w0 and y0 <= ev.y <= y0 + h0:
                    self.set_disks_expanded(not self.cfg.get("disks_expanded"))
                    return True
            if ev.type == Gdk.EventType._2BUTTON_PRESS:
                self.set_compact(not self.cfg.get("compact"))
                return True
            self._pressed = True
            root = self.win.get_window().get_root_coords(ev.x, ev.y) if self.win.get_window() else (ev.x_root, ev.y_root)
            self._drag = (root[0], root[1],
                          self.win.get_position()[0], self.win.get_position()[1])
        return True

    def on_motion(self, _w, ev):
        if self._drag and self._pressed:
            rx, ry, wx, wy = self._drag
            nx = int(wx + (ev.x_root - rx))
            ny = int(wy + (ev.y_root - ry))
            self.win.move(nx, ny)
            return True
        pos = (int(ev.x), int(ev.y))
        if pos != self._mouse:
            mode = self.cfg.get("core_numbers", "hover")
            old = self._grid_hit(self._mouse, self._core_grids)
            self._mouse = pos
            if mode == "hover" and self._grid_hit(pos, self._core_grids) != old:
                self.win.queue_draw()
        return False

    def on_leave(self, *_a):
        if self._mouse is not None:
            self._mouse = None
            if self.cfg.get("core_numbers", "hover") == "hover":
                self.win.queue_draw()
        return False

    @staticmethod
    def _grid_hit(mouse, grids):
        if not mouse:
            return -1
        x, y = mouse
        for k, g in enumerate(grids or []):
            gx, gy, gw, gh = g[0], g[1], g[2], g[3]
            if gx <= x <= gx + gw and gy <= y <= gy + gh:
                return k
        return -1

    def on_button_release(self, _w, ev):
        if ev.button == 1 and self._pressed:
            self._pressed = False
            if self._drag is not None:
                self._moved = True
            self._drag = None
            if self._moved:
                self.cfg["position"] = list(self.win.get_position())
                save_config(self.cfg)
        return True

    def on_key(self, _w, ev):
        if ev.keyval == Gdk.KEY_Escape:
            self._hide_to_tray()
            return True
        if ev.keyval in (Gdk.KEY_q, Gdk.KEY_Q) and (ev.state & Gdk.ModifierType.CONTROL_MASK):
            self.quit()
            return True
        return False

    def on_delete(self, *_a):
        self._hide_to_tray()
        return True

    def toggle(self):
        if self.win.get_visible():
            self._hide_to_tray()
        else:
            self._show_window()
        return True

    def set_compact(self, on):
        self.cfg["compact"] = bool(on)
        save_config(self.cfg)
        self.apply_size()
        self.win.queue_draw()

    def set_opacity(self, val):
        self.cfg["opacity"] = float(val)
        save_config(self.cfg)
        self.win.queue_draw()

    def set_interval(self, ms):
        self.cfg["interval_ms"] = int(ms)
        save_config(self.cfg)
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(int(ms), self.tick)

    def set_lang(self, code):
        self.cfg["lang"] = code
        save_config(self.cfg)
        self.t = T(code)

    def snapshot_path(self):
        pics = pictures_dir()
        try:
            os.makedirs(pics, exist_ok=True)
        except OSError:
            pics = os.environ.get("XDG_CACHE_HOME", os.path.join(HOME, ".cache"))
            try:
                os.makedirs(pics, exist_ok=True)
            except OSError:
                pass
        return os.path.join(pics, "nekohud-%s.png" % time.strftime("%Y%m%d-%H%M%S"))

    def _notify(self, body, title=None):
        try:
            if shutil.which("notify-send"):
                subprocess.Popen(
                    ["notify-send", "-a", APP_NAME, "-i", "nekohud",
                     title or APP_NAME, body],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    def save_snapshot(self):
        try:
            gw = self.win.get_window()
            pb = None
            if gw is not None:
                pb = Gdk.pixbuf_get_from_window(gw, 0, 0, self.win.get_allocated_width(),
                                                self.win.get_allocated_height())
            if pb is None:
                dprint("snapshot failed: no pixbuf")
                self._notify(self.t("snapshot_failed"))
                return
            path = self.snapshot_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            pb.savev(path, "png", [], [])
            dprint("snapshot saved:", path)
            self._notify(self.t("snapshot_saved") % path)
        except Exception:
            traceback.print_exc()
            self._notify(self.t("snapshot_failed"))

    def open_config_dir(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            subprocess.Popen(["xdg-open", CONFIG_DIR])
        except OSError:
            pass

    def refresh_render_info(self):
        if self.snapshot:
            self.snapshot.render.refresh(force=True)
            self.win.queue_draw()

    def quit(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        try:
            if self._moved and self.win.get_visible():
                self.cfg["position"] = list(self.win.get_position())
        except Exception:
            pass
        self.plugins.teardown()
        save_config(self.cfg)
        if getattr(self, "tray", None) is not None:
            try:
                if hasattr(self.tray, "set_status"):
                    import gi
                    gi.require_version("AyatanaAppIndicator3", "0.1")
                    from gi.repository import AyatanaAppIndicator3 as AppInd
                    self.tray.set_status(AppInd.IndicatorStatus.PASSIVE)
            except Exception:
                pass
            self.tray = None
        self.app.quit()

    # -- layout/draw ----------------------------------------------------------
    def on_draw(self, _w, cr):
        _t0 = time.perf_counter()
        width = self.win.get_allocated_width()
        if width <= 1:
            width = self.width
        height = self.win.get_allocated_height()

        # фон
        r, g, b = Palette.bg
        a = float(self.cfg.get("opacity", 0.86))
        bg = Canvas(cr, width, self.scale, self.fonts, draw=True)
        cr.set_source_rgba(r, g, b, a)
        bg._rrect(0.5, 0.5, width - 1, height - 1, 10 * self.scale)
        cr.fill_preserve()
        cr.set_line_width(1.0)
        cr.set_source_rgba(*Palette.border)
        cr.stroke()

        canvas = Canvas(cr, width, self.scale, self.fonts, draw=True)
        canvas.y = self.M * self.scale
        self.build_blocks(canvas)
        dprint("draw %.1f ms (w=%d h=%d)" % ((time.perf_counter() - _t0) * 1000, width, height))
        return False

    def build_blocks(self, c):
        """Расчёт высоты + отрисовка одними и теми же функциями."""
        snap = self.snapshot
        if snap is None:
            return
        S = self.scale
        m = self.M * S
        inner_w = c.w - 2 * m
        compact = bool(self.cfg.get("compact"))
        mods = self.cfg.get("modules", {})

        # ── header ───────────────────────────────────────────────────────────
        y0 = c.y
        c.text(m, y0, APP_NAME, size=self.SIZE + 1.4, color=Palette.text, weight=700)
        gl_txt = "%s: %s" % (self.t("gl"), snap.render.gl)
        gcol = Palette.warn if snap.render.gl_soft else Palette.ram
        c.text(c.w - m, y0, gl_txt, size=self.SIZE_SMALL, color=gcol, align="right", mono=True,
               width=inner_w * 0.6, ellipsize=True)
        c.y = y0 + (self.ROW + 3) * S

        # ── кто выводит изображение ─────────────────────────────────────────
        pres = snap.presenting_gpus()
        if pres:
            names = ", ".join("%s (%s)" % (g.name.split("[")[0].strip(), "+".join(g.outputs)) for g in pres)
        else:
            names = "—"
        c.text(m, c.y, "%s: %s" % (self.t("screen"), names), size=self.SIZE_SMALL,
               color=Palette.dim, width=inner_w, ellipsize=True)
        c.y += (self.ROW - 2) * S
        if snap.render.vk and not compact:
            vk = ", ".join(v.split(" (")[0] for v in snap.render.vk)
            c.text(m, c.y, "%s: %s" % (self.t("vk"), vk), size=self.SIZE_SMALL - 0.8,
                   color=Palette.faint, width=inner_w, ellipsize=True)
            c.y += (self.ROW - 4) * S
        if compact:
            cpu = snap.cpu
            parts = ["%.0f%%" % cpu["total"]]
            pkgs = cpu.get("packages") or []
            if len(pkgs) > 1:
                parts += ["CPU%d %.0f%%" % (pk["id"], pk["load"]) for pk in pkgs]
            c.text(m, c.y, "%s  %s" % (self.t("cpu"), " · ".join(parts)),
                   size=self.SIZE_SMALL + 0.6, color=Palette.text, mono=False)
            c.y += (self.ROW - 2) * S
            for g in snap.gpus:
                self.draw_gpu_compact(c, g, m, inner_w)
            return

        # ── CPU ──────────────────────────────────────────────────────────────
        if mods.get("cpu", True):
            self.draw_cpu(c, m, inner_w, mods)

        # ── RAM ──────────────────────────────────────────────────────────────
        if mods.get("ram", True):
            self.draw_ram(c, m, inner_w)

        # ── разделитель ──────────────────────────────────────────────────────
        c.y += self.GAP * 0.5 * S
        if c.draw_enabled:
            c.cr.set_source_rgba(1, 1, 1, 0.07)
            c.cr.set_line_width(1)
            c.cr.move_to(m, c.y + 0.5)
            c.cr.line_to(c.w - m, c.y + 0.5)
            c.cr.stroke()
        c.y += self.GAP * 0.5 * S

        # ── GPU ──────────────────────────────────────────────────────────────
        if mods.get("gpus", True):
            self._client_hits = []
            for g in snap.gpus:
                self.draw_gpu(c, g, m, inner_w, mods)
        else:
            c.y += self.GAP * S

        # ── диски (раскрываемый блок) ────────────────────────────────────────
        if mods.get("disks", True):
            self.draw_disks(c, m, inner_w)

        # ── блоки плагинов ───────────────────────────────────────────────────
        if self.plugins.items:
            self.plugins.draw(c, snap)

        # ── footer ───────────────────────────────────────────────────────────
        if mods.get("footer", True):
            c.text(m, c.y, self.t("footer"), size=self.SIZE_SMALL - 1.2, color=Palette.faint,
                   width=inner_w, ellipsize=True)
            c.y += (self.ROW - 5) * S

        c.y += m - 4 * S

    # -- blocks ---------------------------------------------------------------
    def _draw_core_grid(self, c, m, gy, inner_w, values, labels, ct, logical,
                        c_lo, c_hi, h, numbers_active):
        """Квадратики потоков: высота = загрузка, цвет = температура/голубой SMT.

        Внизу под каждым квадратиком при numbers_active рисуется номер потока.
        """
        S = self.scale
        n = len(values)
        if not n or not c.draw_enabled:
            return
        gap = 1.5 * S
        bw = max(1.0, (inner_w - gap * (n - 1)) / n)
        for j, v in enumerate(values):
            idx = labels[j] if j < len(labels) else j
            x = m + j * (bw + gap)
            fr = max(0.0, min(1.0, v / 100.0))
            c.cr.set_source_rgba(1, 1, 1, 0.09)
            c._rrect(x, gy, bw, h, min(2 * S, bw / 2))
            c.cr.fill()
            fh = max(1.6 * S, h * fr)      # даже у спящего потока виден цветной «пятак»
            tv = ct[idx] if idx < len(ct) else None
            col = thread_square_color(fr, tv, idx < len(logical) and logical[idx], c_lo, c_hi)
            c.cr.set_source_rgba(col[0], col[1], col[2], 0.45 + 0.55 * fr)
            c._rrect(x, gy + h - fh, bw, fh, min(2 * S, bw / 2))
            c.cr.fill()
            if numbers_active:
                c.text(x + bw / 2.0, gy + h + 0.5 * S, str(idx), size=5.8,
                       color=Palette.dim, align="center", mono=True, px=True)

    def draw_cpu(self, c, m, inner_w, mods):
        S = self.scale
        snap = self.snapshot
        cpu = snap.cpu
        try:
            c_lo = float(self.cfg.get("cpu_temp_min", 20))
            c_hi = float(self.cfg.get("cpu_temp_max", 60))
        except (TypeError, ValueError):
            c_lo, c_hi = 20.0, 60.0
        if c_hi <= c_lo + 1:
            c_hi = c_lo + 1
        num_mode = self.cfg.get("core_numbers", "hover")
        if num_mode not in ("off", "hover", "always"):
            num_mode = "hover"
        prev_grids = self._core_grids
        hovered = self._grid_hit(self._mouse, prev_grids) if num_mode == "hover" else -1
        self._core_grids = []
        num_extra = (self.CORE_NUM_H * S) if num_mode != "off" else 0.0
        logical = cpu.get("logical") or []
        pct = cpu["total"]
        temps = [v for v in cpu["temps"].values() if v]
        tmax = max(temps) if temps else None
        fhz = cpu["freq"]

        y = c.y
        spark_w = inner_w * 0.28 if mods.get("sparkline", True) else 0
        cpu_lbl_w = c.text(m, y, self.t("cpu"), size=self.SIZE, color=Palette.cpu, weight=700)
        models = cpu.get("models") or {}
        uniq = sorted(set(models.values()))
        model = cpu.get("model") or ""
        if uniq:
            model = uniq[0] if len(uniq) == 1 else " · ".join(uniq)
            if len(uniq) == 1 and len(models) > 1:
                model = "%s ×%d" % (model, len(models))
            c.text(m + cpu_lbl_w + 8 * S, y + 1.0 * S, model, size=self.SIZE_SMALL - 0.6,
                   color=Palette.faint, width=inner_w * 0.46, ellipsize=True)
        right = c.w - m
        bits = []
        plist = sorted(temps)
        if plist:
            tstr = "/".join("%.0f" % v for v in plist[:2]) + "°C"
            bits.append((tstr, temp_color(max(plist), 70, 90)))
        if fhz:
            bits.append(("%.2f GHz" % (fhz / 1000.0), Palette.dim))
        bits.append(("%.0f%%" % pct, Palette.text))
        x = right
        for text, col in reversed(bits):
            tw = c.text(x, y, text, size=self.SIZE, color=col, align="right", mono=True)
            x -= tw + 10 * S
        c.y = y + self.ROW * S

        # полоска + спарклайн
        bar_w = inner_w - spark_w - (8 * S if spark_w else 0)
        c.bar(m, c.y, bar_w, self.BAR * S, pct / 100.0, Palette.cpu)
        if spark_w:
            c.spark(c.w - m - spark_w, c.y - 4 * S, spark_w, (self.BAR + 8) * S,
                    list(self.cpu_hist), Palette.cpu)
        c.y += (self.BAR + 8) * S

        # полоски по каждому потоку: высота = загрузка, цвет = температура ядра
        cores = cpu["cpus"]
        if mods.get("cores", True) and cores:
            n = len(cores)
            h = 12 * S
            gy = c.y
            labels = list(range(n))
            k = len(self._core_grids)
            self._core_grids.append((m, gy, inner_w, h + num_extra, labels))
            active = num_mode == "always" or (num_mode == "hover" and k == hovered)
            self._draw_core_grid(c, m, gy, inner_w, cores, labels,
                                 cpu.get("cpu_temps") or [], logical, c_lo, c_hi, h, active)
            c.y = gy + h + 6 * S + num_extra

        # раздельная загрузка физических CPU (сокетов) + общее среднее выше
        self._cpu_hits = []
        pkgs = cpu.get("packages") or []
        if mods.get("sockets", True) and len(pkgs) > 1:
            for pk in pkgs:
                y = c.y
                expanded = bool((self.cfg.get("cpu_expanded") or {}).get(str(pk["id"])))
                arrow = "▾" if expanded else "▸"
                c.text(m, y, arrow, size=self.SIZE_SMALL, color=Palette.cpu, weight=700)
                c.text(m + 10 * S, y, "CPU%d" % pk["id"], size=self.SIZE_SMALL,
                       color=Palette.cpu, weight=600)
                bx = m + 46 * S
                barw = 70 * S
                c.bar(bx, y + 3.5 * S, barw, 4 * S, pk["load"] / 100.0, Palette.cpu)
                tw = c.text(bx + barw + 8 * S, y, "%.0f%%" % pk["load"], size=self.SIZE_SMALL,
                            color=Palette.text, mono=True)
                if pk.get("freq"):
                    c.text(bx + barw + 8 * S + tw + 10 * S, y, fmt_mhz(pk["freq"]),
                           size=self.SIZE_SMALL, color=Palette.dim, mono=True)
                if pk.get("temp") is not None:
                    c.text(c.w - m, y, "%.0f°C" % pk["temp"], size=self.SIZE_SMALL,
                           color=temp_color(pk["temp"], 70, 90), align="right", mono=True)
                self._cpu_hits.append((pk["id"], (m, y - 1 * S, inner_w, (self.ROW - 5) * S)))
                c.y = y + (self.ROW - 5) * S

                if expanded:
                    model = pk.get("model") or cpu.get("model") or ""
                    if model:
                        c.text(m + 10 * S, c.y, model, size=self.SIZE_SMALL - 0.9,
                               color=Palette.dim, width=inner_w - 10 * S, ellipsize=True)
                        c.y += (self.ROW - 6) * S
                    if pk.get("phys_cores"):
                        info = "%d %s / %d %s" % (pk["phys_cores"], self.t("cores"),
                                                  pk["cores"], self.t("threads"))
                        c.text(m + 10 * S, c.y, info, size=self.SIZE_SMALL - 1.2,
                               color=Palette.faint, width=inner_w - 10 * S, ellipsize=True)
                        c.y += (self.ROW - 7) * S
                    idxs = pk.get("threads") or []
                    if idxs:
                        h = 10 * S
                        gy = c.y
                        ct = cpu.get("cpu_temps") or []
                        allc = cpu["cpus"]
                        vals = [allc[i] if i < len(allc) else 0.0 for i in idxs]
                        k = len(self._core_grids)
                        self._core_grids.append((m, gy, inner_w, h + num_extra, list(idxs)))
                        active = num_mode == "always" or (num_mode == "hover" and k == hovered)
                        self._draw_core_grid(c, m, gy, inner_w, vals, idxs, ct, logical,
                                             c_lo, c_hi, h, active)
                        c.y = gy + h + 6 * S + num_extra

    def draw_ram(self, c, m, inner_w):
        S = self.scale
        cpu = self.snapshot.cpu
        y = c.y
        c.text(m, y, self.t("ram"), size=self.SIZE, color=Palette.ram, weight=700)
        right = c.w - m
        txt = "%s / %s" % (human_bytes(cpu["ram_used"]), human_bytes(cpu["ram_total"]))
        tw = c.text(right, y, txt, size=self.SIZE, color=Palette.dim, align="right", mono=True)
        c.text(right - tw - 10 * S, y, "%.0f%%" % cpu["ram_pct"], size=self.SIZE,
               color=Palette.text, align="right", mono=True)
        c.y = y + self.ROW * S
        c.bar(m, c.y, inner_w, self.BAR * S, cpu["ram_pct"] / 100.0, Palette.ram)
        c.y += (self.BAR + 7) * S

    def draw_gpu_compact(self, c, g, m, inner_w):
        S = self.scale
        s = g.last_sample
        y = c.y
        label = g.name.split("[")[0].strip()
        c.text(m, y, "●", size=self.SIZE, color=g.accent)
        c.text(m + 13 * S, y, label, size=self.SIZE_SMALL + 0.6, color=Palette.text,
               width=inner_w * 0.55, ellipsize=True)
        pieces = []
        pieces.append("—" if s.get("busy") is None else "%d%%" % s["busy"])
        if s.get("temp") is not None:
            pieces.append("%.0f°C" % s["temp"])
        if s.get("fan_rpm"):
            pieces.append("%d%s" % (s["fan_rpm"], self.t("rpm")))
        elif s.get("fan_pwm") is not None:
            pieces.append("%.0f%%" % s["fan_pwm"])
        c.text(c.w - m, y, "  ".join(pieces), size=self.SIZE_SMALL + 0.6, color=Palette.dim,
               align="right", mono=True)
        c.y = y + (self.ROW - 1) * S

    def draw_gpu(self, c, g, m, inner_w, mods):
        S = self.scale
        s = g.last_sample
        is_present = bool(g.outputs)
        accent = GPU_ROLE_COLORS["present"] if is_present else g.accent
        y = c.y

        # заголовок: драйвер + имя + теги
        c.text(m, y, "●", size=self.SIZE + 1, color=accent)
        x = m + 15 * S
        c.text(x, y, g.driver.upper(), size=self.SIZE_SMALL, color=accent, weight=700, mono=True)
        x += c.text_size(g.driver.upper(), self.SIZE_SMALL, 700, True)[0] + 7 * S
        name = g.name
        avail = c.w - m - x
        c.text(x, y, name, size=self.SIZE, color=Palette.text, weight=600, width=avail - 52 * S,
               ellipsize=True)
        if is_present:
            tag = self.t("present")
            tw = c.text_size(tag, self.SIZE_SMALL - 0.8, 700)[0]
            tx = c.w - m - tw - 8 * S
            if c.draw_enabled:
                c.cr.set_source_rgba(accent[0], accent[1], accent[2], 0.18)
                c._rrect(tx - 4 * S, y - 1 * S, tw + 8 * S, (self.SIZE_SMALL + 4) * S, 3 * S)
                c.cr.fill()
            c.text(tx, y, tag, size=self.SIZE_SMALL - 0.8, color=accent, weight=700)
        c.y = y + (self.ROW + 2) * S

        # загрузка + температура + кулер + питание
        y = c.y
        busy = s.get("busy")
        spark_w = inner_w * 0.22 if mods.get("sparkline", True) and busy is not None else 0
        bar_w = inner_w - spark_w - (8 * S if spark_w else 0)
        right = c.w - m
        bits = []
        if s.get("temp") is not None:
            bits.append(("%.0f°C" % s["temp"], temp_color(s["temp"], 80, 95)))
        if s.get("fan_rpm"):
            bits.append(("%d %s" % (s["fan_rpm"], self.t("rpm")), Palette.dim))
        elif s.get("fan_pwm") is not None:
            bits.append(("%.0f%% %s" % (s["fan_pwm"], self.t("fan_pwm")), Palette.dim))
        if s.get("power"):
            pw = "%.0f W" % s["power"]
            if s.get("power_cap"):
                pw += "/%.0f" % s["power_cap"]
            bits.append((pw, Palette.dim))
        x = right
        for text, col in reversed(bits):
            tw = c.text(x, y, text, size=self.SIZE_SMALL + 0.6, color=col, align="right", mono=True)
            x -= tw + 8 * S
        if busy is not None:
            c.text(x, y, "%d%%" % busy, size=self.SIZE, color=Palette.text, align="right", mono=True)
        else:
            c.text(x, y, "—", size=self.SIZE, color=Palette.faint, align="right")
        c.y = y + (self.ROW - 1) * S

        c.bar(m, c.y, bar_w, self.BAR * S, (busy or 0) / 100.0, accent)
        if spark_w:
            c.spark(c.w - m - spark_w, c.y - 3 * S, spark_w, (self.BAR + 8) * S,
                    list(g.history), accent)
        c.y += (self.BAR + 6) * S

        if not g.caps.get("busy"):
            c.text(m, c.y, self.t("nouveau_note") if g.driver == "nouveau" else self.t("no_load"),
                   size=self.SIZE_SMALL - 1.2, color=Palette.faint, width=inner_w)
            c.y += (self.ROW - 5) * S

        # VRAM + частоты
        y = c.y
        if s.get("vram_total"):
            used = s.get("vram_used") or 0
            txt = "%s %s/%s" % (self.t("vram"), human_bytes(used), human_bytes(s["vram_total"]))
            c.text(m, y, txt, size=self.SIZE_SMALL, color=Palette.dim, mono=True)
            if s["vram_total"]:
                frac = used / float(s["vram_total"])
                col = Palette.warn if frac > 0.9 else Palette.ram
                bx = m + c.text_size(txt, self.SIZE_SMALL, 400, True)[0] + 8 * S
                c.bar(bx, y + 1.5 * S, 46 * S, 3.5 * S, frac, col)
        clk = []
        if s.get("sclk"):
            clk.append("sclk %s" % human_hz(s["sclk"]))
        if s.get("mclk"):
            clk.append("mclk %s" % human_hz(s["mclk"]))
        if clk:
            c.text(c.w - m, y, " · ".join(clk), size=self.SIZE_SMALL, color=Palette.dim,
                   align="right", mono=True, width=inner_w * 0.5, ellipsize=True)
        c.y = y + (self.ROW - 3) * S

        # выходы
        y = c.y
        if g.outputs:
            outs = "%s: %s" % (self.t("outputs"), " + ".join(g.outputs))
            c.text(m, y, outs, size=self.SIZE_SMALL - 0.6, color=Palette.dim)
        else:
            c.text(m, y, self.t("no_outputs"), size=self.SIZE_SMALL - 0.6, color=Palette.faint)
        c.y = y + (self.ROW - 4) * S

        # клиенты: раскрываемый список с VRAM и загрузкой движка
        if mods.get("clients", True) and g.clients:
            key = g.pci_addr
            expanded = bool((self.cfg.get("gpu_clients_expanded") or {}).get(key))
            y = c.y
            arrow = "▾" if expanded else "▸"
            c.text(m, y, arrow, size=self.SIZE_SMALL - 0.8, color=accent, weight=700)
            all_clients = (list(g.clients or []) + list(getattr(g, "card_clients", []) or []))
            n_clients = len({(pid, comm) for pid, comm, _n in all_clients})
            label = "%s (%d)" % (self.t("clients"), n_clients)
            lw = c.text(m + 10 * S, y, label, size=self.SIZE_SMALL - 0.6, color=Palette.dim)
            self._client_hits.append((key, (m - 2 * S, y - 1 * S, lw + 12 * S,
                                            (self.ROW - 4) * S)))
            c.y = y + (self.ROW - 5) * S
            if expanded:
                for row in gpu_client_details(g):
                    yy = c.y
                    c.text(m + 10 * S, yy, "%s  %d" % (row["comm"], row["pid"]),
                           size=self.SIZE_SMALL - 1.0, color=Palette.text,
                           width=inner_w * 0.5, ellipsize=True)
                    bits = []
                    if row.get("vram_pct") is not None:
                        bits.append("VRAM %.0f%%" % row["vram_pct"])
                    elif row.get("vram_kib"):
                        bits.append("VRAM %s" % human_bytes(row["vram_kib"] * 1024))
                    if row.get("engine_pct") is not None:
                        bits.append("GPU %.0f%%" % row["engine_pct"])
                    c.text(c.w - m, yy, " · ".join(bits) if bits else "—",
                           size=self.SIZE_SMALL - 1.0, color=Palette.faint,
                           align="right", mono=True, width=inner_w * 0.45, ellipsize=True)
                    c.y = yy + (self.ROW - 6) * S
        c.y += self.GAP * 0.6 * S

    def draw_disks(self, c, m, inner_w):
        """Раскрываемый блок дисков: заголовок всегда, список — по клику."""
        S = self.scale
        disks = getattr(self.snapshot, "disks", None) or []
        if not disks:
            self._disk_hit = None
            return
        expanded = bool(self.cfg.get("disks_expanded"))
        y = c.y
        arrow = "▾" if expanded else "▸"
        title = "%s (%d) %s" % (self.t("disks"), len(disks), arrow)
        tsize = self.SIZE_SMALL - 1.0
        tw, th = c.text_size(title, tsize, 700)
        c.text(m, y, title, size=tsize, color=(0.72, 0.62, 0.95), weight=700)
        # кликабельно именно по надписи и стрелке (а не «над текстом»)
        self._disk_hit = (m - 4 * S, y - 2 * S, tw + 10 * S, max(th + 6 * S, 14 * S))
        c.y = y + (self.ROW - 6) * S
        if not expanded:
            return

        for d in disks:
            y = c.y
            bits = []
            if d.get("temp") is not None:
                bits.append(("%.0f°C" % d["temp"], temp_color(d["temp"], 55, 70)))
            if d.get("busy") is not None:
                bits.append(("%.0f%%" % d["busy"], Palette.dim))
            if d.get("read_mbs") is not None:
                bits.append(("R %s" % human_rate(d["read_mbs"]), Palette.faint))
            if d.get("write_mbs") is not None:
                bits.append(("W %s" % human_rate(d["write_mbs"]), Palette.faint))
            x = c.w - m
            for text, col in reversed(bits):
                tw = c.text(x, y, text, size=self.SIZE_SMALL - 0.8, color=col,
                            align="right", mono=True)
                x -= tw + 6 * S

            c.text(m, y, "●", size=self.SIZE - 1.0, color=(0.72, 0.62, 0.95))
            name = d["name"]
            c.text(m + 11 * S, y, name, size=self.SIZE_SMALL - 0.8, color=Palette.text,
                   weight=600, mono=True)
            nw = c.text_size(name, self.SIZE_SMALL - 0.8, 600, True)[0]
            model_x = m + 11 * S + nw + 6 * S
            avail = max(18 * S, x - model_x - 2 * S)
            model = d.get("model") or ""
            if d.get("rm") or d.get("tran") == "usb":
                vendor = (d.get("vendor") or "").strip()
                if vendor and vendor.lower() not in model.lower() and vendor.upper() not in ("ATA", "USB"):
                    model = ("%s %s" % (vendor, model)).strip()
                model = ("%s · USB %s" % (model, human_size_short(d.get("size")))).strip()
            c.text(model_x, y, model, size=self.SIZE_SMALL - 0.9,
                   color=Palette.dim, width=avail, ellipsize=True)
            c.y = y + (self.ROW - 6) * S
        c.y += 2 * S

    # -- geometry -------------------------------------------------------------
    def measure_height(self):
        c = Canvas(None, self.width, self.scale, self.fonts, draw=False)
        c.y = self.M * self.scale
        self.build_blocks(c)
        return int(round(c.y + 2))

    def on_size_request(self, *_a):
        return self.width, self.measure_height()


def dprint(*a):
    if os.environ.get("NEKOHUD_DEBUG"):
        print(*a, file=sys.stderr, flush=True)


def ipc_path():
    base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    return os.path.join(base, "nekohud-%d.sock" % os.getuid())


class Ipc:
    """Один экземпляр: повторный запуск посылает 'toggle' уже работающему."""

    def __init__(self, path):
        self.path = path
        self.sock = None
        self.handler = None

    def ping(self):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(0.8)
                s.connect(self.path)
                s.sendall(b"toggle\n")
            return True
        except OSError:
            return False

    def listen(self, handler):
        self.handler = handler
        try:
            if os.path.exists(self.path):
                os.unlink(self.path)
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.bind(self.path)
            os.chmod(self.path, 0o600)
            s.listen(4)
            s.setblocking(False)
        except OSError as exc:
            dprint("ipc listen failed:", exc)
            return False
        self.sock = s
        GLib.io_add_watch(s.fileno(), GLib.IOCondition.IN, self._on_io)
        return True

    def _on_io(self, _fd, _cond):
        try:
            conn, _addr = self.sock.accept()
            with conn:
                data = conn.recv(64)
            if data.strip() == b"toggle" and self.handler:
                self.handler()
        except OSError:
            pass
        return True

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        try:
            os.unlink(self.path)
        except OSError:
            pass


class InstanceLock:
    """Один экземпляр HUD: flock рядом с сокетом (сам сокет может пропасть)."""

    def __init__(self, sock_path):
        self.path = sock_path + ".lock"
        self.fd = None

    def acquire(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        try:
            os.ftruncate(fd, 0)
            os.write(fd, str(os.getpid()).encode())
        except OSError:
            pass
        self.fd = fd
        return True

    def read_pid(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                return int(fh.read().strip() or 0) or None
        except (OSError, ValueError):
            return None

    def release(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


class App:
    def __init__(self, cfg, t, screenshot=None, demo=False):
        self.cfg = cfg
        self.t = t
        self.screenshot = screenshot
        self.hud = Hud(self, cfg, t, demo=demo)
        if demo:
            if self.hud.timer:
                GLib.source_remove(self.hud.timer)
                self.hud.timer = None
            snap = DemoSnapshot()
            self.hud.snapshot = snap
            self.hud.cpu_hist = deque(snap.cpu["cpus"][:10], maxlen=180)
            self.hud.apply_size()
        self.hud.win.resize(self.hud.width, self.hud.measure_height())
        self.hud.win.show_all()
        self.hud._sync_tray()
        GLib.timeout_add(250, self._fix_height)
        if screenshot:
            GLib.timeout_add(900, self._capture)

    def _fix_height(self):
        self.hud.win.resize(self.hud.width, self.hud.measure_height())
        return False

    def _capture(self):
        try:
            win = self.hud.win
            gw = win.get_window()
            if gw is None:
                print("capture failed: no X window", file=sys.stderr)
            else:
                pb = Gdk.pixbuf_get_from_window(
                    gw, 0, 0, win.get_allocated_width(), win.get_allocated_height())
                if pb:
                    pb.savev(self.screenshot, "png", [], [])
                    print("saved %s (%dx%d)" % (self.screenshot, pb.get_width(), pb.get_height()))
                else:
                    print("capture failed: empty pixbuf", file=sys.stderr)
        except Exception:
            traceback.print_exc()
        self.quit()
        return False

    def quit(self):
        save_config(self.cfg)
        Gtk.main_quit()


# ──────────────────────────────────────────────────────────────────────────────
#  CLI
# ──────────────────────────────────────────────────────────────────────────────

USAGE = """%(name)s %(ver)s — компактный HUD для CPU и нескольких GPU

Использование:
  %(prog)s                   запустить (повторный запуск — показать/скрыть)
  %(prog)s --once            напечатать снимок и выйти
  %(prog)s --json            снимок в JSON
  %(prog)s --fans            каналы кулеров (плагин fan_control)
  %(prog)s --fans --json     то же в JSON
  %(prog)s --fan ID 45       ручной режим, процент (0..100)
  %(prog)s --fan ID auto     вернуть автоматику
  %(prog)s --fan ID curve    применить кривую из fans.json
  %(prog)s --screenshot F    сохранить окно в PNG (для проверки раскладки)
  %(prog)s --demo [F]        то же, но на синтетических данных
  %(prog)s --version
"""


def main(argv):
    args = argv[1:]
    prog = os.path.basename(argv[0])

    if "--help" in args or "-h" in args:
        print(USAGE % {"name": APP_NAME, "ver": VERSION, "prog": prog})
        return 0
    if "--version" in args:
        print("%s %s" % (APP_NAME, VERSION))
        return 0

    # CLI плагинов работает без GUI (нужен только конфиг)
    if any(a in args for a in ("--fans", "--fan", "--fan-auto", "--fan-curve", "--fan-hold")):
        cfg = load_config()
        t = T(detect_lang(cfg.get("lang", "auto")))
        host = PluginHost(cfg, t)
        host.load()
        rc = host.cli(args)
        return rc if rc is not None else 1

    if "--once" in args or "--json" in args:
        snap = Snapshot(cpu_delay=0.25, blocking_render=True)
        lang = detect_lang(load_config().get("lang", "auto"))
        if "--json" in args:
            print(json.dumps(snap.as_dict(), ensure_ascii=False, indent=2))
        else:
            print(snap.as_text(T(lang)))
        return 0

    screenshot = None
    demo = False
    if "--demo" in args:
        i = args.index("--demo")
        screenshot = args[i + 1] if len(args) > i + 1 and not args[i + 1].startswith("-") else "nekohud.png"
        demo = True
    if "--screenshot" in args:
        i = args.index("--screenshot")
        screenshot = args[i + 1] if len(args) > i + 1 else "nekohud.png"

    try:
        load_gui()
    except Exception as exc:
        print("%s: нужен python3-gi (GTK3): %s" % (APP_NAME, exc), file=sys.stderr)
        return 2

    cfg = load_config()
    t = T(detect_lang(cfg.get("lang", "auto")))
    ipc = Ipc(ipc_path())

    lock = None
    ui = {"app": None}
    if screenshot is None and not demo:
        lock = InstanceLock(ipc_path())
        if not lock.acquire():
            if ipc.ping():
                return 0                  # окно переключено через сокет
            pid = lock.read_pid()
            if pid:
                try:
                    os.kill(pid, signal.SIGUSR1)   # сокет пропал — будим старый экземпляр
                except OSError:
                    pass
            return 0
        try:
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGUSR1,
                                 lambda *_: (ui["app"].hud.toggle() if ui["app"] else None) or True)
        except (AttributeError, ValueError):
            pass

    app = App(cfg, t, screenshot, demo=demo)
    ui["app"] = app

    if screenshot is None:
        ipc.listen(lambda: app.hud.toggle())
        try:
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, lambda *_: (app.hud.quit(), False)[1])
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, lambda *_: (app.hud.quit(), False)[1])
        except (AttributeError, ValueError):
            pass

    try:
        Gtk.main()
    finally:
        ipc.close()
        if lock is not None:
            lock.release()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
