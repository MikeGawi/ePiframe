# ePiframe Documentation

## Table of Contents
<!--ts-->
   * [Installation](#installation)
      * [Prepare the Raspberry Pi](#prepare-the-raspberry-pi)
      * [Install with install.sh](#install-with-installsh)
      * [Install the DEB package](#install-the-deb-package)
      * [Wi-Fi power saving](#wi-fi-power-saving)
      * [Hardware watchdog](#hardware-watchdog)
      * [Manual installation](#manual-installation)
      * [Upgrading from ePiframe 1.x](#upgrading-from-epiframe-1x)
   * [Next steps](#next-steps)
   * [Photo sources](#photo-sources)
      * [Local Source](#local-source)
      * [Google Drive Source](#google-drive-source)
      * [Immich and Nextcloud](#immich-and-nextcloud)
      * [Without the Internet](#without-the-internet)
   * [Weather Stamp](#weather-stamp)
   * [Photo Info Stamp](#photo-info-stamp)
   * [Telegram Bot](#telegram-bot)
      * [Uploaded photos](#uploaded-photos)
      * [Problem Notifications](#problem-notifications)
      * [More notifications](#more-notifications)
      * [Webhooks](#webhooks)
   * [Web User Interface](#web-user-interface)
      * [WebUI Users](#webui-users)
      * [API](#api)
      * [HTTPS](#https)
      * [Remote access](#remote-access)
   * [Home Assistant](#home-assistant)
   * [Buttons on the Frame](#buttons-on-the-frame)
   * [e-Paper Care](#e-paper-care)
   * [Plugins](#plugins)
      * [Overlays](#overlays)
      * [Tiles](#tiles)
      * [The photo in a part of the display](#the-photo-in-a-part-of-the-display)
      * [Cadence of a Photo Source](#cadence-of-a-photo-source)
   * [Update](#update)
      * [Update the DEB package](#update-the-deb-package)
      * [Update from the WebUI, the bot or Home Assistant](#update-from-the-webui-the-bot-or-home-assistant)
      * [When an update fails](#when-an-update-fails)
      * [Check a downloaded package](#check-a-downloaded-package)
      * [New version notice](#new-version-notice)
   * [Backup and restore](#backup-and-restore)
      * [Move to a fresh installation](#move-to-a-fresh-installation)
   * [Uninstalling](#uninstalling)
   * [Configuration](#configuration)
      * [Display](#display)
      * [Times of the photo changes](#times-of-the-photo-changes)
      * [Hold the photo](#hold-the-photo)
      * [Order of the photos](#order-of-the-photos)
      * [Two photos side by side](#two-photos-side-by-side)
      * [Working hours](#working-hours)
      * [Safe margins](#safe-margins)
   * [Command line](#command-line)
   * [Service control](#service-control)
      * [Network recovery](#network-recovery)
      * [Unclean stops](#unclean-stops)
      * [Read-only SD card (overlay file system)](#read-only-sd-card-overlay-file-system)
   * [Debugging](#debugging)
      * [Diagnostics](#diagnostics)
         * [Support bundle](#support-bundle)
      * [Known issues](#known-issues)
<!--te-->

## Installation

ePiframe runs on Raspberry Pi OS **Bookworm** or **Trixie** (32-bit or 64-bit, Lite is enough) with Python 3.11
or newer. There are two ways to install it:

* **[install.sh](#install-with-installsh)** (recommended) - a git checkout of the latest release in your home
  folder, run as your user; easy to update, to add plugins to and to look into.
* **[DEB package](#install-the-deb-package)** - the files in the standard system places, run as its own
  `epiframe` user.

Both need the internet during the installation (system packages, the Python packages and the display libraries
are downloaded). On a Raspberry Pi Zero the installation takes 10-20 minutes.

### Prepare the Raspberry Pi

* [Install Raspberry Pi OS](https://www.raspberrypi.com/documentation/computers/getting-started.html) with the
  official [Raspberry Pi Imager](https://www.raspberrypi.com/software/) (2.x). In its settings set the hostname,
  your user, the Wi-Fi network and enable SSH, so the Raspberry Pi can run headless.
* [Assemble the Raspberry Pi and power it](https://projects.raspberrypi.org/en/projects/raspberry-pi-setting-up),
  [find its IP address](https://www.raspberrypi.com/documentation/computers/remote-access.html) and
  [log in with SSH](https://www.raspberrypi.com/documentation/computers/remote-access.html#secure-shell-from-linux-or-mac-os).
* [Update the system](https://www.raspberrypi.com/documentation/computers/os.html): `sudo apt update && sudo apt full-upgrade`.

### Install with install.sh

Logged in as the user who will own the frame:
```
wget https://raw.githubusercontent.com/MikeGawi/ePiframe/master/install.sh
sudo bash install.sh
rm install.sh
```

The script:
* installs the system packages (ImageMagick, dcraw, WebP tools, fbi, git, ...),
* clones the latest ePiframe release into `~/ePiframe`,
* creates its Python environment with [uv](https://docs.astral.sh/uv/) (in `~/ePiframe/.venv`, the system Python
  is not changed; prebuilt packages from [piwheels](https://www.piwheels.org/) on 32-bit Raspberry Pi OS),
* downloads the Waveshare and Pimoroni display libraries (the versions ePiframe was tested with) into `~/ePiframe/lib`,
* enables SPI and I2C, adds your user to the `spi`, `gpio`, `i2c`, `video` and `tty` groups and allows it to
  reboot, power off, restart ePiframe, use the HDMI viewer and start the [update](#update-from-the-webui-the-bot-or-home-assistant)
  without a password (`/etc/sudoers.d/epiframe`),
* turns Wi-Fi power saving off and the hardware watchdog on (see [Wi-Fi power saving](#wi-fi-power-saving) and
  [Hardware watchdog](#hardware-watchdog)),
* installs and enables the `ePiframe` service, the `epiframe-update` unit and the `epiframe` command, creates `config.cfg`,
* asks whether to set the frame up in a browser: *yes* turns the [WebUI](#web-user-interface) on for your network and
  starts the frame with the [setup](#setup-in-the-browser); *no* leaves the WebUI off and offers the
  [Google Drive](#google-drive-source) setup in the terminal,
* shows the next steps.

Options (`sudo ./install.sh --help` in the ePiframe folder):

| Option | |
|---|---|
| `--update` | [update](#update) the installation (also of the [DEB package](#update-the-deb-package)), going back when the new version fails |
| `--uninstall` | [remove](#uninstalling) the service (the ePiframe folder stays) |
| `--plugins` | install the Python packages of the [plugins](#plugins) |
| `--next-steps` | show the steps after the installation |
| `--path DIR` | installation folder (default: `~/ePiframe`) |
| `--user NAME` | user who owns the files and runs the service (default: the user who ran `sudo`) |
| `--branch REF` | release tag or branch to install (default: the latest release) |
| `--yes` | don't ask, take the default answers (the WebUI stays off) |
| `--no-hardware` | not a Raspberry Pi (e.g. a PC for plugin development): skip the Raspberry Pi checks, SPI/I2C and the GPIO packages |

The installation log is in `/tmp/epiframe-install.*.log` (kept when something fails).

Move to [next steps](#next-steps).

### Install the DEB package

Download the package for your system from the [releases page](https://github.com/MikeGawi/ePiframe/releases):
`armhf` for 32-bit Raspberry Pi OS (also the Raspberry Pi Zero), `arm64` for 64-bit Raspberry Pi OS. Then:
```
sudo apt install ./epiframe_<version>_<architecture>.deb
```

The package uses the standard system places and runs as its own `epiframe` user:

| | |
|---|---|
| `/opt/epiframe` | the code, the display libraries and the Python environment (created while the package is configured) |
| `/etc/epiframe` | `config.cfg` |
| `/var/lib/epiframe` | photos, logs, the photo and statistics databases, users, `plugins/` |

The `epiframe` command runs as the `epiframe` user (through `sudo` for other users), in `/var/lib/epiframe`:
relative paths in the configuration and file arguments of the commands are relative to it.

Like `install.sh`, the package enables SPI/I2C and the [hardware watchdog](#hardware-watchdog) and turns
[Wi-Fi power saving](#wi-fi-power-saving) off on a Raspberry Pi. It asks whether to set the frame up in a browser too;
without a terminal (or with `DEBIAN_FRONTEND=noninteractive`) it doesn't ask and leaves the WebUI off.

Move to [next steps](#next-steps).

**_NOTE_** - `install.sh` and the DEB package don't mix: remove one installation before installing the other
(the package warns about a service left by `install.sh`). After `install.sh --uninstall` run `hash -r` (or log in
again): the shell remembers the removed `/usr/local/bin/epiframe` instead of the package's `/usr/bin/epiframe`.

### Wi-Fi power saving

A frame runs on mains power all the time, and with Wi-Fi power saving on, the Wi-Fi of some Raspberry Pis (e.g.
the Zero W) may drop the connection and not come back until a reboot: no photos from Google Drive, no SSH, WebUI or
Telegram. So on a Raspberry Pi with NetworkManager (Raspberry Pi OS Bookworm and newer) the installer, `--update`
and the DEB package write `/etc/NetworkManager/conf.d/99-epiframe-wifi-powersave.conf` (`wifi.powersave = 2`) and
turn power saving off at once, without reconnecting. Check it with `iw wlan0 get power_save`.

The installer never replaces an existing file: to keep power saving on, change the value in it to `3`. Uninstalling
ePiframe removes the file (power saving comes back after a reboot). If the Wi-Fi drops anyway, the service restarts
it (see [network recovery](#network-recovery)).

### Hardware watchdog

The Raspberry Pi has a hardware watchdog: once systemd starts resetting it, the Raspberry Pi restarts by itself
when the whole system hangs (e.g. out of memory or a kernel problem) and stops resetting it for 15 seconds. A hung
frame then comes back without anybody unplugging it. On a Raspberry Pi with a watchdog (`/dev/watchdog`) the
installer, `--update` and the DEB package write `/etc/systemd/system.conf.d/99-epiframe-watchdog.conf`
(`RuntimeWatchdogSec=15`, and `RebootWatchdogSec=10min` for a reboot that hangs) and make systemd read it at once
(`systemctl daemon-reexec`). Check it with `systemctl show -p RuntimeWatchdogUSec` (`15s`). Nothing is changed
when you set a watchdog up yourself (the installer then says `On already (...)`).

The installer never replaces an existing file (it says `Kept ...`), so to keep the watchdog off comment its lines
out (don't delete the file, the next `--update` would write it again) and make systemd read it:
```
sudo sed -i 's/^\(RuntimeWatchdogSec\|RebootWatchdogSec\)/#\1/' /etc/systemd/system.conf.d/99-epiframe-watchdog.conf
sudo systemctl daemon-reexec
systemctl show -p RuntimeWatchdogUSec
```
`0` or `infinity` means the watchdog is off (if it still shows `15s`, reboot). Uninstalling ePiframe removes the
file (the watchdog goes off after a reboot). The service itself is watched by
systemd too, see [Service control](#service-control).

### Manual installation

<details>
<summary>Click to expand</summary>

`install.sh` is the reference for these steps (it is a readable bash script).

* Install the system packages:
```
sudo apt install git ca-certificates curl imagemagick webp dcraw fbi python3
# on a Raspberry Pi
sudo apt install liblgpio1
# on 64-bit Raspberry Pi OS (packages built from source)
sudo apt install gcc python3-dev swig liblgpio-dev
```
* Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
* Get ePiframe (use the latest release tag, see the [releases page](https://github.com/MikeGawi/ePiframe/releases))
  and create its Python environment:
```
git clone --branch <release tag> https://github.com/MikeGawi/ePiframe.git ~/ePiframe
cd ~/ePiframe
uv sync --locked --no-dev --python /usr/bin/python3
```
  On 32-bit Raspberry Pi OS the packages come prebuilt from piwheels; install the system libraries they need:
  `sudo apt install $(.venv/bin/python scripts/piwheels_apt.py)`.
* Copy the display libraries into `lib/` (`WAVESHARE_COMMIT` and `INKY_COMMIT` in `install.sh` are the tested versions):
  `RaspberryPi_JetsonNano/python/lib/waveshare_epd` of [Waveshare e-Paper](https://github.com/waveshareteam/e-Paper)
  to `lib/waveshare_epd`, and `inky` of [Pimoroni Inky](https://github.com/pimoroni/inky) to `lib/inky`.
* Enable SPI (and I2C for Pimoroni Inky) with `sudo raspi-config` (*Interface Options*) and add your user to the
  `spi`, `gpio`, `i2c`, `video` and `tty` groups: `sudo usermod -a -G spi,gpio,i2c,video,tty $USER`.
* Install the service: fill in your user and the ePiframe folder in `misc/ePiframe.service.org`, save it as
  `/etc/systemd/system/ePiframe.service` and enable it:
```
sed -e "s|@USER@|$USER|g" -e "s|@DIR@|$HOME/ePiframe|g" misc/ePiframe.service.org | sudo tee /etc/systemd/system/ePiframe.service
sudo systemctl daemon-reload
sudo systemctl enable ePiframe.service
```
* Copy `src/epiframe/config/config.default` to `config.cfg` in the ePiframe folder and use
  `~/ePiframe/.venv/bin/epiframe` (run it in the ePiframe folder) as the `epiframe` command.
* Reboot, the restart button of the WebUI and HDMI displays need the rules of `sudoers_rules` in `install.sh`
  in `/etc/sudoers.d/`.
* Optionally turn [Wi-Fi power saving](#wi-fi-power-saving) off and the [hardware watchdog](#hardware-watchdog)
  on: the files of `wifi_powersave_config` and `watchdog_config` in `install.sh`.

</details>

### Upgrading from ePiframe 1.x

ePiframe 2.0 can't update a 1.x installation in place (`install.sh --update` refuses a 1.x folder). The steps in
short; the full guide is in [docs/MIGRATION.md](docs/MIGRATION.md):

* Install ePiframe 2.0 into a new folder, or on a fresh card with Raspberry Pi OS Bookworm / Trixie (ePiframe 1.x
  ran on older systems, which ePiframe 2.0 doesn't support).
* Copy the 1.x `config.cfg` and `misc/users.db`:
  * `install.sh`: to the same places in the new folder (`~/ePiframe/config.cfg`, `~/ePiframe/misc/users.db`);
  * DEB package: `config.cfg` into `/etc/epiframe`, `users.db` into `/var/lib/epiframe` (owner `epiframe`).

  Both are upgraded automatically: missing options get their defaults, the Google Photos options are dropped, old
  users get API keys. Check the paths in `config.cfg` (e.g. absolute `/home/pi/ePiframe/...` paths) and run
  `epiframe check-config`.
* Google Photos is not supported anymore: use the [Local Source](#local-source), the
  [Google Drive Source](#google-drive-source) or a plugin.
* Plugins need their versions for the Plugin API v2.
* The Telegram bot answers only the chats in `[Telegram bot]->chat_id`; in 1.x an empty list allowed everybody.
* Command line options became [commands](#command-line): `./ePiframe.py --test` is now `epiframe test`.

## Next steps

### Setup in the browser

After *yes* to the question of the installer connect the display (and reboot, if the installer enabled SPI/I2C). The
frame shows the **welcome screen**: the address of the WebUI and its QR code. The installer shows the address and the
QR code too (in a terminal), for a display that doesn't work yet: the welcome screen uses the default display
(Waveshare 7.5" V2) until the display step below sets yours. The WebUI leads through:

1. **Login** - the first [user](#webui-users). Without one anyone in your network can open the WebUI, also this setup.
2. **Display** - the [display](#display) from the list, how the frame hangs, and the test pattern.
3. **Photos** - the [local folder](#local-source), [Google Drive](#google-drive-source) or a [plugin](#plugins).
4. **Test photo** - shows the first photo.

A [backup](#backup-and-restore) of another frame can be restored instead. Every step can be left out, and the whole
setup skipped; it is always in *Settings* → *Setup step by step*. Frames installed before ePiframe 2.5 don't start with
it.

The welcome screen also comes when a new frame has no photos to show, with the folder for them (or how to turn the WebUI
on). The next photo replaces it.

### Setup in the terminal

* Connect the display (and reboot if the installer enabled SPI/I2C).
* Put photos into the [local folder](#local-source) (`photos` in the ePiframe folder by default; DEB package:
  `/var/lib/epiframe/photos`) or set up [Google Drive](#google-drive-source) with `epiframe setup-drive`.
* Configure ePiframe in `config.cfg` (`~/ePiframe/config.cfg`, DEB package: `/etc/epiframe/config.cfg`): the
  photo source and the [display](#display) at least. Every option is described in the file; the
  [WebUI](#web-user-interface) settings pages show the same help.
* Check the configuration: `epiframe check-config`.
* Test it without the display: `epiframe test` (gets and converts a photo), then with the display:
  `epiframe test-display`.
* Start the frame: `sudo systemctl start ePiframe` (it starts on boot too).
* Enjoy your ePiframe!

## Photo sources

Several sources can be enabled at once; the photos of all of them are filtered and ordered together. Photos are
indexed in a database (`photos.db`), so big libraries (hundreds of thousands of photos) work even on a Raspberry
Pi Zero: the full scans run in the background at a low priority and the frame shows the photos indexed so far
(see `epiframe index` in [Command line](#command-line)).

### Local Source

ePiframe can pull photos from a local folder (and its subfolders) set in `[Sources]->local_path`. This option is
good for offline devices and when the folder is synced with external sources.

Photos are recognized by their extension (case-insensitive, all formats including RAW; videos are skipped) and
sorted / filtered by the time they were taken (EXIF), or by their modification time when it is unknown. New, changed
and deleted photos are picked up on each photo change; a full scan runs once a day.

The time taken (with the size and the place of the photo, for later features) is read from the files in the
background, at the lowest priority, a little at a time: until a photo has been read, its modification time is used.
On a Raspberry Pi Zero a big library takes hours the first time (much longer for HEIC and RAW files, which need
ImageMagick); afterwards only new and changed photos are read.

#### Network share or USB drive

The local folder can be a mounted NAS share (e.g. SMB with `cifs` in `/etc/fstab`, with the `nofail` option) or a
USB drive. While it isn't mounted, the folder is missing or empty: ePiframe then keeps its photos in the index
(with the information which of them were shown) and logs `The local folder ... is missing or empty (not
mounted?)`; the photo change fails with that error until the folder is back (with other sources, their photos are
shown meanwhile). If you empty the folder on purpose, turn the local source off or put new photos into it.

An SMB (Windows, Samba, most NAS) share mounted at the start of the frame, read only:

1. Install the tools: `sudo apt install cifs-utils`
2. Keep the login of the share in a file only root can read, `/etc/epiframe-smb` (`sudo nano /etc/epiframe-smb`,
   then `sudo chmod 600 /etc/epiframe-smb`):
   ```
   username=<user of the share>
   password=<password of the share>
   ```
3. Make the mount point: `sudo mkdir -p /mnt/photos`
4. Add a line to `/etc/fstab` (`sudo nano /etc/fstab`; one line, the address and the share of your NAS):
   ```
   //192.168.1.20/photos /mnt/photos cifs credentials=/etc/epiframe-smb,ro,uid=epiframe,gid=epiframe,iocharset=utf8,nofail,_netdev,x-systemd.automount 0 0
   ```
   `uid` and `gid` are the user of the service: `epiframe` with the DEB package, your user (e.g. `pi`) with
   `install.sh`. `nofail` lets the frame start without the NAS, `x-systemd.automount` mounts the share at the first
   use (also when the NAS comes up later). Some old NAS need `vers=1.0` or `vers=2.0` added.
5. Mount it now and check it: `sudo systemctl daemon-reload && sudo mount /mnt/photos && ls /mnt/photos`
6. Set `[Sources]->local_path=/mnt/photos` (the [WebUI](#web-user-interface) *Settings → Sources*) and keep
   `local_subfolders=1` for the subfolders.

The share is read every photo change for the changes, like a folder on the card: a library of many thousands of
photos on a slow NAS may need the [Immich or Nextcloud](#immich-and-nextcloud) source instead, if the NAS runs one.

#### Cloud sync

As proposed by [@spn91](https://github.com/spn91) the local folder can be synchronized with nearly every cloud
storage using [Rclone](https://rclone.org/).

#### Other sources

Photos from several image hosting sites can be downloaded to the local folder with 3rd party software:

* [gallery-dl](https://github.com/mikf/gallery-dl) - a command-line program to download image galleries and collections from DeviantArt, Flickr, Instagram, Pinterest and many more
* [iCloud Photos Downloader](https://github.com/icloud-photos-downloader/icloud_photos_downloader) - a command-line tool to download all your iCloud photos

#### Pre-process photos

Photos can be converted for the display in advance (to save the Raspberry Pi's time or to convert them on
another computer) with the `epiframe convert` [command](#command-line); then switch `[Image]->convert` off.

### Google Drive Source

ePiframe can show photos from Google Drive folders (and their subfolders). The frame signs in as a Google Cloud *service account* with read-only access: there is no browser sign-in and no token that expires. Only the list of photos and a few photos fetched ahead are kept on the frame (see [Without the Internet](#without-the-internet)).

The easiest way is the setup tool, which shows the steps below with direct links, stores the key file (readable only by its owner), checks that every folder can be read (explaining what is wrong if not) and saves the configuration:

```
epiframe setup-drive          # in the console (give the path of the key file, or paste the whole file)
epiframe setup-drive --web    # in a browser on another computer (a one-time link is printed)
```

The WebUI has the same setup on its *Drive* page (*Settings → Sources → Set up Google Drive*).

Manual setup:

1. In the [Google Cloud console](https://console.cloud.google.com/) create a project (or use an existing one) and enable the **Google Drive API** for it.
2. In *IAM & Admin → Service Accounts* create a service account (no roles needed), open it, go to *Keys → Add key → Create new key → JSON* and download the key file.
3. Copy the key file to the frame, e.g. as `drive_key.json` in the ePiframe folder (DEB package: `/var/lib/epiframe`, readable by the `epiframe` user). Keep it private: anyone with this file can read the folders shared with the service account.
4. In Google Drive share each photo folder with the service account e-mail (`...@<project>.iam.gserviceaccount.com`, it is in the key file as `client_email`) with *Viewer* access.
5. In `config.cfg` set `use_drive=1`, `drive_folders` to the folder link (or ID; several folders separated with commas) and `drive_key_file` to the key file path, then run `epiframe check-config`.

Photos are recognized by their type (or extension, for RAW files) and sorted/filtered by the time they were taken (EXIF), or by their modification time when it is unknown. Changes in Drive are picked up incrementally (Drive Changes API), so a large library is not listed again on every refresh. The [interval multiplication](#configuration) hot word can be put in the file description in Drive (*File information → Details → Description*).

**_NOTE_** - Google Photos doesn't sync to Google Drive anymore, so upload the photos straight to the shared Drive folder.

### Immich and Nextcloud

The official plugins bring the photos of a photo server as a photo source, next to the local folder and Google Drive
(ePiframe 2.6+, *Plugins → Install* in the WebUI):
* [immich_ePiframe](https://github.com/MikeGawi/immich_ePiframe): an [Immich](https://immich.app/) server, the whole
  library or chosen albums, with an API key;
* [nextcloud_ePiframe](https://github.com/MikeGawi/nextcloud_ePiframe): folders of [Nextcloud](https://nextcloud.com/)
  (with an app password) or of another WebDAV server.

Their libraries are listed in the background like Google Drive (a big library doesn't slow the photo changes), and
only the changes are asked for at a photo change. Only the photo about to be shown is downloaded: the original, or
the JPEG preview of the server for HEIC and RAW files. The time taken, the size and the place come from the server,
for the [photo info stamp](#photo-info-stamp) and the [two photos side by side](#two-photos-side-by-side). An
unreachable server keeps its photos in the index; the frame shows what it has [offline](#without-the-internet).

### Without the Internet

The service fetches the next `[Sources]->prefetch_photos` photos (5 by default) ahead in the background, after every
photo change and as soon as the internet is back: a photo change then takes the first of them and doesn't wait for a
download. Without the internet the frame shows them, then the last 10 shown photos again (round, never the same one
twice in a row; this doesn't count as their turn in the random order), then the local photos. The photos fetched ahead
are originals of Google Drive and of plugin sources with their own files (not of the local folder) and follow the
order and the filters of the settings; changed settings drop the ones that don't fit anymore. They are kept in
`[General]->cache_path` (`cache` by default), at most 300 MB together with the shown ones. `prefetch_photos=0` fetches
only the photo to show at its change (as before 2.6) and empties the cache. `epiframe prefetch` fetches them by hand.

Offline the [weather stamp](#weather-stamp) shows the stored forecast.

## Weather Stamp

<img align="right" src="docs/assets/weather.webp" width="400" alt="A photo with the weather stamp: icon and temperature">

ePiframe can show a weather stamp (icon + temperature) in a chosen corner, color and size. The weather information is taken from [OpenWeather](https://openweathermap.org/api) for the given coordinates.

To get the needed values:
* Create an account in [OpenWeather](https://home.openweathermap.org/users/sign_up) and sign in
* Go to _Profile → My API Keys_ and copy the generated API key to `[Weather]->apikey`
* Find the coordinates of the place, e.g. on [Maps.ie](https://www.maps.ie/coordinates.html), and put them in `[Weather]->lat` and `[Weather]->lon`
* Enable `[Weather]->show_weather=1` and set the other weather stamp options (size, position and color; position `4`
  makes it a [tile](#tiles))
* The weather stamp appears on the photo after the next photo change
* `[Weather]->weather_refresh` (minutes, `0` by default) refreshes the weather stamp between the photo changes too:
  only the overlays are put on the photo again, without a new conversion (see [Overlays](#overlays)), not more often
  than `[Display]->overlay_interval` (on e-Paper every refresh makes the panel flash)

Without the internet the stamp shows the weather forecast stored while the frame was online (OpenWeather's 5 days in
3-hour steps, fetched again every 3 hours, `forecast.json` in `[General]->cache_path`), with `~` before the temperature
(`~21°C`); after its 5 days there is no stamp.

**_NOTE_** - `epiframe test-weather` checks the API key and the coordinates with the same request the frame makes (also before they are in the configuration) and offers to save them and enable the weather stamp. A new OpenWeather key can take a few hours to become active.

## Photo Info Stamp

ePiframe can show the information of the photo on it, in a chosen corner, color and size like the weather stamp
(`[Photo info]->info_position=4` makes it a [tile](#tiles)). In the other bottom corner its last line stands on the
baseline of the weather, so both read as one line (a big font with descenders lifts it a little):
* `info_date` - the date the photo was taken (EXIF), in the language of `[General]->language`, e.g. _14 July 2024_
* `info_place` - the place it was taken (its GPS position), e.g. _Paris, France_ (off by default, see below)
* `info_caption` - its description in Google Drive or the comment of the image file, without the
  [hot word](#configuration) of `interval_mult_hotword`; comments written by cameras and programs
  (e.g. _OLYMPUS DIGITAL CAMERA_) are left out

Enable `[Photo info]->show_photo_info=1`; the stamp appears after the next photo change. The bot sends the same info as the
caption of the photos of `/current` and `/original`, with the source of the photo; with the stamp off only what needs
no network and no ImageMagick (the date, a caption of Google Drive, a plugin or an upload). A photo without the date or the
GPS position in its EXIF data simply gets less (Google Drive gives both from its own photo data; local photos are read by
the background indexing, a photo not read yet is read at the photo change).

**_NOTE_** - The place names come from [OpenStreetMap](https://www.openstreetmap.org/copyright) (place names
© OpenStreetMap contributors, by its [Nominatim](https://nominatim.org) service). The GPS position of the shown photo is
sent to `nominatim.openstreetmap.org` rounded to about 100 m, once for each place and language: the names are kept in
the photo index, so a photo shown again or taken nearby needs no request. Without the network a new place is left out
and asked for again the next time.

## Telegram Bot

<img align="right" src="docs/assets/tg.webp" width="200" alt="The Telegram bot of ePiframe in a chat">

ePiframe can be controlled by a Telegram bot ([pyTelegramBotAPI](https://github.com/eternnoir/pyTelegramBotAPI)), which runs in the ePiframe service.

To set it up:
* Create a [Telegram](https://telegram.org/) account on any device
* Talk to [BotFather](https://telegram.me/BotFather) - father of all bots
* Create a new bot with the `/newbot` command, e.g. name `ePiframeBot` and username `ePiframeBot` (add some numbers at the end to make it unique or use another username)
* BotFather presents the _HTTP API token_; you can set other bot options there too (description, image, groups, ...). The list of commands is registered by ePiframe itself when the bot starts and appears in the Telegram app menu
* Run `epiframe test-telegram` and enter the token: it checks the token and the connection. Then search in the Telegram app for the bot's username and write anything to it (from each chat that should control the frame, e.g. a private chat and a group). The bot answers with the id of the chat. Stop the test with Ctrl+C and let it save the token and the chat ids (it also enables the bot)
* Or do it by hand: put the token in `[Telegram bot]->token`, enable `[Telegram bot]->use_telebot=1` and put the chat ids in `[Telegram bot]->chat_id` (comma separated). Without chat ids the running bot answers every chat with its id
* [Restart](#service-control) the ePiframe service; from now on the commands sent from the allowed chats control the frame

The bot understands these commands:
```
start - Show help
help - Show help
ping - Ping frame
echo - Say # text
status - Show frame status
when - Show next update time
current - Show current photo
original - Show current original photo
stats - Show statistics charts (# = day, week, month or year)
log - Show the last lines of the log (# = how many)
next - Show the next photo
previous - Show the photo shown before (again: one further back)
longer - Show the current photo # times longer
hold - Keep the current photo (# = 2h, 18:00, tomorrow; without: until resumed)
resume - Change the photos again after a hold
display - Turn the HDMI display on or off (# = on/off/toggle), show its state
clean - Clean the e-Paper display (black, white, the photo again)
restart - Restart the ePiframe service
reboot - Reboot the frame
update - Update ePiframe to the newest release (it goes back when that fails)
poweroff - Power off the frame
storage - Clear the e-Paper display to white and power off (to store the frame)
message - Show a message on the frame (# = the text; 30m, 2h or 18:00 first: its time)
image - Show the image of an address (# = http(s) address; 2m first: its time)
queue - How many uploaded photos wait to be shown (# = clear: drop them)
weather - Show or change the weather stamp (# = on/off)
filter - Show or change the dates of the photos (# = from to, or off)
interval - Show or change the time between photos (# = 30m, 2h)
times - Show or change the times of the photo changes (# = 7:00 19:00, or off)
sleep - Show or change the sleep hours (# = 23 6, or off)
```
Actions of plugins (their buttons on the WebUI *Tools* page) are bot commands too, when their id is a valid Telegram command name.
A photo sent to the bot is displayed on the frame. Send it as a file to keep the original quality (Telegram compresses photos).

### Uploaded photos

Photos sent to the bot, uploaded on the WebUI *Home* page or with the [API](#api) wait in one queue:
* the first one is shown at once (when no uploaded photo is on the frame and none waits); the others come one after
  another at the photo changes, before the photos of the library; `/next` shows the next one now, `/queue` says how
  many wait and `/queue clear` drops them. Several photos sent at once (a Telegram album, several files) are shown one
  after another; the queue survives a restart
* each stays for the usual time of a photo change, or for the time at the start of its caption: `2h`, `30m`, `18:00`
  (as `/hold`); `/hold` and `/resume` work as for any photo
* `keep` in the caption also copies the photo into the `Uploads` subfolder of the [local folder](#local-source) (the
  folder itself without `local_subfolders`): it stays a photo of the library, shown again later like the others (it
  needs the local source on and a writable local folder)
* the rest of the caption is the caption of the [photo info](#photo-info-stamp) (and holds the
  [hot word](#configuration)), e.g. `2h keep Grandma's birthday`; the caption of a Telegram album is for all its photos

Out of the working hours an upload waits for the frame to wake, unless `allow_triggers` is on.

The photos of `current` and `original` come with their caption (the caption, the date and the place of the
[photo info](#photo-info-stamp), the source, e.g. _Google Drive_ or _Uploaded by Bob_) and with buttons: *Previous*, *Next*, *Longer ×2* and *Original* (or *Current*). A button does
what its command does (also the log line of who did it) and answers with a short popup. `stats` sends one picture with the
charts of CPU usage, temperature, used memory and load of the last day (or `stats week`, `month`, `year`) with the latest
values below it; it needs `[Web interface]->show_stats` on. `log` sends the last 20 lines of the log of the day (`log 50`
for more, as much as fits in one Telegram message).

The last five change the settings used most often (without an argument they show the current value):

| Command | What it changes |
|---|---|
| `/weather on`, `/weather off` | `[Weather]->show_weather` |
| `/filter 2019-01-01 2019-12-31`, `/filter 2019-01-01` (from that day on), `/filter off` (all photos) | `[Filtering]->photos_from`, `photos_to`; whole days, both included |
| `/interval 30m`, `/interval 2h`, `/interval 1h30m` | `[Display]->slide_interval`, at least 3 minutes |
| `/times 7:00 19:00`, `/times *:00` (every full hour), `/times off` | `[Display]->change_times`, see [Times of the photo changes](#times-of-the-photo-changes) |
| `/sleep 23 6`, `/sleep 22:30 6:15`, `/sleep off` (no sleep) | `[Display]->start_times` and `stop_times` of **every day** of the week; it may start after midnight too (`/sleep 1 7`) |

They are checked and saved as in the WebUI. The interval, the times and the sleep are used within a minute, the weather and the
filter from the next photo change; send `/next` to see them now. They are
refused while the WebUI has unsaved changes of the settings.

### Problem Notifications

With `[Telegram bot]->notify_chat_id` (comma separated chat ids) the frame tells you when something goes wrong:

* a failed photo change (the error icon), with the reason: the last error of the update, e.g. a Google Drive error;
* a failed background photo indexing, e.g. a local folder that is not mounted;
* an unclean stop of the service (a power cut, a hang or a crash);
* a problem a plugin reports (e.g. a calendar that can't be read, an expired login), once it has lasted an hour (or
  at once, when the plugin says it doesn't end by itself), and when it ends. It is shown at once in the
  [diagnostics](#diagnostics) and in the *Problem* entity of [Home Assistant](#home-assistant).

A problem gets one message when it starts and one when it is resolved (the next photo is shown, the next indexing
works). The same problem again within an hour waits until the hour has passed. Nothing comes out of the working hours
(`start_times` / `stop_times`): what is still wrong at the wake-up (and what was resolved meanwhile) comes in one
message then. A message that can't be sent because the frame is offline is sent when it is back online.

The notifications use the bot's `token` but don't need the running bot (`use_telebot` may be off), and the chats don't
have to be in `chat_id`: they get the messages but can't control the frame. `epiframe test-telegram` shows the id of a
chat.

### More notifications

The `[Notifications]` section turns on more of them, each with its own setting (all off by default). They go to the
same Telegram chats and to the [webhook](#webhooks):

| Setting | Tells about |
|---|---|
| `notify_offline` | The internet connection was down for more than 10 minutes, e.g. *offline 14:02-14:40 (38 minutes)*; sent when it is back. |
| `notify_disk` | Less than 1 GiB **and** less than 10% of the disk with the frame's data is free, and when there is space again. |
| `notify_temperature` | The Raspberry Pi has been at 80°C (176°F) or more for 10 minutes, and when it is below 75°C (167°F) again. |
| `notify_version` | A new ePiframe version, once (needs [`check_new_version`](#new-version-notice)). |
| `notify_digest` | A daily summary at the set time, e.g. `20:00`: the photos shown since the last one, the next photo, the size of the library, the free disk space, the temperature and the problems. Empty: none. |

Nothing comes out of the working hours here too: it waits for the wake-up, also the summary. The disk and the temperature
are in the *Problem* entity of [Home Assistant](#home-assistant) too while their notifications are on.

### Webhooks

With `[Notifications]->webhook_url` every notification is also sent to that address as a `POST` request with JSON, e.g. to
Home Assistant, Node-RED or your own script. Telegram is not needed for it. `epiframe test-webhook` sends a test
(`event`: `test`) and shows the answer.

```json
{
  "id": "0c6b7f0e6f1c4c8d9a3f0d4f5a8e2b71",
  "event": "disk",
  "state": "problem",
  "message": "the disk is almost full: 0.8 GiB free of 14.4 GiB",
  "detail": "0.8 GiB free of 14.4 GiB",
  "frame": "epiframe",
  "time": "2026-12-20T14:40:00+01:00",
  "version": "v2.5.0"
}
```

* `event` - `photo_change`, `indexing`, `unclean_stop`, `plugin` (`detail`: the name of the plugin), `offline`
  (`detail`: how many minutes), `disk`, `temperature`, `new_version` (`detail`: the version), `updated` (`detail`: the
  new version), `update_not_done`, `update_failed` (`detail`: the failed version; see [Update](#update)), `daily_summary` and, with
  `webhook_photo=1`, `photo_shown` (after every photo change of the display; not sent to Telegram). It is in the
  `X-ePiframe-Event` header too
* `state` - `problem`, `resolved` (it works again) or `info`
* `time` - when it happened; a problem: when it started
* `id` - different for every notification, the same when it is sent again

The same rules as for Telegram apply: one notification when a problem starts and one when it ends, and nothing out of the
working hours. An answer 2xx means received. When there is no answer (or 5xx, 408, 429) the frame tries again every
minute; other answers (a wrong address) are only logged. Redirects are not followed.

With `webhook_secret` set the requests are signed: the `X-ePiframe-Signature` header is `sha256=` and the HMAC-SHA256 of
the body with the secret (as the webhooks of GitHub). A receiver in Python checks it so:

```python
expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
valid = hmac.compare_digest(expected, request.headers["X-ePiframe-Signature"])
```

A webhook of Home Assistant (`webhook_url=http://homeassistant.local:8123/api/webhook/<a long random id>`):

```yaml
triggers:
  - trigger: webhook
    webhook_id: <a long random id>
    allowed_methods: [POST]
    local_only: true
conditions: "{{ trigger.json.state == 'problem' }}"
actions:
  - action: notify.notify
    data:
      title: "{{ trigger.json.frame }}"
      message: "{{ trigger.json.message }}"
```

The address often is a secret itself (whoever knows it can use it), so the log, the support bundle and the REST API never
show it. Home Assistant doesn't check the signature: use a long random id.

**_NOTE_** - `epiframe check-config` checks the bot token and the connection to Telegram; `epiframe test-telegram` also shows the chat ids. Stop the ePiframe service before the test when the bot is already enabled: Telegram allows only one connection per bot.

**_❗ IMPORTANT ❗_** - All bots are public and anybody can find them, so only the chats listed in `[Telegram bot]->chat_id` can control the frame. With an empty list nobody can (the bot only answers with the chat id); this is a change from ePiframe 1.x, where an empty list allowed everybody.

## Web User Interface

<picture>
	<source media="(prefers-color-scheme: dark)" srcset="docs/assets/web-dark.webp">
	<img align="right" src="docs/assets/web-light.webp" width="400" alt="ePiframe WebUI: home, logs, stats, settings, tools, plugins and API pages">
</picture>

ePiframe has a web interface ([Flask](https://flask.palletsprojects.com/) + [htmx](https://htmx.org/)), which runs in the ePiframe service:

* **Home** - the current photo (original and as displayed), upload photos to show them (several at once, with the
  options of the [queue](#uploaded-photos): how long, a caption, keep in the library), *Show Previous Photo*, *Show Next Photo*
* **Logs** - the log, following new lines, download
* **Stats** - charts of the load, CPU, memory, temperature and disk use (24 hours to a year)
* **Settings** - every option with its help text, grouped like `config.cfg`; save, discard, reset to defaults, [backup and restore](#backup-and-restore), the [setup step by step](#setup-in-the-browser)
* **Tools** - next photo, show it longer, [clean an e-Paper display](#e-paper-care), plugin actions, restart the service, reboot, power off (the buttons of the user's [level](#webui-users)); a new release with its notes and *Update Now* for admins
* **Diagnostics** - checks of the display, the photo sources, the network, the power supply and the service, with a hint for every problem, and the support bundle download (see [Diagnostics](#diagnostics))
* **Plugins** - the plugins' settings and execution order, and their own pages
* **API** - the REST API documentation (see [API](#api))
* The status bar shows the state of the frame, the next photo change, the system values and a [new ePiframe version](#new-version-notice); light and dark theme (`[Web interface]->dark_theme`)

To configure:
* Enable `[Web interface]->use_web=1` (the installer does it when you choose the [setup in the browser](#setup-in-the-browser))
* Set the address in `[Web interface]->web_host` (`0.0.0.0` for all addresses of the frame) and the port in `[Web interface]->web_port` (80 by default: the service may use ports below 1024). Sometimes the port needs to be [open in the firewall](https://pimylifeup.com/raspberry-pi-ufw/).
* Optionally turn [HTTPS](#https) on (`web_https`)
* [Restart](#service-control) the ePiframe service, then open *http://[address of the frame]:[port]/* in a browser

**_NOTE_** - `epiframe test-web` checks the address and the port (valid, free, allowed), offers to save them and enable the WebUI, and then serves the real WebUI until Ctrl+C - to troubleshoot the address, the port and the connectivity before the service runs it. Stop the ePiframe service first when the WebUI is already enabled (the port is taken by it). Outside the service a port below 1024 needs root.

### WebUI Users

The WebUI can be protected with user names and passwords: create users (one or more) on the *Users* page, with `epiframe users` in a terminal, or the first one in the [setup](#setup-in-the-browser).

**_NOTE_** - With at least one user the WebUI asks to log in, and the API needs a key. Deleting all users opens both for everyone again.

Every user has a level, the same in the WebUI and for the user's [API key](#api):

| Level | May |
|---|---|
| `viewer` | look: the home page with the photo and the status, the statistics, the API documentation |
| `control` | also change the photo and the display: next photo, show it longer, clean the display, upload a photo, display power, plugin actions (the *Tools* page) |
| `admin` | everything: settings, plugins, logs, diagnostics, the Google Drive setup, restart, reboot, power off and the update |

The first user is an admin, for the others you pick the level (it can be changed later); users of older versions are
admins. For a wall tablet or Home Assistant add a user of its own with a lower
level (e.g. `kitchen` as `viewer`) and use its API key, so that key can't change the settings or reboot the frame.
Pages and menu entries the level doesn't allow are hidden; opening them answers `403 Forbidden`.

An admin manages all users on the *Users* page: adds and deletes them, sets levels and new passwords, makes and revokes
[API keys](#api). Other users have *Account* there instead: their own password and API key. One admin always stays; a
forgotten password of the only admin: delete the user with `epiframe users` and add it again.

The log says who changed what: each command (also from the Telegram bot), uploaded photo, saved settings, display
calibration, change of the plugin order, Google Drive setup step, login and failed login is logged with the user,
e.g. `WebUI user 'alice' (192.168.1.20): command next`, `API key of 'kitchen' (192.168.1.30): display power 0` or
`Telegram chat 12345 (Bob): photo uploaded`. Reading the photo or the status is not logged.

Another website can't use your browser to change the frame (next photo, reboot, settings...): the WebUI refuses
changes coming from other sites and its forms carry a token of your session ([details](docs/API.md#cross-site-requests)).

### API

The frame can be controlled with a REST API (current photo, next photo, status, log, statistics, diagnostics, settings, display power, photo upload, plugin endpoints, ...). Every user can have an API key, with the level of the user; without users the API is open.

Make the key on the *Users* (*Account*) page of the WebUI or with `epiframe users`. It is shown **once**: the frame keeps
only its hash. A new key replaces the one before, *Revoke* leaves the user without a key, and the page shows when the key
was used last (to about an hour). Keys made before ePiframe 2.5 keep working, but can't be shown any more. After going
back to an older ePiframe the logins and levels work, but the keys don't: take the ones `epiframe users` shows there
(*Show user API key*, it starts with `sha256$`). After the next update the first keys work again.

* *API* in the WebUI (`/api-docs`) - the documentation, with requests that can be tried with your login
* `/api-docs/public` - the same documentation without logging in
* `/api/openapi.json` - the [OpenAPI](https://www.openapis.org/) document, e.g. for client generators

[ePiframe API](docs/API.md) describes the authentication and has examples.

### HTTPS

Over plain HTTP the password, the session and the API keys go through the network as they are. In a home network
behind a router that is usually acceptable; with `[Web interface]->web_https=1` (from ePiframe 2.5, a service restart)
the WebUI and the REST API are encrypted:

* The WebUI is on `https://<frame>/` (`web_https_port`, default `443`). `web_port` (`80`) then only redirects there
  (`307`, temporary: also the REST API, so scripts and Home Assistant should use `https://` straight away)
* Without a certificate of your own the frame makes a **self-signed** one (`misc/web-certificate.pem`, DEB:
  `/var/lib/epiframe/web-certificate.pem`; the key next to it, readable only by the service user). It is for the
  name of the frame, `<name>.local`, `localhost` and its addresses, valid for 825 days and made again 30 days
  before it ends (or when it is deleted, at the next start of the service)
* The browser warns about a self-signed certificate once: before accepting it, compare its **SHA-256 fingerprint**
  (in the browser: the lock or the warning page, *Certificate*, *Details*) with the one of the *WebUI certificate*
  check on the *Diagnostics* page or of `epiframe doctor` (the [welcome screen](#setup-in-the-browser) of a new frame
  shows its start). The same fingerprint: nobody stands between you and the frame
* **A certificate of your own**, e.g. from Let's Encrypt for your own domain (a DNS challenge works without opening
  the frame to the internet) or from the CA of your network: `web_certificate` (the PEM chain) and
  `web_certificate_key` (its key without a password), both readable by the user of the service. A renewed
  certificate is used after a service restart. One that can't be used (wrong path, no rights, not the key of the
  certificate) is logged and the self-signed one is used instead, so the WebUI stays reachable; *Diagnostics* warns
  30 days before it ends
* The cookies of the login are sent only over HTTPS then. TLS 1.2 or newer
* `epiframe test-web` still serves plain HTTP (it tests the address and the port)

**_NOTE_** - There is no HSTS and the redirect is temporary (not cached): the browser doesn't insist on HTTPS, so
turning it off again (`web_https=0`) works. Bookmarks with `http://` keep working through the redirect.

### Remote access

The WebUI is made for the home network. **Don't forward a port of the router to the frame**: the WebUI, the REST API and
the login were not made to face the internet. For access from outside use one of these:

* **[Tailscale](https://tailscale.com/)** (the simplest): install it on the frame (`curl -fsSL
  https://tailscale.com/install.sh | sh`, then `sudo tailscale up`) and on the phone or laptop; the frame is then on
  `http://<frame>.<your tailnet>.ts.net/` from anywhere, encrypted by Tailscale. `sudo tailscale cert` makes a
  certificate for that name for `web_certificate` / `web_certificate_key` (copy them where the service user can read
  them; renew every 90 days), so no browser warning either
* **[WireGuard](https://www.wireguard.com/)** on the router (many routers, e.g. FRITZ!Box, OpenWrt, UniFi, have it)
  or on another always-on machine: the phone connects to the home network and opens the frame as at home
* **Your own domain** with a reverse proxy at home (e.g. Caddy or nginx with Let's Encrypt) that asks for its own
  login, e.g. Cloudflare Tunnel with Cloudflare Access, if you need a public address. Keep the WebUI users on
  ([WebUI Users](#webui-users)) as the second lock
* **Home Assistant** already reachable from outside (Nabu Casa, its own VPN): the frame entities and buttons work
  there through [MQTT](#home-assistant), without exposing the WebUI

On the go the [Telegram bot](#telegram-bot) works without any of these.

## Home Assistant

The frame can show itself in [Home Assistant](https://www.home-assistant.io/) through an MQTT broker: its state and
buttons for its commands, ready for dashboards and automations ("next photo when the door opens"). There is nothing
to write in YAML.

* Home Assistant needs the [MQTT integration](https://www.home-assistant.io/integrations/mqtt/) with a broker, e.g.
  the *Mosquitto broker* add-on. Create a user for the frame (for the add-on: a Home Assistant user, or a login in
  the configuration of the add-on)
* Fill in `[Home Assistant]->mqtt_host`, `mqtt_user` and `mqtt_password` and enable `[Home Assistant]->use_mqtt=1`.
  Changes of this section are used within a minute, no restart is needed
* The log of the frame says `Home Assistant: connected to ...` (or what is wrong, e.g. a refused login) and the frame
  appears in *Settings → Devices & services → MQTT* as a device named `mqtt_name`
* The WebUI menu links to Home Assistant at `[Home Assistant]->home_assistant_url` (default
  `http://homeassistant.local:8123`; empty: no link)
* If a `.local` name stops working (the log says `Home Assistant: can't find homeassistant.local, ...`), use the IP
  address of the broker in `mqtt_host` (reserve it in the DHCP settings of the router), and the same for
  `home_assistant_url`

| Entity | What it is |
|---|---|
| State, Next photo, Photo changed, Photos | `Idle` or `Busy`, the time of the next and of the last photo change, the number of photos in the library |
| CPU temperature, Used memory, Load, Wi-Fi signal | Read once a minute; the load is the 1-minute load average, the Wi-Fi signal in dBm (*unknown* without Wi-Fi) |
| Internet | On while the internet connection check of the frame works (checked every minute); the frame stays in Home Assistant while only the internet is down |
| Problem | On while the photo change or the background indexing fails or a plugin reports a problem; its attributes say what failed and why. Off again after the next good one |
| Software | An update entity: *Update available* when the daily check (`check_new_version`) finds a new release, with a link to its notes. With `mqtt_level=admin` its *Install* starts the [update](#update-from-the-webui-the-bot-or-home-assistant) and it shows *in progress* until the frame tells the result |
| Full panel refreshes, Partial panel refreshes | Only for an e-Paper display, see [e-Paper care](#e-paper-care) |
| Next Photo, Previous Photo, Show Longer ×2 | Buttons (`mqtt_level=control`); also the actions of the plugins |
| Hold Photo | A switch: on = the photo stays until it is switched off, see [Hold the photo](#hold-the-photo) (`control`) |
| Message | A text: what is set is shown on the frame for `message_minutes` (`30m Dinner is ready`: for 30 minutes), see [Message on the frame](#message-on-the-frame) (`control`) |
| Clean Display | A button, only for an e-Paper display (`control`) |
| Display | A switch, only for an HDMI display (`control`) |
| Restart Service, Reboot, Power Off, Clear and Power Off | Buttons (`mqtt_level=admin`); the last one only for an e-Paper display |
| Interval | Minutes between the photos, `[Display]->slide_interval` (`admin`) |
| Photo | The displayed photo, only with `mqtt_photo=1` |
| Sensors of the plugins | What the enabled plugins offer (2.7), e.g. the outdoor PM2.5 of the *Weather* plugin; read once a minute, at every `mqtt_level`. Disabling a plugin removes its sensors |

Internet, Problem and Software suit automations and notifications, e.g. a trigger on *Problem* turned on for 10 minutes,
or the state *on* of *Software* (any update entity of Home Assistant). With `mqtt_level=viewer` there are only the sensors.
After `use_mqtt=0` the frame disappears from Home Assistant.

All the entities of the frame are *unavailable* in Home Assistant when the frame is gone: the frame leaves the broker a
last will (`offline`), which the broker sends by itself about 90 seconds after the frame stopped answering (a power
cut, no Wi-Fi, a hang); a stopped service sends it at once. A notification when the frame goes offline, and when it is
back (an automation in Home Assistant; the entity id may differ, see the device of the frame):

```yaml
alias: ePiframe offline
triggers:
  - trigger: state
    entity_id: sensor.epiframe_state
    to: unavailable
    for: "00:03:00"  # not for a restart of the service or an update
    id: offline
  - trigger: state
    entity_id: sensor.epiframe_state
    from: unavailable
    id: back
conditions:  # "back" only after the "offline" message
  - condition: template
    value_template: >-
      {{ trigger.id == "offline"
         or now() - trigger.from_state.last_changed > timedelta(minutes=3) }}
actions:
  - action: notify.notify
    data:
      message: >-
        {{ "ePiframe is offline" if trigger.id == "offline" else "ePiframe is back" }}
```

**_❗ IMPORTANT ❗_** - Everybody who may use the broker can do with the frame what `mqtt_level` allows and, with
`mqtt_photo=1`, see the displayed photo (the broker keeps the last one). Use a broker with logins, and TLS
(`mqtt_tls=1`, the certificate of the broker must be trusted by the system) outside your home network. The commands
are logged as `Home Assistant (MQTT)`.

Without an MQTT broker Home Assistant can use the REST API of the frame: a ready configuration to copy, also with
showing a camera picture on the frame, is in [ePiframe API](docs/API.md#home-assistant).

## Buttons on the Frame

Up to four push buttons can control the frame: the buttons A to D of a Pimoroni Inky Impression, or any button wired
between a GPIO pin and a ground pin of the Raspberry Pi (no resistor is needed). Enable `[Buttons]->use_buttons=1`
and choose what each button does. Changes of this section are used within a minute, no restart is needed.

| Entry | Default | What it is |
|---|---|---|
| `button_a`, `button_a_pin` | `next`, `5` | Shows the next photo |
| `button_b`, `button_b_pin` | `longer 2`, `6` | Shows the current photo 2 times longer |
| `button_c`, `button_c_pin` | empty (not used), `16` | |
| `button_d`, `button_d_pin` | empty (not used), `24` | |

* A button runs a command of the [Telegram bot](#telegram-bot) that changes something, with its argument: `next`,
  `previous`, `longer 2`, `hold toggle` ([keeps the photo](#hold-the-photo) and lets it go again), `display toggle` (turns an HDMI
  display on and off), `interval 30m`, `weather off`, `restart`,
  `reboot`, `poweroff`, or an action of a plugin (its id). The bot itself doesn't have to be on
* `restart`, `reboot`, `poweroff` and `storage` need the button held for 3 seconds, so nobody does it by accident
* The pins are BCM numbers (GPIO 5 is pin 29 of the header, the ground is next to it on pin 30)
* The log has a line for every button when they are turned on (also when one can't work, e.g. an unknown command), and
  for every press: `Button A (GPIO 5): command next`. While the frame changes the photo, `next` is refused

### Which pins

The buttons work with every display, but a button can't use a pin of the display. ePiframe refuses such a pin when the
settings are saved:

| Display | Pins it uses (BCM) | Default pins of the buttons |
|---|---|---|
| Waveshare e-Paper | 7-11, 17, 18, 24, 25 | A, B and C are free; **D (24) collides**: choose another pin, e.g. 23 |
| Pimoroni Inky | 2, 3, 7-11, 17, 22, 27 | All free; they are the buttons of the Inky Impression 4", 5.7" and 7.3" |
| Pimoroni Inky Impression 13.3" | 2, 3, 7-11, 16, 17, 22, 26, 27 | **C (16) collides**: its button C is on 25 |
| HDMI | none | All free |

**Free with every display: 5, 6, 19, 20, 21 and 23.** ePiframe doesn't know about other boards on the Raspberry Pi
(e.g. a sound card often uses 18-21): check their pins yourself.

## e-Paper Care

An e-Paper panel keeps faint traces of older photos (ghosting), and a photo left on it for months may stay visible.
ePiframe has three things for it. They don't apply to an HDMI display.

* **Cleaning** - the panel shows black, white and then the same photo again. It takes three refreshes: some seconds on
  a black and white panel, up to two minutes on a color one. Start it with *Clean Display* on the *Tools* page, `/clean`
  in the Telegram bot, `clean` on a [button](#buttons-on-the-frame) or in Home Assistant. With
  `[Display]->nightly_cleaning=1` it runs every night at `nightly_cleaning_time` (default 03:00), also out of the
  working hours. The frame must be on then: a cleaning missed by more than an hour waits for the next night
* **Storage** - *Clear and Power Off* (`storage`, the `admin` [level](#webui-users)) leaves the panel white and then powers
  off the frame. Use it before you put the frame away for long. When the panel can't be cleared, the frame stays on and
  the log says why
* **Refresh counter** - the full and partial refreshes of the panel since ePiframe 2.3 was installed (makers give the life
  of a panel in refreshes) are in the [diagnostics](#diagnostics), in Home Assistant and in `epiframe panel`. After you
  replace the panel, start from zero with `epiframe panel --new`

## Plugins

ePiframe supports plugins that anybody can write: new photo sources, photo processing, API endpoints, buttons and pages in the WebUI, background threads. See [ePiframe_plugin](https://github.com/MikeGawi/ePiframe_plugin) for the documentation, a tutorial, examples and the list of available plugins.

To install a plugin from the list: *Plugins* → *Install* in the WebUI (admin); search the list and filter it by type,
external services, installed or not (plugins for a newer ePiframe: *Other versions*). It downloads the plugin from GitHub
into the plugins folder (*Update* gets its newest version and keeps its settings and data, *Remove* deletes its folder);
then the page restarts the ePiframe service by itself after 20 seconds (2.7; after a photo change that is running, the
page reloads when the service is back, the photo stays) and the plugin is set up on the *Plugins* page. *Later* stops
the countdown, e.g. to install several plugins and restart once: *Restart now* on the *Plugins* pages (they list the
changes waiting for it, also plugin folders copied or deleted by hand) restarts it then. Leaving the page stops the
countdown too. A plugin with a `requirements.txt` still needs its Python packages first (step 2 below: the page says
so, without a countdown). Plugins of other authors than
MikeGawi are marked: their code isn't checked by ePiframe and runs with the rights of the service. A plugin kept with
git (a `.git` folder) is left to git.

To install a plugin by hand:
1. Copy (or `git clone`) its folder into the plugins folder: `~/ePiframe/plugins` (DEB package: `/var/lib/epiframe/plugins`, as the `epiframe` user: `sudo -u epiframe git clone ...`). The folder name may contain letters, digits and `_` only.
2. If it has a `requirements.txt`, install its Python packages: `sudo ~/ePiframe/install.sh --plugins` (DEB package: `sudo dpkg-reconfigure epiframe`). Never use `sudo pip3 install`: ePiframe doesn't see the system Python packages.
3. [Restart](#service-control) the ePiframe service and set the plugin up on the *Plugins* page of the WebUI (or in its `config.cfg`).

**_NOTE_** - ePiframe 2.0 uses the Plugin API v2: plugins written for ePiframe 1.x must be updated (a plugin that can't be loaded is skipped with an error in the log, the frame keeps working).

**_NOTE_** - A plugin can need a newer ePiframe (e.g. 2.4 for the [tiles](#tiles)): the *ePiframe* column of the plugin
list says which. An older ePiframe doesn't load it and says why in the log and on the *Plugins* page: update ePiframe.

**_NOTE_** - Plugins that change the photo can overlap each other (e.g. a frame drawn over the information on the photo). Their execution order is kept in `plugins/order.cfg` and can be changed on the *Plugins* page of the WebUI (*Execution order*).

### Overlays

What plugins draw on the converted photo (e.g. a calendar or a clock) and the weather stamp are overlays: ePiframe
keeps the converted photo without them (`clean_` + `photo_convert_filename`) and puts them on a copy of it. A plugin
with a schedule gets new data at its times (e.g. every hour, at midnight, at sunset) and when its picture changed,
only the overlays are put on the photo again: about a second instead of a whole conversion, and the photo and the
time of the next photo change stay. The changes of all plugins are shown together and only within the working hours.
They wait until `[Display]->overlay_interval` minutes (15 by default; on e-Paper every refresh makes the panel flash)
have passed since the last refresh of the display; when the next photo change comes within 2 minutes, it shows them.
`overlay_interval=1` shows them almost at once (e.g. on HDMI). With `overlay_interval=0` the display is refreshed only
at the photo changes: they show the new data of the plugins.

On a black and white Waveshare panel with the partial refresh (see the status icons in [Service control](#service-control)) a small change
of the overlays gets a partial refresh: when the box around the changed pixels is at most
`[Display]->max_partial_area` percent of the panel (30 by default). On `epd7in5_V2` only that box flashes, other
panels refresh the whole frame without the flashing of a full refresh. A larger change, a color or 4-gray panel and
`max_partial_area=0` get the full refresh. The partial refreshes of the overlays count to
`[Display]->max_partial_refreshes` together with those of the status icons: then a full refresh clears the ghosting.
Panels whose partial refresh needs the full one to prepare it use it only without `fast_refresh` or with the status
icons on.

### Tiles

Plugins that support it, the [weather stamp](#weather-stamp) and the [photo info stamp](#photo-info-stamp) draw a
**tile** in a grid on the photo, like the widgets of a phone's home screen; the photo itself can also take only a part of
the grid, the tiles beside it ([The photo in a part of the display](#the-photo-in-a-part-of-the-display)). The grid has cells of `[Display]->tile_cell` pixels (empty: about a fifth of the longer side, e.g. 160 at
800x480: 5x3 cells), lies inside the [safe margins](#safe-margins) and is aligned to whole bytes of the panel. A tile is
`small` (1 cell), `wide` (2x1), `large` (2x2), `cells` (any rectangle of cells: the columns and the rows are chosen on
the *Tiles* page, e.g. 3x2) or a `strip` along an edge (a whole column or row): the photo is then fitted into the rest
of the display, e.g. a calendar beside the photo
([calendar_ePiframe](https://github.com/MikeGawi/calendar_ePiframe): the next events of Google Calendars). Each
plugin draws what fits the size it got and offers only the sizes it can draw; `cells` needs a plugin made for
ePiframe 2.6 (the calendar and Spotify plugins).

A plugin made for ePiframe 2.7 can offer several **kinds of tile**, e.g. the weather now in a small tile and the next
days in a strip, all from the data it gets once. Each kind is a row of its own on the *Tiles* page (*Plugin: Kind*). A
kind with settings (e.g. the text of an info tile) can be placed more than once: *Add a tile* gives one more row of it,
each tile with its own settings; a kind without settings has one tile.

Set them on *Plugins → Tiles* in the WebUI: the size and the place of each tile (or *no tile*); *Preview* shows the
current photo with the tiles of the form and the grid, *Save* checks that no two tiles share a cell and puts them on the
frame (a new or moved strip converts the photo again). The layout is kept in `tiles.cfg` in the plugins folder; a tile
of a plugin that is turned off stays there and comes back with it. An older ePiframe leaves out the tiles of the kinds
(it says so in the log) and keeps the others.

*Plugins → Preview* shows the photo with the plugins, the tiles and the stamps as other displays would show it, e.g.
before buying a panel or to check that a plugin reads well on a small one: the photo is converted as the frame converts
it, with the type, the size and the colors of each display chosen (the frame, one display of each kind by default, any
of the [displays](docs/DISPLAYS.md) and HDMI), on the photo of the frame or a sample photo, with all plugins or only
one (the other plugins and the stamps left out). The settings of the frame are not changed; the other displays get no
safe margins and the weather is a sample. The layout of the tiles stays as saved: a tile that doesn't fit the grid of a
smaller display is left out and listed under its image, as on such a frame. The images come one after another (a
conversion takes some seconds on a Raspberry Pi Zero); `epiframe preview` writes them into PNG files (see
[Command line](#command-line)).

The weather stamp becomes a tile with `[Weather]->position=4` (small: the icon above the temperature; wide: side by
side, both as big as the tile allows); `0`-`3` keep it in a corner as before. The photo info stamp becomes a tile the
same way, with `[Photo info]->info_position=4` (the date, the place and the caption one under another).

All tiles have one look, `[Display]->tile_theme`: `light` (a white card), `dark` (a black card) or `clear` (no card,
white text outlined in black, right on the photo); a tile can have its own theme on the *Tiles* page. The colors follow
the display: what stands out (today, a count) is red on a red or a color e-Paper, yellow on a yellow one, gray on a
4-gray one, and the tiles use only colors the display has (they are not dithered). Names of days and months (e.g. in a
calendar) are in `[General]->language`: `en`, `pl`, `de`, `fr`, `es`, `it`, `nl`, `pt` or `cs`.

### The photo in a part of the display

The photo can take only a part of the display, the rest free for tiles of any size (e.g. half photo, half calendar and
weather). Set it at the top of *Plugins → Tiles* in the WebUI (kept in `[Display]`):
* `photo_area`: `whole` (default, as before), `left`, `right`, `top` or `bottom` (a half, rounded to whole cells of the
  grid: with 5 columns the photo gets 3) or `cells`: the rectangle of `photo_area_cells` (first column, first row,
  columns, rows, from 1: `2,1,3,2` is three columns and two rows from the second column)
* `photo_area_color`: the rest of the display, `white` (default), `black` or `accent` (the third color of the display:
  red or yellow on such an e-Paper, a gray on a 4-gray one)

The photo is fitted into its area with all its settings (`background_color`, the
[two photos side by side](#two-photos-side-by-side) of a half); where the area reaches the edge of the grid it goes on to
the edge of the display. A strip takes its edge from the photo only where it touches the area. The photo info, the
weather stamp, the status icons, the message strip and the plugins' `postprocess_photo` (`PhotoFile.margins`) keep inside
the area as they keep inside the [safe margins](#safe-margins); tiles may lie on the photo or beside it. *Preview* shows
the area in green with the rest in its color; *Save* converts the photo again for its new place.

### Cadence of a Photo Source

A plugin that is a photo source (e.g. a star map, a web camera, pictures of an art museum) has a *Cadence* tab on its
*Plugins* page: when its pictures are shown.
- `with` (default): among the other photos, picked like them.
- `between`: one of its pictures after every `every_photos` other photos (e.g. `3`: every 4th picture is the star map).
- `instead`: only its pictures while it may be shown, no other photos (e.g. the night sky after sunset).

`cadence_from` and `cadence_to` set the hours when its pictures may be shown, in every mode (empty: at any time):
`HH:MM`, `sunrise` or `sunset`, also with a shift (`sunset+0:30`), one time for every day or 7 separated with commas
(Monday first, `-`: not that day), as the [working hours](#working-hours) of the frame. Outside its hours the source
shows nothing. Its pictures are picked at random (each once per its cycle); the date filter of the settings and
`sorting` are for the other photos, whose order goes on after a picture of the source. A source that has no pictures at
its turn gives it to the other photos. A plugin that draws a new picture every time (one photo that it makes fresh in
`fetch_photo`) gets it drawn at every turn. The settings are kept in `cadence_<plugin folder>.cfg` in the plugins folder.

## Update

**install.sh** - in the ePiframe folder:
```
sudo ./install.sh --update
```
It saves `config.cfg`, `misc/users.db` and `misc/secret.key` in `backup/<date>`, stops the service, checks out the latest release (an installation of a pre-release, e.g. `v2.0.0-alpha.4`, also takes newer pre-releases; one that follows a branch takes its newest commit), updates the system packages, the Python environment, the display libraries and the plugins' packages, and starts the service again. Before the new version runs, it also saves the settings and the databases (`frame.tar` in the same folder). `--branch REF` switches to another release tag or branch, e.g. `--branch master` for the newest development version.

**_NOTE_** - The update stops when files of the ePiframe code were changed (it would overwrite them): save them elsewhere and undo the changes. When the update fails after stopping the service, it shows how to continue.

### Update the DEB package

From ePiframe 2.5 on (an older package: install the new one by hand once, as in [Install the DEB package](#install-the-deb-package)):
```
sudo /opt/epiframe/install.sh --update
```
It downloads the package of the latest release for this device (a pre-release installed: also newer pre-releases;
`--branch v2.5.0`: that release) into `/var/cache/epiframe/packages`, checks it against the `SHA256SUMS` of the release
and keeps the installed one for going back. Then it stops the service, saves the settings and the databases in
`/var/backups/epiframe/<date>`, installs the package and starts the service again.

### Update from the WebUI, the bot or Home Assistant

From ePiframe 2.5 on a new release (found by the [daily check](#new-version-notice)) can be installed without a
terminal, by an admin:

* *Update Now* on the *Tools* page of the [WebUI](#web-user-interface) (users of the `admin` [level](#webui-users)),
  under the notes of the release; the page shows the log while it runs and reloads when the new version is up,
* `/update` of the [Telegram bot](#telegram-bot) (chats with the `admin` level),
* *Install* of the *Software* entity of [Home Assistant](#home-assistant) with `mqtt_level=admin`,
* `/api/action=update` of the [REST API](docs/API.md) with an `admin` key.

They all start the `epiframe-update` unit: it runs `install.sh --update --yes` as root, as in a terminal, always to the
newest release (nothing of the request is passed to it; the service user may only start the unit,
`/etc/sudoers.d/epiframe`). The output goes to `/var/log/epiframe-update.log`. The frame stops for a few minutes
(longer on a Pi Zero, which may build Python packages) and tells the result afterwards in its log and as a
[notification](#more-notifications) (webhook events `updated`, `update_not_done` or `update_failed`): a new version
that doesn't start or keep running goes back as below. Nothing is updated by itself: only an admin starts it.

**_NOTE_** - An installation from before 2.5 gets the unit with its next update in a terminal (`--update`, see above).

### When an update fails

The update watches the new version: the service must start and keep running for 90 seconds. When it doesn't (or a step
of the update fails, e.g. a Python package can't be installed), the update goes back by itself to the version before
it, with the settings and the databases of before the update (a newer version may have changed them so that the older
one can't read them; what changed meanwhile, e.g. a photo shown, is lost). The log of the update and of the service is
kept in `update.log` next to the saved files. At its next start ePiframe tells about it in its log and as a
[notification](#problem-notifications) (webhook event `update_failed`).

It can't go back when the version before had no checked package (a DEB release before 2.5 without `SHA256SUMS`): the
update asks first (`--yes`: it goes on), and a failed one shows how to continue, as before.

### Check a downloaded package

Every DEB package of a release (from 2.5 on) has its SHA-256 sum in the `SHA256SUMS` file of the release and an
attestation made by the GitHub workflow that built it. `install.sh --update` checks the sum itself; a package downloaded
by hand can be checked so (the second needs the [GitHub CLI](https://cli.github.com/) 2.49 or newer, e.g. on a PC):
```
sha256sum --check --ignore-missing SHA256SUMS
gh attestation verify epiframe_<version>_<architecture>.deb --repo MikeGawi/ePiframe
```
The attestation shows that the package was built from the ePiframe repository by its release workflow, not changed
afterwards.

**_NOTE_** - The configuration is backward compatible: an older `config.cfg` works with a newer ePiframe, new options get their default values.

### New version notice

The service asks GitHub once a day whether a newer ePiframe release is out (`[General]->check_new_version=1`, on by default) and follows the releases like `install.sh --update`: a frame that runs a pre-release (e.g. `v2.2.0-alpha.1`) is also told about newer pre-releases, the others only about releases. A new release is shown:

* on the *Tools* page of the WebUI, with the notes of the release (*What is new*), *Update Now* for admins (see [above](#update-from-the-webui-the-bot-or-home-assistant)), the update command for this installation (install.sh or the DEB package), a link to the release and one to the update steps in INSTALL.md on the documentation site,
* in the status bar of the WebUI (*Update: v2.5.0 available*, a link to the release notes) and in `/api/get_status` (`new_version`, `new_version_url`),
* by `epiframe status`, with how to update (install.sh or the DEB package) and the link to the update steps,
* by `epiframe doctor` and the *Diagnostics* page (the *Version* check asks GitHub itself, a warning with the update steps),
* once in the log of the service (`ePiframe v2.5.0 is available: ...`).

Nothing is installed by itself: update when it suits you, see above (also from the WebUI, the bot or Home Assistant). The check is one request to the GitHub API (no data about the frame is sent); a failed check (no internet) is tried again an hour later. With `check_new_version=0` ePiframe never asks GitHub and shows no notice.

## Backup and restore

One file with the whole frame, e.g. for a new SD card: *Settings* → *Full backup and restore* in the WebUI (admin), or
in the console:
```
epiframe backup                        # epiframe-backup-<time>.zip in the current folder
epiframe backup --logins --password    # with the logins, encrypted with a password
epiframe restore <file> --check        # what it would change
epiframe restore <file>
epiframe restore <file> --extract <new folder>   # only unpack it, to look into
```

| In the backup | |
|---|---|
| always | `config.cfg` (the saved settings); the list of the plugins and their settings; the order of the plugins; the tiles |
| *Also the logins* (`--logins`) | the WebUI users with their API keys, the Google Drive key, the logins of the plugins (e.g. Spotify) |
| never | the photos, the photo index, the statistics, the logs, the code and the other files of the plugins |

**_NOTE_** - **The settings hold your tokens and passwords** (the Telegram bot, OpenWeather, MQTT, the plugins), so they are in every backup, also one without the logins. Keep the file private or give it a password: then it is encrypted (AES-256), and nobody can restore it without the password, not even you.

**_NOTE_** - The WebUI gives the logins only when it has a [user](#webui-users): without one anyone in the network could download them. `epiframe backup --logins` works always.

Restoring first checks the file and shows what would change, nothing is changed before you confirm. Then:

* What the frame has now is saved, with the logins, in `misc/before-restore.zip` (DEB package: `/var/lib/epiframe/before-restore.zip`): `epiframe restore` with this file takes the last restore back.
* Settings that don't fit this frame (e.g. a folder that isn't here) get their default values; *Google Drive* is turned off when its key is neither in the backup nor on the frame. They are listed before you confirm.
* Plugins that aren't on the frame are installed from the [plugin catalog](#plugins). One that isn't there has to be copied by hand: its settings already wait in its folder. Plugins that aren't in the backup stay as they are.
* Without the logins in the backup the users, the Google Drive key and the logins of the frame stay.
* [Restart](#service-control) the service to load the plugins and their settings (the WebUI shows a button).

An encrypted backup is not a ZIP file with a password: no ZIP tool opens it. `--extract` unpacks any backup (it asks
for the password) into a new folder, only for its owner (mode `0700`), without restoring anything. The files there
aren't encrypted: delete the folder when done (`rm -r <folder>`). With the DEB package the files belong to the
`epiframe` user (read them with `sudo`).

A backup works with both installations (install.sh and the DEB package) and with a newer ePiframe.

### Move to a fresh installation

E.g. to start again from a clean folder, or on a new card (install.sh; for the DEB package the same with its own
paths):

1. `epiframe backup --logins --password` and copy the file off the frame too.
2. `sudo ./install.sh --uninstall` in the ePiframe folder, then move the folder aside (`mv ~/ePiframe ~/ePiframe.old`):
   the photos, the statistics and the logs aren't in a backup.
3. Download `install.sh` (of the same branch, if you install one with `--branch`) and run it; answer *yes* to the setup
   in the browser.
4. In the setup: create the first user (the users of the backup replace it), then *Restore a backup*: the file, its
   password, check the changes, confirm, *Restart now*. Log in with your old user.
5. Copy the photos back if they were in the ePiframe folder (`cp -a ~/ePiframe.old/photos/. ~/ePiframe/photos/`); the
   photo index is made again by itself. Plugins that aren't in the [catalog](#plugins): copy their folders too.
6. `epiframe doctor`; when all works, delete `~/ePiframe.old` and the backup file (it holds the logins). *Export settings* and *Import settings* on the *Settings* page are only for `config.cfg`.

## Uninstalling

**install.sh** - in the ePiframe folder:
```
sudo ./install.sh --uninstall
```
It stops and removes the service, the `epiframe` command, the sudoers rule and the [Wi-Fi power saving](#wi-fi-power-saving) and [hardware watchdog](#hardware-watchdog) settings. The ePiframe folder (configuration, photos, Python environment), uv and the system packages stay: delete the folder if you don't need it.

**DEB package** - `sudo apt remove epiframe` keeps the configuration and the data (`/etc/epiframe`, `/var/lib/epiframe`); `sudo apt purge epiframe` removes them too.

**_NOTE_** - An HDMI screen keeps showing the last photo (the image viewer stays): reboot, or stop it with `sudo pkill fbi`.

## Configuration

* ePiframe is configured in one file, `config.cfg` (`~/ePiframe/config.cfg`, DEB package: `/etc/epiframe/config.cfg`), with a description of every option ([the defaults](src/epiframe/config/config.default)). The same options with the same help are on the *Settings* pages of the WebUI.
* Most settings are read for each photo change; the options that need a service restart (e.g. the WebUI, the Telegram bot) say so.
* Switches take `1` (on) or `0` (off); `on`/`off`, `yes`/`no` and `true`/`false` are understood too (any case) and saved as `1`/`0`.
* **__ALWAYS__** check the configuration with `epiframe check-config`.

**_NOTE_** - The interval multiplication option can prolong the display time of a photo: put the *hot word* and a number (e.g. `Frame 3`, `[Display]->interval_mult_hotword`) in the photo comment (Google Drive: the file description). The comment can be added with ImageMagick: `convert <photo> -set comment "Frame 3" <photo>`, and checked with `convert <photo> -format "%c" info:`.

### Display

Initially ePiframe was meant to be used with Waveshare e-Paper SPI displays, but now it supports Pimoroni Inky e-Paper displays and any HDMI (there are also e-Paper HDMI displays) or Composite screen.

The easiest way for an e-Paper display: *Settings → Display → Choose the display* in the WebUI. One choice from the [supported displays](docs/DISPLAYS.md) sets the maker, the module, the color schema and the size together. *Save and show the test pattern* then shows on the frame a line along the edges, the name of the display and a bar of every color; *Done* shows the photo again (the next photo change does it too). The same pattern comes from `epiframe prepare --pattern` (it becomes the converted photo; show it with `epiframe test-display`). `epiframe doctor` and the *Diagnostics* page warn when the size or the colors don't fit the display module.

The settings by hand:

#### Waveshare

* Set `display_type` to SPI and the screen width and height (`[Image]->image_width`, `image_height`)
* Set `epaper_type` to Waveshare and the color schema (`epaper_color`), e.g. BW, 7 colors, BW+Yellow, etc.
* Set the Waveshare display module (`display`) from the [Waveshare library](https://github.com/waveshareteam/e-Paper), e.g. epd7in5_V2, epd5in65f, epd5in83bc, etc.
* Waveshare panels whose driver has the 4-gray mode (e.g. `epd7in5_V2` sold after 2023-10-24, `epd4in2_V2`, `epd2in9_V3`, `epd5in83_V2`) can show photos in black, white and two grays: set `epaper_color` to `4 grays` (the photo is dithered to four grays with the `convert_option` preset). The fast refresh and the partial refresh are not used in this mode: the status icons come with the next photo only.
* Test it with `epiframe test-display`

#### Pimoroni

* Set `display_type` to SPI and the screen width and height
* Set `epaper_type` to Pimoroni and the color schema (`epaper_color`), e.g. BW, 7 colors, BW+Yellow, etc.
* Set the Pimoroni display module (`display`) from the [Pimoroni library](https://github.com/pimoroni/inky), e.g. phat, what, inky_uc8159, inky_ssd1683, etc.
* Test it with `epiframe test-display`

#### HDMI

* Set `display_type` to HDMI and the screen width and height
* Set up if the photo should be converted to grayscale and/or limit the color palette with the colors number setting
* The photo is shown with the [FBI framebuffer imageviewer](https://github.com/kraxel/fbida) on a virtual terminal (`tty`, 1 by default); it works with the desktop and the Lite (console) system. Check it manually with `sudo fbi -vt <virtual terminal> -a <photo>` (Escape leaves the viewer) and set the working virtual terminal number in `tty`
* `control_display_power` switches the screen off in the off hours
* Test it with `epiframe test-display`

### Times of the photo changes

By default the photo changes `slide_interval` seconds after the last change (`[Display]` section). `change_times` changes it at fixed times instead, e.g. one new photo every morning, which suits an e-Paper display:

| `change_times` | The photo changes |
|---|---|
| `7:00` | Once a day |
| `7:00,12:00,19:00` | Three times a day |
| `*:00` | Every full hour (`*:00,*:30`: every half an hour) |
| *(empty)* | Every `slide_interval` |

Times out of the [working hours](#working-hours) are skipped; there must be at least 3 minutes between two times. A photo [shown longer](#configuration) stays for that many of the times. A change missed because the frame was off is made after its start, a failed one is tried again after `slide_interval`. *Next Photo* doesn't move the fixed times.

### Hold the photo

*Hold Photo* keeps the current photo on the display: until *Resume*, or for a time. It is on the *Tools* page of the WebUI, in the Telegram bot (`/hold`, `/hold 2h`, `/hold 3d`, `/hold 18:00`, `/hold tomorrow`, `/resume`), in the API, a switch in [Home Assistant](#home-assistant) and can be put on a [button](#buttons-on-the-frame) (`button_c=hold toggle`).

* No scheduled photo change happens meanwhile (also no e-Paper refresh, e.g. during holidays). *Next Photo* still works: the new photo is then on hold instead
* A restart or a power cut doesn't end the hold. The working hours and the nightly cleaning work as usual
* After the hold a photo whose time has passed changes right away, with `change_times` at the next of the times
* *Next update* in the status bar says *on hold*

### Order of the photos

The `[Filtering]` section chooses which photos are shown and in which order: random (`randomize`, every photo once per
cycle, never the same one twice in a row) or by the time taken (`sorting`). Two more rules work on top of it:

* **New photos first** (`new_photos_first=1`, on by default): a photo added to a source after its first scan and
  taken in the last 30 days (the time in its EXIF, else the time of its file) is shown before the others, the first
  found first, in both orders. It doesn't move the order: then the photos go on where they were. Copying an old
  folder in brings no new photos (their EXIF time is old); local photos count once the background indexing has read
  their EXIF. With the prefetch queue (see [Without the Internet](#without-the-internet)) a new photo comes after
  the photos already queued
* **No series** (`no_series_minutes=10`, random order only): photos taken a few minutes apart (a burst, ten shots of
  the same view) don't follow each other: a photo taken less than that many minutes from the one before it is drawn
  again (a few times). Photos without the time taken in their EXIF are not compared; `0` turns it off

*Previous Photo* shows the photo shown before the current one; each time one further back, up to the last 20 shown
photos. It is on the *Tools* page of the WebUI, in the Telegram bot (`/previous`, a button under `/current`), in the
API (`action=previous`), a button in [Home Assistant](#home-assistant) and can be put on a
[button](#buttons-on-the-frame). The file comes from the cache of the shown photos when it is there, else it is
fetched again; photos removed from their source are passed over. It doesn't change the order or the random cycle:
the next photo change goes on as before, and *Previous Photo* after it starts from the end again.

### Two photos side by side

With `[Image]->photo_pairs=1` a portrait photo on a horizontal frame gets a second portrait photo next to it instead
of a wide background (on a vertical frame: two landscape photos one above the other), with a narrow gap between them.

* Each photo fills its half as a single photo fills the display: `background_color` (white, black, crop, a blurred
  copy of the photo, auto) and `background_blur` apply to each half
* `pair_gap` is the gap between them: `auto` (the color of `background_color`; white with crop, photo and auto),
  `white`, `black` or `none` (the photos touch)
* The second photo is the next one of the same shape: in the order of the settings, in the random order one not shown
  in this cycle yet; with the [prefetch queue](#without-the-internet) the first fitting photo of the queue. Both count
  as shown; the order then goes on after the first one
* A photo is paired once its size is known (Google Drive at once, local photos after the background indexing read
  them); without a second photo, or when they can't be joined, it is shown alone as before
* Each photo gets its own photo info stamp, in the chosen corner of its half (a photo without info gets none); next
  to the weather stamp the stamp is shortened so it doesn't run into it. The photo info tile and the caption of the
  bot show both photos in each line, the first one first (`14 July 2024 | 2 May 2023`, `–` for a photo without it,
  the same text once)
* The [hot word](#configuration) gives the longer time of the two. *Original* in the WebUI and the bot shows the
  pair; plugins get it as one photo; *Previous Photo* shows the first one alone

### Message on the frame

A message or a picture can be shown on the frame for a time instead of the photo: "Dinner is ready", "Dentist at
18:00", or who rings at the door. The scheduled photo changes wait meanwhile; then the same photo comes back (with
fresh tiles), or the next one when its time has passed.

* **A message:** *Show Message* on the *Tools* page of the WebUI, `/message Dinner is ready` in the Telegram bot
  (`/message 30m ...`, `/message 2h ...`, `/message 18:00 ...`: for that time, as for `/hold`), `show_message` in the
  [API](#api) (also with the layout), the *Message* text in [Home Assistant](#home-assistant). Up to 200 characters
  with the letters of all European languages; emoji and symbols are left out. `[Display]->message_layout`: `screen`
  (big text on the whole display without the tiles, default) or `strip` (a strip at the bottom of the photo,
  `[Display]->message_strip_rows` rows of the grid of tiles high (1); the tiles above it stay), in the look of the tiles
  (`tile_theme`). It stays for `[Display]->message_minutes` (60) when no time is given.
* **An image from an address:** `/image http://...` in the bot (`/image 2m http://...`: for 2 minutes), `show_image` in
  the API: a JPEG, PNG, GIF, WebP or BMP image of an `http` or `https` address (at most 10 MB, downloaded within 15
  seconds) converted like a photo (with the tiles and the weather), for `[Display]->image_minutes` (5) when no time is
  given. E.g. a doorbell camera
  snapshot from Home Assistant: see [ePiframe API](docs/API.md#home-assistant).
* `/resume` (*Resume*, the *Hold Photo* switch off) or `/next` ends it earlier. *Next update* in the status bar says
  e.g. *Message until 18:00*. A restart of the service goes on with it.
* Out of the [working hours](#working-hours) it is shown only with `allow_triggers=1`, otherwise it is refused.
* On e-Paper each message is a refresh of the panel; a message in a strip often goes away with a partial refresh
  (see [Overlays](#overlays)).
* The address of an image may be in the home network (e.g. Home Assistant): only users and keys with the `control`
  level can ask for it.

### Working hours

The photo changes only within the working hours of the day: from `start_times` to `stop_times` (`[Display]` section), one value for each day from Monday to Sunday. Out of them an e-Paper display keeps its photo and an HDMI screen goes off (`control_display_power`). `allow_triggers` decides whether *Next Photo* and the other requests work then.

| Value | Example |
|---|---|
| `H:MM` | `5:30`; a stop earlier than the start is on the next day: from `18:00` to `1:00` |
| `sunrise`, `sunset` | Follow the sun, also with a shift: `sunrise+0:30`, `sunset-1:00`. They need the coordinates of the frame: `lat` and `lon` in the `[Weather]` section (the weather stamp may be off). They are calculated on the frame, to a few minutes, for its time zone |
| `-` | As a start: a day off. As a stop: the frame works until the next start (or until midnight before a day off) |

E.g. from the sunrise until two hours after the sunset, on the weekend from 9:00:

```
start_times=sunrise,sunrise,sunrise,sunrise,sunrise,9:00,9:00
stop_times=sunset+2:00,sunset+2:00,sunset+2:00,sunset+2:00,sunset+2:00,sunset+2:00,sunset+2:00
```

When the sun moves the stop before the start (from `7:00` to `sunrise` in the summer), the frame doesn't work that day. *Next update* in the status bar of the WebUI and `epiframe status` show the next change.

### Safe margins

A frame's mount (passe-partout) often hides a few pixels at the edges of the display. The safe margins (`[Display]->safe_margin_left`, `safe_margin_top`, `safe_margin_right`, `safe_margin_bottom`, in pixels, as you look at the frame, `0` by default) keep the weather stamp, the status icons and the plugins that support them away from the hidden edges. With `safe_margin_image=1` the photos are fitted inside the safe area too (the hidden edges get the background color); by default they fill the whole display.

To find the margins, open *Settings → Display → Calibrate display margins* in the WebUI: *Save and show on the frame* saves the margins and shows a border around the safe area instead of the photo; change them until all four lines are visible, then *Done* shows the photo again (the next photo change does it too). The same pattern comes from `epiframe prepare --calibrate` (it becomes the converted photo; show it with `epiframe test-display`).

Plugins get the margins (with a [photo area](#the-photo-in-a-part-of-the-display): the edges outside it too) in
`PhotoFile.margins` (see the [plugin documentation](https://github.com/MikeGawi/ePiframe_plugin/blob/master/docs/SETUP.md)).

## Command line

ePiframe is controlled with the `epiframe` command. Without a command it changes the photo now. The other commands help with the setup, tests and debugging (`epiframe <command> --help` describes a command):

* (no command) - changes the photo now: gets, converts and shows the next photo
* `check-config` - checks the configuration file (and the configuration of the plugins)
* `status` - shows the status bar of the WebUI in the console: the state, the service, the next photo change (known while the service runs as the system service), the system values and a [new ePiframe version](#new-version-notice) with how to update
* `doctor` - checks the whole frame (display, photo sources, network, power supply, service) and shows how to fix the problems, see [Diagnostics](#diagnostics)
* `support-bundle [file]` - saves the [support bundle](#support-bundle) (a ZIP file for a GitHub issue) to `file`, by default `epiframe-support-<time>.zip` in the current folder
* `backup [file] [--logins] [--password]` - saves a [backup](#backup-and-restore) of the frame to `file`, by default `epiframe-backup-<time>.zip` in the current folder
* `restore <file> [--check | --yes]` - shows what a [backup](#backup-and-restore) would change and restores it; with `--check` only shows it, with `--yes` doesn't ask
* `test [--no-skip]` - tests the whole chain: gets and converts the photo **but without** sending it to the display. Used to test configuration, photo filtering, etc. With `--no-skip` the photo is not marked as shown (the next run gets the same photo) and the display time multiplier is not changed
* `test-display [file]` - displays the photo `file` on the attached display with the current configuration. If no file is provided the `photo_convert_filename` from the configuration is used. __Only__ converted photos should be put on display! Use `test-convert` for that
* `test-convert [file]` - converts the photo `file` to the configured `photo_convert_filename` with the current configuration; the file becomes the original photo. If no file is provided the original photo (`photo_download_name`) is converted again
* `redisplay` - converts and shows the original photo again
* `panel [--new]` - shows how many times the e-Paper panel was refreshed ([e-Paper care](#e-paper-care)); `--new` after the panel was replaced: counts from zero
* `prepare [--again | --previous | --calibrate | --pattern | --welcome | --overlays]` - gets and converts the next photo **without** showing it (with `--again`: converts the original photo again; with `--previous`: the [photo shown before](#order-of-the-photos) instead; with `--calibrate`: makes the pattern of the [safe margins](#safe-margins) instead; with `--pattern`: makes the test pattern of the [display](#display) instead; with `--welcome`: makes the [welcome screen](#setup-in-the-browser) instead; with `--overlays`: puts the [overlays](#overlays) on the converted photo again, without a new conversion). The service runs it for every photo change and then shows the photo itself
* `preview [folder] [--display KEY ...] [--plugin FOLDER] [--sample] [--list]` - draws the photo with the plugins, the tiles and the stamps for other displays into PNG files in `folder` (by default the current folder), like *Plugins → Preview* in the [WebUI](#tiles): without `--display` the frame and one display of each kind; `--list` lists the displays and their keys; `--plugin`: only the plugin in that folder (the other plugins and the stamps left out); `--sample`: a sample photo instead of the photo of the frame. Nothing is shown or saved; the tiles that don't fit a display are listed
* `index` - does the due full scans of the photo sources: the full scan of the local folder (the first run, after a change of the folder settings, then once a day) and the full listing of Google Drive (the first run, after a change of the folders, then once a week). They take minutes for big libraries on a Raspberry Pi Zero, so the service runs them in the background at a low priority (photo changes meanwhile use the photos indexed so far; the very first photo change waits up to 90 seconds for the first ones). A stopped local scan continues where it stopped; the WebUI status bar shows the progress
* `convert <source file> <target file or folder>` - converts the photo `source file` to a BMP file (in a folder: with the source file name) with the current configuration. Just convert: no thumbnails, the source file is not changed. Used to [pre-process photos](#pre-process-photos)
* `users` - manage users for the WebUI and the API: add, change passwords and [levels](#webui-users), make API keys, delete, etc.
* `setup-drive [--web]` - set up the [Google Drive Source](#google-drive-source): shows the steps, stores the service account key, checks the access to the folders and saves the configuration; with `--web` the same in a browser on another computer (the key file is uploaded there; a temporary server with a one-time link printed in the console, it stops after saving or in 15 minutes)
* `test-telegram` - test the [Telegram Bot](#telegram-bot) token and connection; the bot answers every chat that writes to it with the chat id; offers to save the token and the chat ids
* `test-webhook` - send a test notification to the [webhook](#webhooks) and show the answer
* `test-weather` - test the [Weather Stamp](#weather-stamp) OpenWeather API key and coordinates; offers to save them
* `test-web` - check the [WebUI](#web-user-interface) address and port, offer to save them, then serve the WebUI until Ctrl+C
* `service [web|telegram]` - run the [service](#service-control) in the terminal
* `--help` - show help, `--version` - show the version

The command runs in the ePiframe folder (DEB package: `/var/lib/epiframe`) as the user of the frame, so relative paths in `config.cfg` work from anywhere; file arguments are relative to the current folder.

**_NOTE_** - ePiframe 1.x options (`--test`, `--check-config`, ...) are commands now: `epiframe test`, `epiframe check-config`, ...

**_NOTE_** - The display is never driven by two programs at once: a command that shows a photo waits until the service finishes its refresh (and the other way round).

## Service control

ePiframe comes with a system service that starts on boot and recovers by itself. It can be left completely unsupervised, but it is possible to control it if needed, the same way as every service in Linux:
```
sudo systemctl stop ePiframe       # stop
sudo systemctl start ePiframe      # start
sudo systemctl restart ePiframe    # restart (also the Restart Service button of the WebUI)
systemctl status ePiframe          # is it running?
```

The service runs `epiframe service` in the foreground and stops cleanly on SIGTERM (the last statistics are saved, the WebUI and the bot are stopped). It writes its log and the log of every photo change into the configured `log_files` (one process writes and rotates the file). The service owns the display: every photo change runs `epiframe prepare` as a separate process, which only gets and converts the photo, and the service then shows it (with the fast refresh if `fast_refresh` is enabled and the panel supports it; every `full_refresh_every`-th photo then gets the standard full refresh to clear the ghosting). Photo changes run one at a time: a request (e.g. *Next Photo* in the WebUI or the bot) that comes during a change waits and runs right after it. A photo change that hangs is stopped after the `slide_interval`, and a display refresh that hangs after 5 times its usual time (2 to 8 minutes; a status icon change after 2; its stack is written to the log), a photo is then sent to the display once more; the display is never left in the middle of a refresh. Full scans of big photo libraries are not part of a photo change: the service runs them as `epiframe index` in the background (see [command line](#command-line)); that job has no time limit but is stopped when it logs no progress for 10 minutes, and tried again later.

A restart of the service (or of the frame) keeps the photo on the display until its time: the time of the last photo change is kept in `misc/schedule.json` (DEB package: `/var/lib/epiframe/schedule.json`). A photo whose time passed while the frame was off changes 10 seconds after the start. Use *Next Photo* to see the result of changed settings right away.

systemd also watches the service (`Type=notify`, `WatchdogSec=120`): the service tells it every minute that it works, and stops telling it when one of its threads (scheduler, WebUI, bot, statistics, background indexing, connection check) has stopped or a photo change runs past all its time limits (the `slide_interval` plus the display time limits). systemd then restarts it (after 2 minutes at most) and the log says why (`The service is not healthy (...)`). `journalctl -u ePiframe` then shows `Watchdog timeout` and the stack of every thread of the service at that moment (where it hung). A stop of the service that takes longer than 30 seconds ends the same way (`State 'stop-sigterm' timed out. Aborting.` and the stacks), so a hung stop can be reported too.

The service can also show status icons in one corner of the photo (all off by default, `[Display]` section): `busy_icon` (an hourglass while the photo changes, also after `epiframe` and `epiframe redisplay` in a terminal), `offline_icon` (a crossed Wi-Fi while the internet connection check fails; checked every minute) and `error_icon` (an exclamation mark after a failed photo change, until the next one succeeds). They are white discs with a black ring, `icons_size` pixels big, in a row from the corner `icons_position` (use another corner than the weather stamp; the configuration check warns). A change of the icons is shown with a partial refresh, which only redraws the changed pixels: Waveshare panels whose driver supports it (e.g. `epd7in5_V2`, `epd2in13_V4`, `epd4in2_V2`, `epd2in9_V3`) and HDMI. On `epd7in5_V2` only the small area around the changed icons flashes, the rest of the photo stays still. After `max_partial_refreshes` partial refreshes in a row the next icon change uses a full refresh to clear the ghosting (also after a partial refresh that failed). On panels that need it the full refresh prepares the partial one, so the fast refresh is not used there while icons are enabled (a warning is logged). Displays without the partial refresh (Pimoroni, other Waveshare panels) show the offline and error icons with the next photo only.

It is possible to run the whole service, or (for test purposes) only the WebUI or the Telegram bot, in a terminal; it shows the log there too and stops with Ctrl+C:
```
sudo systemctl stop ePiframe    # stop it first if it is running
epiframe service                # the whole service
epiframe service web            # the WebUI only
epiframe service telegram       # the Telegram bot only
```

**_❗ IMPORTANT ❗_** - These services must be enabled in the configuration file! When they are enabled later, the running service starts them within a minute.

**_NOTE_** - With only the WebUI or the bot, the photo changes only on request (e.g. *Next Photo*), not by the schedule.

**_NOTE_** - In a terminal a WebUI port below 1024 needs root (`sudo epiframe service web` runs it as the user of the frame, so use another port for the test or the service).

### Network recovery

The service checks the internet connection every minute and logs when it goes away (`No internet connection!`) and comes back. When the connection is down for `network_recovery_after` minutes (10 by default, `[General]` section) and the frame's own Wi-Fi doesn't work (NetworkManager says it is not connected, or the router doesn't answer a ping), the service restarts the Wi-Fi (`nmcli radio wifi off`, then `on`: the interface goes down, comes up and connects again), and does it again while the Wi-Fi stays broken, each time after twice the previous wait (10, 20, 40 minutes, then every hour; a longer `network_recovery_after` is never doubled). So a frame whose Wi-Fi hung comes back without anybody unplugging it. It is on by default, `network_recovery=0` turns it off.

Nothing is restarted when the Wi-Fi works and only the internet is gone (the router or the provider has a problem: `No internet connection, but the Wi-Fi works`, logged once), on a frame without a Wi-Fi device or NetworkManager (e.g. on Ethernet), and before the connection worked once since the service started (a frame that has no network on purpose is left alone).

With `network_reboot=1` (off by default) the Raspberry Pi reboots when the Wi-Fi still doesn't work after 3 restarts (about 2 hours after the connection went away, with the default 10 minutes), at most once in 6 hours: it only reboots when it has been running for 6 hours, so a Wi-Fi that never comes back doesn't make it reboot in a loop. The log of the service shows every restart and reboot (`restarting it (attempt N)`, `rebooting the Raspberry Pi`).

The Wi-Fi restart runs `nmcli` with `sudo` (the rule in `/etc/sudoers.d/epiframe`). After an update from an older version, `install.sh --update` and the DEB package add the rule.

### Unclean stops

When the frame loses power, hangs or the service crashes, the service finds it when it starts again: it keeps a marker file while it runs (`misc/service.running`, DEB package: `/var/lib/epiframe/service.running`) and removes it when it stops cleanly (also at a normal shutdown or reboot). After an unclean stop it:
* logs a warning: `the system went down without a shutdown (a power cut or a hang)`, or `the service crashed or was killed` (then `journalctl -u ePiframe` tells more),
* shows it in the status bar of the WebUI for 7 days (*Last stop: Power cut or hang before ...*) and in `/api/get_status` (`unclean`),
* checks its databases (`PRAGMA quick_check`). A power cut can break a file on an SD card: a broken photo index (`photo_db_file`) or statistics database (`stats_db_file`) is renamed to `<name>.broken-<date>-<time>` and created again (the photos are indexed again, the statistics start over). A broken users database is only reported in the log, as without it the WebUI and the API would be open: restore it from a backup, or remove it and add the users again with `epiframe users`.

Unplugging the frame is not a safe way to turn it off: use *Power Off* on the *Tools* page of the WebUI or `sudo poweroff`, and unplug it when the green LED of the Raspberry Pi stays off.

### Read-only SD card (overlay file system)

A frame that is often unplugged (or where the power often goes away) can keep its SD card read-only: Raspberry Pi OS can put an overlay over the system, so every write goes to the RAM and nothing is written to the card. A power cut then can't break anything, but **everything written since the boot is gone after a reboot**. ePiframe writes its own data all the time, so with the overlay:
* changes of the configuration (the WebUI *Settings*, `config.cfg`), the WebUI users and their API keys, installed plugins and photos uploaded through the WebUI or the bot are lost at the next reboot,
* the photo index is built again after every boot (a big Google Drive library is listed again from the start, and the random order starts over), the statistics start over (turn them off: `show_stats=0`) and the logs of the last run are gone (so is the [unclean stop](#unclean-stops) marker: there is nothing to repair),
* everything written takes RAM: the photo files are replaced at every change and the log is rotated every day, but keep an eye on the free space of a Raspberry Pi Zero (512 MB) that runs for weeks (`df -h /`).

Most frames don't need it: ePiframe 2.1 writes little, finds unclean stops and repairs its databases. Use it for a frame that is set up once and then left alone.

Set the frame up completely first (configuration, users, plugins, Google Drive), check that it works, then turn the overlay on:
```
sudo raspi-config nonint do_overlayfs 0    # or: sudo raspi-config, Performance Options, Overlay File System
sudo reboot
findmnt -no FSTYPE /                       # overlay: it is on
```
`raspi-config` installs the `overlayroot` package for it (with the internet) and also makes the boot partition read-only (the interactive menu asks about it: yes).

To change the configuration or to [update](#update) ePiframe, turn the overlay off, reboot, make the changes, then turn it on again:
```
sudo raspi-config nonint do_overlayfs 1    # off
sudo reboot
sudo ~/ePiframe/install.sh --update        # or the changes in the WebUI / config.cfg
sudo raspi-config nonint do_overlayfs 0    # on again
sudo reboot
```
The boot partition stays read-only when the overlay is turned off. That doesn't stop an update, but enabling SPI/I2C (the first installation, another display) needs it writable: `sudo raspi-config nonint disable_bootro` with the overlay off, then reboot.

## Debugging

When ePiframe is not refreshing, it's a tragedy indeed. Check the wiring of the display, the power supply and the internet connection, and try to reboot the device. If that doesn't help:
* Run `epiframe doctor` (or *Run diagnostics* on the *Diagnostics* page of the WebUI) and follow the hints of the problems it finds, see [Diagnostics](#diagnostics)
* Check the log: *Logs* in the WebUI, or the file in `log_files` (`~/ePiframe/logs/ePiframe.log`, DEB package: `/var/lib/epiframe/logs/ePiframe.log`, readable with `sudo`). Errors of the service itself: `journalctl -u ePiframe`
* [Check the configuration](#configuration)
* Do a test with `epiframe test` without sending the photo to the display and read the detailed log of what is happening
* Make sure that the photo filtering doesn't narrow too much, i.e. only one or no photos at all are left (test that in the step above)
* Check the service: `systemctl status ePiframe`, and [restart](#service-control) it if it is not running
* A photo that can't be converted (e.g. a damaged file) is replaced with the next one right away and, after two failures, skipped for 30 days or until its file changes. The log names it: `Skipped, it couldn't be converted`. When no photo can be converted, check the `[Image]` settings
* Sometimes changing the color preset (`convert_option`) fixes a black screen, as some photos react strangely to the image processing

If the problem still occurs, please [report a bug](https://github.com/MikeGawi/ePiframe/issues/new/choose) and attach the [support bundle](#support-bundle). Questions and ideas are welcome in [Discussions](https://github.com/MikeGawi/ePiframe/discussions).

**_NOTE_** - Display issues like shadowing or distorted images often come from bad or too weak power supplies, so make sure you provide a stable 5V/3A.

### Diagnostics

`epiframe doctor`, *Diagnostics* in the WebUI and `/api/get_diagnostics` run the same checks. Each one says what it found (OK, a warning or a problem) and, for a warning or a problem, how to fix it; a check that doesn't apply to the frame is skipped (e.g. SPI with an HDMI display, Google Drive when it isn't used, the power supply on a computer that is not a Raspberry Pi). The checks only read: nothing is changed or started. They take up to a minute on a Raspberry Pi Zero, so the *Diagnostics* page runs them only when you click *Run diagnostics* (then *Run again*).

| Group | Checks |
|---|---|
| Configuration | `config.cfg` is valid (as `epiframe check-config`) |
| Display | the display driver is installed (Waveshare, Pimoroni) or `fbi` (HDMI); SPI is enabled (e-Paper); I2C is enabled (Pimoroni) |
| Photos | ImageMagick runs; the local folder exists, can be read and has files; every Google Drive folder can be read with the key (without counting the photos) |
| Network | the internet connection (the address the service checks); the Wi-Fi is connected, the router answers and the signal is good (a warning below -70 dBm, a problem below -80 dBm); [Wi-Fi power saving](#wi-fi-power-saving) is off |
| System | free space on the disk of the databases (a warning below 1 GiB, a problem below 100 MiB); the clock is synchronised (NTP); no under-voltage or throttling since the system start (`vcgencmd get_throttled`); the CPU temperature (a warning from 70°C, a problem from 80°C); the [hardware watchdog](#hardware-watchdog) is on |
| Service | the ePiframe service runs and has the systemd watchdog (a service unit of ePiframe 2.1 or newer); no [unclean stop](#unclean-stops) in the last 7 days; the WebUI asks for a login ([WebUI Users](#webui-users)); the installed version is the newest ([New version notice](#new-version-notice), skipped with `check_new_version=0`); no plugin reports a problem (a warning with the problem, since when and the last success) |

`epiframe doctor` ends with exit code 1 when it finds a problem (warnings don't count), 0 otherwise. The Internet and Google Drive checks wait for the network: the checks take a few seconds, longer when the frame is offline.

#### Support bundle

*Support bundle* on the WebUI Diagnostics page, `epiframe support-bundle` or `/api/get_support_bundle` give one ZIP file to attach to a [bug report](https://github.com/MikeGawi/ePiframe/issues/new/choose):

* `diagnostics.txt` and `diagnostics.json` - the results of the checks above
* `system.txt` - the device, the system, the ePiframe and Python versions, the display library versions, the plugins and the Python packages
* `config.cfg` and `plugins/<plugin>.cfg` - the configuration of the frame and of the plugins **without secrets**: passwords, keys, tokens and secrets are `<hidden>`, the weather stamp coordinates only show whether they are set (`<set>`) and the Telegram chat ids only how many there are
* `logs/` - the ePiframe log of the last 7 days
* `journal.txt` - the last 1000 lines of the system journal of the ePiframe service (`journalctl -u ePiframe`), when the user of the frame may read it

**_NOTE_** - Look through the files before attaching them: the logs name your photo files and folders. With the DEB package `epiframe support-bundle` runs as the `epiframe` user: when it can't write to the current folder, it saves the file in `/tmp` (the path is printed).

### Known issues

* **apt fails with "Failed to fetch" or "Unable to locate package" during the installation** - a package mirror doesn't answer for a while (often over IPv6). The installer tries three times, with fresh package lists. Run it again later, or let apt use IPv4 only: `echo 'Acquire::ForceIPv4 "true";' | sudo tee /etc/apt/apt.conf.d/99force-ipv4`, or choose another mirror in `/etc/apt/sources.list`.
* **Raspberry Pi Zero W loses Wi-Fi on Trixie** (WPA2 authentication timeouts) - the `firmware-nonfree ...+rpt3` update uses the wrong firmware for the Zero W. Point it to the Cypress firmware and keep the package from updating:
  ```
  sudo ln -sf ../cypress/cyfmac43430-sdio.bin "/lib/firmware/brcm/brcmfmac43430-sdio.raspberrypi,model-zero-w.bin"
  sudo apt-mark hold firmware-brcm80211
  sudo reboot
  ```
* **The frame loses Wi-Fi and gets it back only after a reboot** (the log shows `No internet connection!`, the
  offline and error icons are on, SSH doesn't answer) - check that Wi-Fi power saving is off (`iw wlan0 get
  power_save`, see [Wi-Fi power saving](#wi-fi-power-saving)). If it still says `on` after a reboot, turn it off in
  the Wi-Fi connection itself: `nmcli -t -f NAME,TYPE connection show` shows its name, then
  `sudo nmcli connection modify "<name>" 802-11-wireless.powersave 2`. A Raspberry Pi Zero W on Trixie also needs
  the firmware fix below. `vcgencmd get_throttled` other than `throttled=0x0` means the power supply was too weak.
* **The system log is gone after a reboot** - Raspberry Pi OS keeps it in memory only, so the reason of a problem
  that ended with a power cycle (e.g. a lost Wi-Fi) is lost. Keep it on the SD card:
  ```
  sudo mkdir -p /etc/systemd/journald.conf.d
  printf '[Journal]\nStorage=persistent\n' | sudo tee /etc/systemd/journald.conf.d/99-persistent.conf
  sudo systemctl restart systemd-journald
  ```
  After the next problem and a reboot, `journalctl -b -1` shows the log of the previous boot (e.g.
  `journalctl -b -1 | grep -iE "brcmfmac|wlan0|NetworkManager"` for Wi-Fi).
* **No picture on an HDMI screen connected after boot** - the Raspberry Pi doesn't enable a screen it didn't see at boot. Force the output in `/boot/firmware/cmdline.txt`, e.g. add `video=HDMI-A-1:1920x1080@60D` to the line, and reboot.
* **Raspberry Pi Imager without the user and Wi-Fi settings** - an old Imager (e.g. 1.8.5 from the Ubuntu repository) doesn't write them for Trixie: use the official Imager 2.x.
* **ePiframe stops working after a system upgrade to a new Python version** (e.g. a new Raspberry Pi OS) - the DEB package makes its Python environment again by itself when the system Python changes; without the internet then, `epiframe` says so: run `sudo dpkg-reconfigure epiframe` later. An `install.sh` installation: `sudo ~/ePiframe/install.sh --update` and answer *y* to *Reinstall it anyway?*.
* **`-bash: /usr/local/bin/epiframe: No such file or directory`** after replacing an `install.sh` installation with the DEB package - the shell remembers the old path: run `hash -r` or log in again.
* **`epiframe test-display` stays at "Sending to display..."** with a Waveshare display - the driver waits for the panel, which doesn't answer: check the wiring, the `display` entry (the panel model) and that SPI is enabled, then stop the command with Ctrl+C. The service stops a display refresh that hangs (after 2 to 8 minutes), tries a photo once more and runs it at a low priority, so a driver that waits for the panel doesn't slow down the rest of the frame (*Diagnostics* then says so when the internet check fails).
* **"Downloading uv failed"** during the installation - GitHub didn't deliver the file (the download is tried again a few times): run the installer again later (DEB package: `sudo dpkg --configure -a` finishes the interrupted configuration).
