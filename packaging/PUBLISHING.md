# Публикация NEKOHUD

## TL;DR

1. **GitHub Releases** — самый быстрый путь: прикрепить готовый `.deb` к тегу.
   Пользователь ставит `sudo apt install ./nekohud_<версия>_all.deb`.
2. **PPA на Launchpad** — даёт `apt upgrade` и привычный репозиторий, но нужен
   source-пакет с `debian/`, GPG-ключ и загрузка через `dput`. В центре
   приложений Ubuntu PPA сам по себе не появляется — установка через apt или
   GNOME Software после добавления репозитория.
3. **Snap Store** — единственный реалистичный способ попасть в **App Center**
   как в «магазин». Но строгий confinement не даёт писать в `/sys/.../pwmN`,
   поэтому управление кулерами потребует `classic`-confinement и ручного
   ревью в Snap Store. Без fan-плагина можно выпустить strict-снап.
4. **Flathub** — для мониторинга ещё можно, для записи в sysfs (кулеры) — нет:
   песочница Flatpak этого не позволяет. Как основной канал не подходит.
5. **Debian/Ubuntu archive** — долго: ITP, mentors, спонсор, ревью.

Рекомендация: `.deb` в GitHub Releases + PPA; Snap — только если обязательна
витрина App Center.

## 1. GitHub Releases

```bash
./packaging/build_deb.sh
gh release create v1.5.1 dist/nekohud_1.5.1_all.deb \
  --title "NEKOHUD 1.5.0" --notes "См. README, раздел 1.5.0"
```

Установка у пользователя:

```bash
sudo apt install ./nekohud_1.5.1_all.deb
nekohud
```

Пакет ставит `/usr/bin/nekohud`, плагины в `/usr/share/nekohud/plugins`,
ярлык и иконку, udev-правило для доступа группы `video` к `pwmN`
(управление кулерами). Пользовательские настройки — в `~/.config/nekohud`,
они не трогаются при обновлении/удалении пакета.

## 2. PPA (Launchpad)

Что нужно:

* аккаунт Launchpad и созданный PPA `ppa:<user>/nekohud`;
* GPG-ключ, загруженный в Launchpad;
* **source-пакет**: каталог `debian/` в репозитории —
  `control`, `changelog` (distribution `noble`), `copyright`, `rules`,
  `source/format`, при необходимости `install`/`manpages`;
* `devscripts`, `debhelper`, `dput` на машине сборки.

Схема:

```bash
# в debian/changelog версия должна быть с ревизией, например 1.5.0-1
debuild -S -sa -k<GPG_KEY_ID>
dput ppa:<user>/nekohud ../nekohud_1.5.1-1_source.changes
```

Пользователи:

```bash
sudo add-apt-repository ppa:<user>/nekohud
sudo apt update && sudo apt install nekohud
```

Важно: PPA не индексируется App Center как магазин. Это стандартный
apt-репозиторий; обновления приходят через `apt upgrade`.

## 3. Snap Store и App Center

App Center в Ubuntu показывает **snap-пакеты** (и пакеты из архива Ubuntu).
Чтобы NEKOHUD появился там как приложение:

* `snapcraft.yaml` с `base: core24`, `confinement: classic` (нужен доступ к
  `/sys/class/hwmon` на запись для кулеров) либо `strict` + интерфейсы
  `hardware-observe`, `system-observe`, `udisks2` — но запись `pwmN` в strict
  невозможна;
* `classic`-снапы проходят ручное ревью Snap Store;
* публикация: `snapcraft login`, `snapcraft upload --release=stable nekohud_*.snap`.

Альтернатива: выпустить strict-снап только с мониторингом, а кулеры оставить
для `.deb`/PPA.

## 4. Flathub

Flatpak-песочница не даёт писать в `/sys/class/hwmon/.../pwmN`, а чтение
некоторых sysfs-путей ограничено. Мониторинг частично возможен, управление
кулерами — нет. Для этого приложения Flathub не рекомендуется.

## 5. Свой APT-репозиторий

Если нужен «свой центр обновлений» без Launchpad:

* `reprepro`/`aptly` + подписанный `Release`;
* хостинг на GitHub Pages или своём сервере;
* пользователи добавляют ключ и строку `deb [signed-by=...] ...`.

Даёт обновления, но не витрину App Center.

## 6. Debian/Ubuntu archive

Путь для «в дистрибутиве по умолчанию»: ITP-баг, загрузка в mentors.debian.net,
спонсор, ревью. Месяцы, но потом пакет ставится из архива и виден в App Center.
