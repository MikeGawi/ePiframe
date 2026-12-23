# Upgrading from ePiframe 1.x to 2.0

ePiframe 2.0 is a rewrite: new installer, new photo index, new web interface, Google Drive instead of Google
Photos. Your configuration and your WebUI users come along; the rest is installed fresh. A 1.x installation
can't be updated in place.

**In short:** install ePiframe 2.0 on Raspberry Pi OS Bookworm or Trixie, copy your `config.cfg` and
`misc/users.db` into it, check the configuration, install the 2.0 versions of your plugins.

## Table of Contents
<!--ts-->
   * [Before you start](#before-you-start)
   * [1. Check the system](#1-check-the-system)
   * [2. Replace Google Photos](#2-replace-google-photos)
   * [3. Install ePiframe 2.0](#3-install-epiframe-20)
   * [4. Copy the configuration and the users](#4-copy-the-configuration-and-the-users)
   * [5. Check and start the frame](#5-check-and-start-the-frame)
   * [6. Plugins](#6-plugins)
   * [7. Remove ePiframe 1.x](#7-remove-epiframe-1x)
   * [What else changed](#what-else-changed)
<!--te-->

## Before you start

Copy these files from the 1.x folder (e.g. `/home/pi/ePiframe`) to another computer or a safe place:

* `config.cfg` - your configuration
* `misc/users.db` - the WebUI users and their API keys (if you created users)
* the `plugins` folder - to know which plugins you use and to keep their `config.cfg` files
* `drive_key.json` or other files your configuration points to, and the photos of the local folder if they
  exist only on the frame

## 1. Check the system

ePiframe 2.0 needs Raspberry Pi OS **Bookworm** or **Trixie** (Python 3.11 or newer):
```
grep VERSION_CODENAME /etc/os-release
```

ePiframe 1.x usually ran on Buster or Bullseye. These can't run ePiframe 2.0: install a current Raspberry Pi OS
on a new card (see [Prepare the Raspberry Pi](../INSTALL.md#prepare-the-raspberry-pi)) and keep the old card as a
backup until the new frame works. A fresh card is the cleanest way on Bookworm too.

## 2. Replace Google Photos

Google Photos no longer gives applications access to whole libraries (see issue
[#114](https://github.com/MikeGawi/ePiframe/issues/114)), so ePiframe 2.0 can't use it. Move your album to one
of the 2.0 sources:

* **[Google Drive](../INSTALL.md#google-drive-source)** - upload the photos to a Drive folder and share it with a
  service account; the frame keeps only the list of photos and downloads the one it shows. `epiframe setup-drive`
  walks you through it.
* **[Local folder](../INSTALL.md#local-source)** - copy the photos to the frame, or keep the folder in sync with a
  cloud storage with [Rclone](https://rclone.org/).
* A plugin source (see [Plugins](#6-plugins)).

To get the photos out of Google Photos use [Google Takeout](https://takeout.google.com/) (*Google Photos*, the
album you showed on the frame).

## 3. Install ePiframe 2.0

Install it as described in [Installation](../INSTALL.md#installation): with `install.sh` (into `~/ePiframe`) or
with the DEB package.

On a card that still has ePiframe 1.x:
* install into a **new folder** (`install.sh` refuses to update or reuse a 1.x folder: rename the 1.x folder,
  e.g. `mv ~/ePiframe ~/ePiframe-1.x`, or use `--path`);
* `install.sh` finds the 1.x service and asks to replace it: answer yes (it stops and disables the 1.x service).

## 4. Copy the configuration and the users

| | `install.sh` | DEB package |
|---|---|---|
| `config.cfg` | `~/ePiframe/config.cfg` | `/etc/epiframe/config.cfg` |
| `misc/users.db` | `~/ePiframe/misc/users.db` | `/var/lib/epiframe/users.db` |

With the DEB package copy them with `sudo` and give them to the `epiframe` user:
`sudo chown epiframe: /etc/epiframe/config.cfg /var/lib/epiframe/users.db`.

The first `epiframe` command (or the service) upgrades both files automatically:

* **`config.cfg`** is rewritten in the 2.0 layout with the 2.0 help texts and your values:
  * new entries get their default values (e.g. the status icons, the fast refresh: off);
  * the obsolete entries are dropped and listed in the log: the Google Photos entries (`use_google_photos`,
    `cred_file`, `pickle_file`, `album_names`, `refresh_rate`, ...), `rrdtool_bin_path`, `photo_index_file`,
    `photo_list_file`;
  * old formats are converted: `sort_desc` becomes `sorting`, dates `YYYY.MM.DD hh:mm:ss` become
    `YYYY-MM-DD hh:mm:ss`; entries in another section are moved to their 2.0 section.
* **`users.db`** keeps the users, their passwords and their API keys (scripts and integrations using a key keep
  working). The 1.x password hashes are replaced by stronger ones on each user's first login; users without an
  API key can make one on the *Users* page. The keys themselves are replaced by hashes: note them down before, if you
  need to see them again.

Then check the paths in `config.cfg`: absolute 1.x paths (e.g. `/home/pi/ePiframe/photos`) must point to the new
places. Relative paths are relative to the ePiframe folder (DEB package: `/var/lib/epiframe`).

## 5. Check and start the frame

```
epiframe check-config        # every problem of the configuration, with the entry name
epiframe test                # gets and converts a photo without the display
epiframe test-display        # shows it on the display
sudo systemctl start ePiframe
```

The first start indexes the photos. A big local library (tens of thousands of photos) is scanned in the
background: the frame shows the photos found so far within seconds, the WebUI status bar shows the progress.

## 6. Plugins

ePiframe 2.0 has a new plugin interface (Plugin API v2): 1.x plugins don't load (they are skipped with an error in
the log, the frame keeps working).

* Install the 2.0 version of each plugin (see the list in [ePiframe_plugin](https://github.com/MikeGawi/ePiframe_plugin))
  as described in [Plugins](../INSTALL.md#plugins), then copy the plugin's 1.x `config.cfg` into its folder (its
  values are upgraded the same way).
* Your own plugin: [Migrating a 1.x plugin](https://github.com/MikeGawi/ePiframe_plugin/blob/master/docs/SETUP.md#migrating-a-1x-plugin)
  lists what changed (e.g. there is no `change_photos_list` anymore, plugin pages use `add_website`).

## 7. Remove ePiframe 1.x

When the new frame works, delete the 1.x folder. ePiframe 1.x installed its Python packages system-wide with
`sudo pip3`; ePiframe 2.0 doesn't use them (it has its own environment), so on the same card they can stay.

## What else changed

### Command line

The `./ePiframe.py` options became commands of the `epiframe` command (it works from any folder):

| ePiframe 1.x | ePiframe 2.0 |
|---|---|
| `./ePiframe.py` | `epiframe` |
| `./ePiframe.py --check-config` | `epiframe check-config` |
| `./ePiframe.py --test` | `epiframe test` |
| `./ePiframe.py --no-skip` | `epiframe test --no-skip` |
| `./ePiframe.py --test-display [file]` | `epiframe test-display [file]` |
| `./ePiframe.py --test-convert [file]` | `epiframe test-convert [file]` |
| `./ePiframe.py --convert <source> <target>` | `epiframe convert <source> <target>` |
| `./ePiframe.py --users` | `epiframe users` |
| `./ePiframe.py --refresh` | - (no Google Photos) |
| `./ePiframe_service.py` | `epiframe service` (the systemd service runs it) |

New commands: `setup-drive`, `test-telegram`, `test-weather`, `test-web`, `redisplay`, `prepare`, `index` (see
[Command line](../INSTALL.md#command-line)).

### Telegram bot

The same commands. **Only the chats listed in `chat_id` can control the frame**: with an empty list nobody can
(in 1.x everybody could). `epiframe test-telegram` shows the ids of your chats and saves them.

### API

The same endpoints and parameters (`get_image`, `get_status`, `get_log`, `action=`, `display_power=`,
`upload_photo`) and the same API keys. New: `get_stats`, `openapi.json` with the documentation at `/api-docs`;
`display_power=` also takes `on`/`off`; the status has an `indexing` field; errors always come as JSON with an
HTTP status. See [ePiframe API](API.md).

### Web interface

A new interface (home, logs, statistics, settings with help texts, tools, plugins, API documentation, light and
dark theme) on the same address and port, with the same users.

### Behavior

* `convert=0` shows the photo as it is (1.x never showed it).
* The statistics start empty: the 1.x RRDtool history is not taken over.
* The random order starts a new cycle (the 1.x index and list files are replaced by `photos.db`).
* The status icons (busy, offline, error), the fast refresh and the 4-gray mode are new and off by default (see
  [Service control](../INSTALL.md#service-control) and [Display](../INSTALL.md#display)).
* Switches in `config.cfg` take `1`/`0` as before; `on`/`off`, `yes`/`no` and `true`/`false` are understood too.
