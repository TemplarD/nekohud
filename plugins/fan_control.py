"""Плагин NEKOHUD: универсальное управление кулерами через hwmon.

Не знает про конкретную видеокарту: находит любой канал, у которого есть
pwmN, и работает по возможностям этого канала:

* диапазон ШИМ берётся из pwmN_max (у nouveau 100, у amdgpu 255);
* тахометр (fanN_input) опционален — без него показываем прочерк;
* источник температуры — любой tempN с label (edge, junction, Composite…);
* режимы: авто (pwmN_enable=2), кривая, ручной процент.

Безопасность: пол процента, гистерезис, ограничение частоты записей,
аварийные 100 % при подходе к crit, возврат в авто при выходе/сбое датчика.
"""

import glob
import json
import os
import signal
import socket
import subprocess
import sys
import time
import traceback

PLUGIN = {
    "id": "fan_control",
    "name": "Кулеры",
    "api": 1,
    "version": "0.1.0",
    "description": "Кривые и ручная скорость для любого hwmon-канала с pwmN",
}

STRINGS = {
    "ru": {
        "menu": "Кулеры…",
        "menu_restore": "Все кулеры — в авто",
        "block": "КУЛЕРЫ",
        "mode_auto": "Авто",
        "mode_curve": "Кривая",
        "mode_manual": "Вручную",
        "apply": "Применить",
        "auto": "Авто",
        "apply_curve": "Применить кривую",
        "win_title": "Кулеры — NEKOHUD",
        "curve_hint": "кривая: temp:процент через запятую",
        "ro": "только чтение (нет прав на pwm)",
        "no_channels": "каналы с pwmN не найдены",
        "restored": "все кулеры возвращены в авто",
        "bad_curve": "кривая должна быть вида 20:30, 50:45, 65:60",
        "temp_unknown": "температура недоступна",
        "no_perm": "нет прав на запись pwm — установи udev-правило (install.sh --fan-udev)",
        "unknown_channel": "канал не найден: %s",
        "set_ok": "%s → %s",
        "saved": "сохранено в fans.json",
        "on_exit": "При выходе:",
        "exit_hold": "контроль в фоне",
        "exit_keep": "оставить скорость",
        "exit_auto": "вернуть авто",
        "hold_started": "фоновый контроль запущен",
        "hold_failed": "фон не запустился — вернул авто",
        "hold_on": "фон",
        "hint": "Управление кулерами доступно только при наличии прав на pwmN.",
        "footer": "Ползунок задаёт процент, «Применить» пишет в железо",
    },
    "en": {
        "menu": "Fans…",
        "menu_restore": "All fans to auto",
        "block": "FANS",
        "mode_auto": "Auto",
        "mode_curve": "Curve",
        "mode_manual": "Manual",
        "apply": "Apply",
        "auto": "Auto",
        "apply_curve": "Apply curve",
        "win_title": "Fans — NEKOHUD",
        "curve_hint": "curve: temp:percent, comma separated",
        "ro": "read-only (no permission on pwm)",
        "no_channels": "no channels with pwmN",
        "restored": "all fans restored to auto",
        "bad_curve": "curve must look like 20:30, 50:45, 65:60",
        "temp_unknown": "temperature unavailable",
        "no_perm": "no permission to write pwm — install the udev rule (install.sh --fan-udev)",
        "unknown_channel": "channel not found: %s",
        "set_ok": "%s → %s",
        "saved": "saved to fans.json",
        "on_exit": "On exit:",
        "exit_hold": "keep controlling in background",
        "exit_keep": "keep speed",
        "exit_auto": "restore auto",
        "hold_started": "background control started",
        "hold_failed": "background control failed — restored auto",
        "hold_on": "bg",
        "hint": "Fan control requires write access to pwmN.",
        "footer": "The slider sets percent, Apply writes to hardware",
    },
}

CH_DEFAULTS = {
    "mode": "auto",              # auto | curve | manual
    "manual_pct": 50,
    "curve": [[20, 30], [50, 40], [65, 55], [75, 75], [85, 100]],
    "floor_pct": 20,
    "max_pct": 100,
    "hysteresis_c": 4.0,
    "spinup_ms": 1500,
    "temp_label": "",            # пусто = авто-выбор (edge/junction/…)
}

GLOBAL_DEFAULTS = {"poll_ms": 1000}
DEFAULT_ON_EXIT = "hold"        # hold | keep | auto

TEMP_PREFERENCE = ("edge", "junction", "hotspot", "composite", "gpu", "temp1")


# ──────────────────────────────────────────────────────────────────────────────
#  sysfs helpers
# ──────────────────────────────────────────────────────────────────────────────

def _rd(path, default=None):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return default


def _rd_int(path, default=None):
    v = _rd(path)
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _wr(path, value):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(str(value))


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _pci_name(addr):
    try:
        out = subprocess.run(["lspci", "-s", addr, "-mm"], capture_output=True,
                             text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    parts = out.split('"')
    if len(parts) > 5 and parts[5].strip():
        return parts[5].strip()
    return None


class Channel:
    """Один канал pwmN: файлы, диапазоны, чтение и запись."""

    def __init__(self, hwmon, index, driver, dev_key, dev_label, root):
        self.hwmon = hwmon
        self.index = index
        self.driver = driver
        self.dev_key = dev_key
        self.dev_label = dev_label
        self.root = root
        self.id = "%s/pwm%d" % (dev_key, index)
        self.pwm_path = os.path.join(hwmon, "pwm%d" % index)
        self.enable_path = os.path.join(hwmon, "pwm%d_enable" % index)
        self.pwm_max = _rd_int(os.path.join(hwmon, "pwm%d_max" % index)) or 255
        self.rpm_path = os.path.join(hwmon, "fan%d_input" % index)
        self.rpm_max = _rd_int(os.path.join(hwmon, "fan%d_max" % index))
        self.temps = {}
        for p in sorted(glob.glob(os.path.join(hwmon, "temp*_input"))):
            label = _rd(p[:-6] + "_label") or os.path.basename(p)[:-6]
            crit = _rd_int(p[:-6] + "_crit")
            self.temps[label] = {"path": p, "crit": (crit / 1000.0) if crit else None}
        self.writable = os.access(self.pwm_path, os.W_OK) and (
            not os.path.exists(self.enable_path) or os.access(self.enable_path, os.W_OK))

    # -- info ----------------------------------------------------------------
    @property
    def title(self):
        name = self.dev_label or self.driver
        return "%s · %s" % (name, self.dev_key.split(":", 1)[-1])

    def pick_temp(self, wanted=""):
        """Выбор источника температуры: явный label, иначе по приоритету."""
        if wanted and wanted in self.temps:
            return wanted
        for pref in TEMP_PREFERENCE:
            for label in self.temps:
                if label.lower() == pref or label.lower().startswith(pref):
                    return label
        return next(iter(self.temps), "")

    # -- io ------------------------------------------------------------------
    def read(self, temp_label=""):
        label = self.pick_temp(temp_label)
        t = self.temps.get(label)
        temp = None
        crit = None
        if t:
            raw = _rd_int(t["path"])
            if raw is not None:
                temp = raw / 1000.0
            crit = t["crit"]
        pwm = _rd_int(self.pwm_path)
        pwm_pct = (100.0 * pwm / self.pwm_max) if pwm is not None and self.pwm_max else None
        rpm = _rd_int(self.rpm_path)
        return {
            "id": self.id,
            "driver": self.driver,
            "dev": self.dev_key,
            "name": self.dev_label or self.driver,
            "temp_c": temp,
            "temp_label": label or None,
            "crit_c": crit,
            "pwm_pct": pwm_pct,
            "rpm": rpm,
            "rpm_max": self.rpm_max,
            "writable": self.writable,
            "mode_raw": _rd_int(self.enable_path),
            "hwmon": os.path.basename(self.hwmon),
        }

    def apply(self, pct):
        pct = _clamp(pct, 0.0, 100.0)
        if self.enable_path and _rd_int(self.enable_path) != 1:
            _wr(self.enable_path, 1)
        val = int(round(pct / 100.0 * self.pwm_max))
        _wr(self.pwm_path, val)
        return val

    def restore(self):
        if self.enable_path:
            _wr(self.enable_path, 2)
            return True
        return False


# ──────────────────────────────────────────────────────────────────────────────
#  discovery
# ──────────────────────────────────────────────────────────────────────────────

def _device_key(hwmon, root):
    """Устойчивый ключ устройства: PCI-адрес, platform-путь или имя hwmon."""
    dev = os.path.realpath(os.path.join(hwmon, "device"))
    if os.path.exists(os.path.join(dev, "vendor")):
        addr = os.path.basename(dev)
        return "pci:%s" % addr, addr, _pci_name(addr)
    real = os.path.realpath(hwmon)
    marker = "/devices/"
    if marker in real:
        tail = real.split(marker, 1)[1]
        parts = [p for p in tail.split("/") if p and not p.startswith("hwmon")]
        if parts:
            short = parts[-1]
            return "platform:%s" % short, short, None
    return "hwmon:%s" % os.path.basename(hwmon), os.path.basename(hwmon), None


def discover(root="/sys"):
    """Все каналы pwmN в системе. Не пишет, только читает."""
    root = root.rstrip("/") or "/"
    out = []
    for hw in sorted(glob.glob(os.path.join(root, "class/hwmon/hwmon*"))):
        driver = _rd(os.path.join(hw, "name")) or "?"
        key, _short, label = _device_key(hw, root)
        for pf in sorted(glob.glob(os.path.join(hw, "pwm[0-9]*"))):
            base = os.path.basename(pf)
            if base.startswith("pwm") and base[3:].isdigit():
                out.append(Channel(hw, int(base[3:]), driver, key, label, root))
    return out


# ──────────────────────────────────────────────────────────────────────────────
#  curve engine
# ──────────────────────────────────────────────────────────────────────────────

def parse_curve(text):
    """'20:30, 50:45' -> [[20.0, 30.0], [50.0, 45.0]] (проверяет порядок и границы)."""
    pts = []
    for chunk in str(text).replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" not in chunk and "=" not in chunk:
            raise ValueError("нет разделителя")
        sep = ":" if ":" in chunk else "="
        a, b = chunk.split(sep, 1)
        temp, pct = float(a), float(b)
        if not (0.0 <= pct <= 100.0):
            raise ValueError("процент вне 0..100")
        pts.append([temp, pct])
    if not pts:
        raise ValueError("пустая кривая")
    pts.sort()
    return pts


def curve_pct(points, temp, floor=0.0, ceil=100.0):
    """Линейная интерполяция кривой с ограничением пол/потолок."""
    pts = sorted((float(t), float(p)) for t, p in points)
    if not pts:
        return _clamp(floor, 0.0, 100.0)
    if temp is None:
        return _clamp(pts[0][1], floor, ceil)
    if temp <= pts[0][0]:
        p = pts[0][1]
    elif temp >= pts[-1][0]:
        p = pts[-1][1]
    else:
        p = pts[-1][1]
        for (t0, p0), (t1, p1) in zip(pts, pts[1:]):
            if t0 <= temp <= t1:
                k = 0.0 if t1 == t0 else (temp - t0) / (t1 - t0)
                p = p0 + (p1 - p0) * k
                break
    return _clamp(p, floor, ceil)


class Engine:
    """Универсальный движок: обнаружить каналы, применить режим, вернуть авто."""

    def __init__(self, config_dir, demo=False, root=None):
        self.root = root or os.environ.get("NEKOHUD_SYSFS") or "/sys"
        self.config_path = os.path.join(config_dir, "fans.json")
        self.demo = demo
        self.channels = []
        self.cfg = {"channels": {}}
        self.last = {}
        self.controlled = set()
        self.state = {}
        self.errors = []
        # жёсткий потолок для отладки/тестов: не поднимать выше N %
        try:
            self.hard_max_pct = float(os.environ.get("NEKOHUD_FAN_MAX_PCT", "100"))
        except ValueError:
            self.hard_max_pct = 100.0

    # -- discovery/config -----------------------------------------------------
    def discover(self):
        self.channels = discover(self.root)
        return self.channels

    def load(self):
        if not self.channels:
            self.discover()
        try:
            with open(self.config_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                self.cfg.update(data)
        except (OSError, ValueError):
            pass
        self.cfg.setdefault("channels", {})
        return self

    def save(self):
        os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
        tmp = self.config_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.cfg, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.config_path)

    def channel(self, cid):
        for ch in self.channels:
            if ch.id == cid:
                return ch
        return None

    def ch_cfg(self, ch):
        cur = self.cfg["channels"].get(ch.id)
        if not isinstance(cur, dict):
            cur = {}
            self.cfg["channels"][ch.id] = cur
        for k, v in CH_DEFAULTS.items():
            cur.setdefault(k, v)
        return cur

    # -- read ----------------------------------------------------------------
    def read_all(self):
        out = []
        for ch in self.channels:
            c = self.ch_cfg(ch)
            r = ch.read(c.get("temp_label", ""))
            r["mode"] = c.get("mode", "auto")
            r["target_pct"] = c.get("manual_pct", 50) if r["mode"] == "manual" else curve_pct(
                c.get("curve", CH_DEFAULTS["curve"]), r["temp_c"],
                c.get("floor_pct", 20), c.get("max_pct", 100))
            r["controlled"] = ch.id in self.controlled
            self.last[ch.id] = r
            out.append(r)
        return out

    # -- mode ----------------------------------------------------------------
    def set_mode(self, cid, mode, pct=None):
        ch = self.channel(cid)
        if ch is None:
            raise KeyError(cid)
        c = self.ch_cfg(ch)
        if mode not in ("auto", "curve", "manual"):
            raise ValueError("mode")
        c["mode"] = mode
        if pct is not None:
            c["manual_pct"] = _clamp(float(pct), 0.0, 100.0)
        self.save()
        if mode == "auto":
            self.restore(cid)
        else:
            self._apply_now(ch, c)
        return c

    def restore(self, cid):
        ch = self.channel(cid)
        if ch is None:
            return False
        try:
            ch.restore()
            self.controlled.discard(cid)
            self.state.pop(cid, None)
            return True
        except OSError as exc:
            self.errors.append((cid, str(exc)))
            return False

    def restore_all(self):
        for ch in self.channels:
            if ch.id in self.controlled:
                self.restore(ch.id)

    # -- exit policy ---------------------------------------------------------
    def on_exit_policy(self):
        pol = self.cfg.get("on_exit", DEFAULT_ON_EXIT)
        return pol if pol in ("hold", "keep", "auto") else DEFAULT_ON_EXIT

    def set_on_exit(self, policy):
        if policy not in ("hold", "keep", "auto"):
            raise ValueError(policy)
        self.cfg["on_exit"] = policy
        self.save()

    def active_channels(self):
        return [ch for ch in self.channels if self.ch_cfg(ch).get("mode", "auto") != "auto"]

    # -- write ---------------------------------------------------------------
    def _cap(self, ch, pct, c):
        pct = _clamp(pct, float(c.get("floor_pct", 0) or 0), float(c.get("max_pct", 100)))
        return _clamp(pct, 0.0, self.hard_max_pct)

    def _apply_now(self, ch, c):
        if self.demo or not ch.writable:
            return None
        r = ch.read(c.get("temp_label", ""))
        self.last[ch.id] = r
        if c.get("mode") == "manual":
            target = float(c.get("manual_pct", 50))
        else:
            target = curve_pct(c.get("curve", CH_DEFAULTS["curve"]), r["temp_c"],
                               c.get("floor_pct", 20), c.get("max_pct", 100))
        crit = r.get("crit_c")
        if crit is not None and r["temp_c"] is not None and r["temp_c"] >= crit - 5.0:
            target = 100.0
        target = self._cap(ch, target, c)
        try:
            ch.apply(target)
            self.controlled.add(ch.id)
            self.state[ch.id] = {"written": target, "at": time.time()}
            return target
        except OSError as exc:
            ch.writable = False
            self.errors.append((ch.id, str(exc)))
            return None

    def tick(self):
        """Один шаг управления: прочитать датчики, при необходимости записать ШИМ."""
        now = time.time()
        for ch in self.channels:
            c = self.ch_cfg(ch)
            mode = c.get("mode", "auto")
            if mode == "auto":
                if ch.id in self.controlled:
                    self.restore(ch.id)
                continue
            if self.demo or not ch.writable:
                continue
            r = ch.read(c.get("temp_label", ""))
            self.last[ch.id] = r
            st = self.state.setdefault(ch.id, {})
            for k, v in (("written", None), ("at", 0.0), ("last_temp", None),
                         ("last_pct", None), ("spin_until", 0.0), ("temp_ok", now)):
                st.setdefault(k, v)
            if r["temp_c"] is not None:
                st["temp_ok"] = now
            elif now - st["temp_ok"] > 30 and ch.id in self.controlled:
                self.restore(ch.id)
                continue

            if mode == "manual":
                target = float(c.get("manual_pct", 50))
            else:
                temp = r["temp_c"]
                if temp is None:
                    continue
                hyst = float(c.get("hysteresis_c", 4.0))
                if st["last_temp"] is not None and abs(temp - st["last_temp"]) < hyst:
                    target = st["last_pct"] if st["last_pct"] is not None else curve_pct(
                        c["curve"], temp, c["floor_pct"], c["max_pct"])
                else:
                    target = curve_pct(c["curve"], temp, c["floor_pct"], c["max_pct"])
                    st["last_temp"] = temp
            crit = r.get("crit_c")
            emergency = crit is not None and r["temp_c"] is not None and r["temp_c"] >= crit - 5.0
            if emergency:
                target = 100.0
            target = self._cap(ch, target, c)

            # раскрутка, если вентилятор стоял
            if target > 0 and (r["rpm"] == 0 or r["pwm_pct"] == 0) and now >= st["spin_until"]:
                st["spin_until"] = now + float(c.get("spinup_ms", 1500)) / 1000.0

            if now < st["spin_until"]:
                target = self._cap(ch, 100.0, c)

            need = (st["written"] is None or abs(target - st["written"]) >= 2.0 or emergency)
            if need and (now - st["at"] >= 1.0 or emergency):
                try:
                    ch.apply(target)
                    st["written"] = target
                    st["at"] = now
                    st["last_pct"] = target
                    self.controlled.add(ch.id)
                except OSError as exc:
                    ch.writable = False
                    self.errors.append((ch.id, str(exc)))


# ──────────────────────────────────────────────────────────────────────────────
#  Plugin
# ──────────────────────────────────────────────────────────────────────────────

class Plugin:
    def setup(self, ctx):
        self.ctx = ctx
        self.t = ctx.t
        self.lang = ctx.lang if ctx.lang in STRINGS else "en"
        self.s = STRINGS[self.lang]
        self.engine = Engine(ctx.config_dir, demo=ctx.demo).load()
        self._win = None
        self._timer = None
        self._hold_active = False
        self._hold_pidfile = os.path.join(ctx.config_dir, "fan-hold.pid")

    # -- HUD ----------------------------------------------------------------
    def _label(self, r):
        mode = r.get("mode", "auto")
        m = {"auto": self.s["mode_auto"], "curve": self.s["mode_curve"],
             "manual": self.s["mode_manual"]}.get(mode, mode)
        bits = []
        if r.get("temp_c") is not None:
            bits.append("%.0f°C" % r["temp_c"])
        if r.get("pwm_pct") is not None:
            bits.append("%.0f%%" % r["pwm_pct"])
        if r.get("rpm"):
            bits.append("%d rpm" % r["rpm"])
        bits.append(m)
        return bits

    def block(self, c, snap):
        chans = [r for r in (self.engine.last or {}).values()]
        if not chans:
            chans = self.engine.read_all()
        if not chans:
            return
        S = c.s
        m = 12 * S
        y = c.y
        title = self.s["block"]
        if self._hold_active:
            title += " · %s" % self.s["hold_on"]
        c.text(m, y, title, size=8.6, color=(0.42, 0.52, 0.66), weight=700)
        c.y = y + (17 - 3) * S
        for r in chans:
            y = c.y
            name = "%s %s" % (r.get("driver", "?"), r.get("dev", "").split(":", 1)[-1])
            bw = c.text(m, y, "●", size=10, color=(0.45, 0.72, 0.90))
            c.text(m + bw + 4 * S, y, name, size=8.6, color=(0.72, 0.78, 0.88),
                   width=c.w * 0.45, ellipsize=True)
            bits = self._label(r)
            c.text(c.w - m, y, " · ".join(bits), size=8.6,
                   color=(0.58, 0.66, 0.78), align="right", mono=True,
                   width=c.w * 0.5, ellipsize=True)
            c.y = y + (17 - 4) * S
        c.y += 4 * S

    def menu(self):
        return [(self.s["menu"], self.open_window),
                (self.s["menu_restore"], self.restore_all)]

    def tick(self, snap):
        if not self.engine.channels:
            self.engine.discover()
            self.engine.load()
        self.engine.tick()
        self._hold_active = self._hold_alive()

    def teardown(self, emergency=False):
        """Выход: политика on_exit — hold (фон), keep (оставить), auto (вернуть авто)."""
        try:
            active = self.engine.active_channels() if self.engine.channels else []
            if emergency or self.ctx.demo or not active:
                self.engine.restore_all()
            elif self.engine.on_exit_policy() == "auto":
                self.engine.restore_all()
            elif self.engine.on_exit_policy() == "keep":
                pass                                   # оставляем как есть
            elif not self._spawn_hold():
                self.engine.restore_all()              # фон не поднялся — безопасный откат
        except Exception:
            traceback.print_exc()
            try:
                self.engine.restore_all()
            except Exception:
                pass
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
            self._win = None

    # -- background hold -----------------------------------------------------
    def _hold_pid(self):
        try:
            return int(_rd(self._hold_pidfile) or 0) or None
        except ValueError:
            return None

    def _hold_alive(self):
        pid = self._hold_pid()
        if not pid:
            return False
        try:
            with open("/proc/%d/cmdline" % pid, "rb") as fh:
                return b"--fan-hold" in fh.read()
        except OSError:
            return False

    @staticmethod
    def _hud_socket():
        base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
        return os.path.join(base, "nekohud-%d.sock" % os.getuid())

    def _hud_alive(self):
        path = self._hud_socket()
        if not os.path.exists(path):
            return False
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(0.4)
                s.connect(path)
            return True
        except OSError:
            return False

    def _hold_log(self, msg):
        path = os.path.join(self.ctx.config_dir, "fan-hold.log")
        try:
            if os.path.exists(path) and os.path.getsize(path) > 64 * 1024:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        except OSError:
            pass

    def _spawn_hold(self):
        """Отцепить фоновый цикл, который продолжит кривую после выхода HUD."""
        if self._hold_alive():
            return True
        script = os.path.abspath(sys.argv[0]) if getattr(sys, "argv", None) else ""
        if not script or not os.path.exists(script):
            return False
        log_path = os.path.join(self.ctx.config_dir, "fan-hold.log")
        try:
            with open(log_path, "ab") as log:
                subprocess.Popen([sys.executable, script, "--fan-hold"],
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=True, close_fds=True)
        except OSError:
            return False
        for _ in range(15):
            if self._hold_alive():
                return True
            time.sleep(0.1)
        return self._hold_alive()

    def _stop_hold(self):
        pid = self._hold_pid()
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            for _ in range(20):
                if not self._hold_alive():
                    break
                time.sleep(0.05)
        try:
            os.unlink(self._hold_pidfile)
        except OSError:
            pass

    # -- actions -------------------------------------------------------------
    def restore_all(self):
        self.engine.restore_all()
        for cid in list(self.engine.cfg["channels"]):
            self.engine.cfg["channels"][cid]["mode"] = "auto"
        self.engine.save()

    def open_window(self):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk, GLib

        if self._win is not None:
            self._win.present()
            return

        t = self.s
        win = Gtk.Window(title=t["win_title"])
        win.set_default_size(520, 460)
        win.set_keep_above(True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(10)
        win.add(box)

        head = Gtk.Label()
        head.set_xalign(0.0)
        head.set_markup("<b>%s</b>\n<small>%s</small>" % (t["menu"], t["hint"]))
        box.pack_start(head, False, False, 0)

        polrow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pol_lbl = Gtk.Label(label=t["on_exit"])
        pol_lbl.set_xalign(0.0)
        polrow.pack_start(pol_lbl, False, False, 0)
        pol = Gtk.ComboBoxText()
        for pid_, label in (("hold", t["exit_hold"]), ("keep", t["exit_keep"]),
                            ("auto", t["exit_auto"])):
            pol.append(pid_, label)
        pol.set_active_id(self.engine.on_exit_policy())
        polrow.pack_start(pol, False, False, 0)
        box.pack_start(polrow, False, False, 0)

        def do_policy(w):
            try:
                self.engine.set_on_exit(w.get_active_id() or "hold")
            except Exception:
                traceback.print_exc()

        pol.connect("changed", do_policy)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box.pack_start(scroll, True, True, 0)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        scroll.add(inner)

        self._rows = {}
        for ch in self.engine.channels:
            c = self.engine.ch_cfg(ch)
            frame = Gtk.Frame(label=ch.title)
            grid = Gtk.Grid(column_spacing=8, row_spacing=4)
            grid.set_border_width(6)
            frame.add(grid)
            inner.pack_start(frame, False, False, 0)

            info = Gtk.Label()
            info.set_xalign(0.0)
            info.set_text("…")
            grid.attach(info, 0, 0, 6, 1)

            mode = Gtk.ComboBoxText()
            for mid, label in (("auto", t["mode_auto"]), ("curve", t["mode_curve"]),
                               ("manual", t["mode_manual"])):
                mode.append(mid, label)
            mode.set_active_id(c.get("mode", "auto"))
            grid.attach(mode, 0, 1, 2, 1)

            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
            scale.set_hexpand(True)
            scale.set_value(float(c.get("manual_pct", 50)))
            grid.attach(scale, 2, 1, 3, 1)

            applyb = Gtk.Button(label=t["apply"])
            grid.attach(applyb, 5, 1, 1, 1)

            entry = Gtk.Entry()
            entry.set_text(", ".join("%g:%g" % (p[0], p[1]) for p in c.get("curve", [])))
            entry.set_tooltip_text(t["curve_hint"])
            grid.attach(entry, 0, 2, 4, 1)

            curveb = Gtk.Button(label=t["apply_curve"])
            grid.attach(curveb, 4, 2, 1, 1)

            autob = Gtk.Button(label=t["auto"])
            grid.attach(autob, 5, 2, 1, 1)

            status = Gtk.Label()
            status.set_xalign(0.0)
            status.set_line_wrap(True)
            grid.attach(status, 0, 3, 6, 1)

            def do_mode(_w, cid=ch.id, m=mode):
                mid = m.get_active_id() or "auto"
                pct = self._rows[cid]["scale"].get_value()
                try:
                    self.engine.set_mode(cid, mid, pct)
                    self._rows[cid]["status"].set_text(self._status_text(cid))
                except Exception as exc:
                    self._rows[cid]["status"].set_text(str(exc))

            def do_apply(_w, cid=ch.id):
                try:
                    pct = self._rows[cid]["scale"].get_value()
                    self.engine.set_mode(cid, "manual", pct)
                    self._rows[cid]["status"].set_text(self._status_text(cid))
                except Exception as exc:
                    self._rows[cid]["status"].set_text(str(exc))

            def do_curve(_w, cid=ch.id, e=entry):
                try:
                    pts = parse_curve(e.get_text())
                    ch2 = self.engine.channel(cid)
                    c2 = self.engine.ch_cfg(ch2)
                    c2["curve"] = pts
                    self.engine.set_mode(cid, "curve")
                    self._rows[cid]["status"].set_text(self.s["saved"])
                except ValueError:
                    self._rows[cid]["status"].set_text(self.s["bad_curve"])
                except Exception as exc:
                    self._rows[cid]["status"].set_text(str(exc))

            def do_auto(_w, cid=ch.id):
                try:
                    self.engine.set_mode(cid, "auto")
                    self._rows[cid]["mode"].set_active_id("auto")
                    self._rows[cid]["status"].set_text(self._status_text(cid))
                except Exception as exc:
                    self._rows[cid]["status"].set_text(str(exc))

            mode.connect("changed", do_mode)
            applyb.connect("clicked", do_apply)
            curveb.connect("clicked", do_curve)
            autob.connect("clicked", do_auto)

            self._rows[ch.id] = {"info": info, "mode": mode, "scale": scale, "status": status}

            if not ch.writable:
                status.set_text(t["ro"])

        foot = Gtk.Label()
        foot.set_xalign(0.0)
        foot.get_style_context().add_class("dim-label")
        foot.set_text(t["footer"])
        box.pack_start(foot, False, False, 0)

        def refresh():
            for cid, row in self._rows.items():
                r = self.engine.last.get(cid)
                if not r:
                    continue
                bits = ["%.0f°C" % r["temp_c"]] if r.get("temp_c") is not None else [t["temp_unknown"]]
                if r.get("pwm_pct") is not None:
                    bits.append("%.0f%% ШИМ" % r["pwm_pct"])
                if r.get("rpm"):
                    bits.append("%d об/мин" % r["rpm"])
                bits.append({("auto"): t["mode_auto"], "curve": t["mode_curve"],
                             "manual": t["mode_manual"]}.get(r.get("mode"), ""))
                row["info"].set_text(" · ".join(b for b in bits if b))
            return True

        win.connect("destroy", lambda *_a: setattr(self, "_win", None))
        self._win = win
        self._timer = GLib.timeout_add(1000, refresh)
        refresh()
        win.show_all()

    def _status_text(self, cid):
        r = self.engine.last.get(cid) or {}
        key = {"auto": "mode_auto", "curve": "mode_curve",
               "manual": "mode_manual"}.get(r.get("mode") or "", "mode_auto")
        return self.s[key]

    # -- CLI ----------------------------------------------------------------
    def _cfg_mtime(self):
        try:
            return os.stat(self.engine.config_path).st_mtime
        except OSError:
            return 0.0

    def _run_hold(self):
        """Фоновый цикл после выхода HUD: продолжает кривую/ручной процент."""
        if self._hold_alive() and self._hold_pid() != os.getpid():
            print("фоновый контроль уже работает (pid %s)" % self._hold_pid(), file=sys.stderr)
            return 0
        os.makedirs(os.path.dirname(self._hold_pidfile), exist_ok=True)
        with open(self._hold_pidfile, "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
        stop = {"now": False}

        def _term(*_a):
            stop["now"] = True

        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            try:
                signal.signal(sig, _term)
            except (ValueError, OSError):
                pass

        eng = self.engine
        eng.discover()
        eng.load()
        self._hold_log("start pid=%d" % os.getpid())
        deadline = time.time() + 3.0          # дать HUD закрыть сокет
        last_cfg = self._cfg_mtime()
        last_check = time.time()
        try:
            while not stop["now"]:
                if time.time() >= deadline:
                    if self._hud_alive():
                        self._hold_log("hud is back, exit")
                        break
                    if not eng.active_channels():
                        self._hold_log("all auto, exit")
                        break
                eng.tick()
                if time.time() - last_check > 5.0:
                    m = self._cfg_mtime()
                    if m and m != last_cfg:
                        eng.load()
                        last_cfg = m
                        self._hold_log("config reloaded")
                    last_check = time.time()
                time.sleep(max(0.3, float(eng.cfg.get("poll_ms", 1000)) / 1000.0))
        except Exception:
            self._hold_log("error: %s" % traceback.format_exc().replace("\n", " | "))
            try:
                eng.restore_all()
            except Exception:
                pass
        finally:
            try:
                os.unlink(self._hold_pidfile)
            except OSError:
                pass
            self._hold_log("stop pid=%d" % os.getpid())
        return 0

    def cli(self, argv):
        if "--fan-hold" in argv:
            return self._run_hold()
        if not self.engine.channels:
            self.engine.discover()
        self.engine.load()

        if "--fans" in argv:
            rows = self.engine.read_all()
            if "--json" in argv:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
                return 0
            if not rows:
                print(self.s["no_channels"])
                return 0
            print("%-30s %-8s %-5s %-6s %-5s %s" % ("id", "driver", "pwm", "rpm", "temp", "mode"))
            for r in rows:
                pwm = ("%.0f%%" % r["pwm_pct"]) if r.get("pwm_pct") is not None else "—"
                rpm = str(r["rpm"]) if r.get("rpm") else "—"
                temp = ("%.0f" % r["temp_c"]) if r.get("temp_c") is not None else "—"
                print("%-30s %-8s %-5s %-6s %-5s %s%s" % (
                    r["id"], r["driver"], pwm, rpm, temp, r.get("mode", "auto"),
                    "" if r.get("writable") else "  [только чтение]"))
            if self._hold_alive():
                print("\nфоновый контроль: pid %s (выйдет, когда HUD снова запустится)"
                      % self._hold_pid())
            return 0

        if "--fan" in argv:
            i = argv.index("--fan")
            if len(argv) < i + 3:
                print("использование: --fan <id> <процент|auto|curve>")
                return 2
            cid, val = argv[i + 1], argv[i + 2]
            ch = self.engine.channel(cid)
            if ch is None:
                print(self.s["unknown_channel"] % cid)
                return 1
            if not ch.writable:
                print(self.s["no_perm"], file=sys.stderr)
                return 3
            self._stop_hold()          # ручная команда отменяет фоновый контроль
            if val == "auto":
                self.engine.set_mode(cid, "auto")
                print(self.s["set_ok"] % (cid, "auto"))
                return 0
            if val == "curve":
                self.engine.set_mode(cid, "curve")
                print(self.s["set_ok"] % (cid, "curve"))
                return 0
            try:
                pct = float(val)
            except ValueError:
                print("процент должен быть числом 0..100")
                return 2
            self.engine.set_mode(cid, "manual", pct)
            print(self.s["set_ok"] % (cid, "%.0f%%" % pct))
            return 0

        if "--fan-auto" in argv:
            self._stop_hold()
            self.engine.restore_all()
            print(self.s["restored"])
            return 0

        return None
