# ePiframe architecture

How ePiframe works inside: the service and its threads, a photo change from the schedule to the panel, the
background indexing, the display, the files and where the plugins come in. For contributors, plugin authors and
anybody who wants to know why the frame does what it does. Using the frame is described in
[INSTALL.md](../INSTALL.md), the development setup in [CONTRIBUTING.md](../CONTRIBUTING.md).

## Overview

<picture>
	<source media="(prefers-color-scheme: dark)" srcset="assets/architecture-dark.svg">
	<img src="assets/architecture-light.svg" alt="ePiframe overview: people use the WebUI, the REST API and the Telegram bot of the ePiframe service; its photo scheduler runs a photo update process that syncs the photo index with the local folder and Google Drive, downloads the photo and adds the weather stamp; then a display process refreshes the e-Paper or HDMI display; a background indexing process does the full scans of the sources">
</picture>

The frame is one systemd service (`epiframe service`, unit `ePiframe.service`). It does the slow and risky
work in short-lived child processes, so a hang or a crash there never takes the service down:

* a **photo update** (`epiframe prepare`) for every photo change: syncs the photo index with the sources,
  picks, fetches and converts the next photo;
* a **display process** (`python -m epiframe.display.process`) for every change of the display: the photo and
  the status icons;
* the **background indexing** (`epiframe index`) when a full scan of a source is due, or local photos wait for
  their details (the time taken, the size, the place: read from the files a chunk at a time).

The service copies their output into its own log (`logs/ePiframe.log`), so one process writes and rotates it.
Manual commands (`epiframe`, `epiframe test`, `epiframe test-display`, ...) run the same code in the terminal.

The picture is made with [archify](https://github.com/tt-a1i/archify) from
[`docs/diagrams/overview.architecture.json`](diagrams/overview.architecture.json) (see
[CONTRIBUTING.md](../CONTRIBUTING.md#documentation)); the other diagrams are [Mermaid](https://mermaid.js.org/)
in this file.

## The service

`epiframe service` ([`service/daemon.py`](../src/epiframe/service/daemon.py)) starts its threads and waits
for SIGTERM (or Ctrl+C):

```mermaid
flowchart LR
    web["web thread<br/>WebUI + REST API"] -->|next photo| scheduler["scheduler thread"]
    telegram["telegram thread<br/>bot"] -->|next photo| scheduler
    mqtt["mqtt thread<br/>Home Assistant"] -->|next photo| scheduler
    buttons["buttons thread<br/>GPIO"] -->|next photo| scheduler
    scheduler -->|epiframe prepare| update(["photo update"])
    scheduler -->|photo, icons| display(["display process"])
    network["network thread<br/>internet check"] -->|offline icon| display
    indexer["indexer thread"] -->|epiframe index, nice 19| indexing(["background indexing"])
    overlays["overlays thread<br/>plugin refresh"] -->|overlays again| scheduler
```

Rectangles are threads of the service, rounded boxes its child processes; the other threads are in the table.

| Thread | What it does |
|---|---|
| `scheduler` | Changes the photo every slide interval or at the fixed times (`change_times`) within the working hours (out of them it turns the HDMI screen off), or right away when the WebUI, the API or the bot asks. The time of the last change is kept in `schedule.json`, so the photo stays after a restart until it is due, and so is the end of a hold ([`timetable.py`](../src/epiframe/service/timetable.py)). Temporary content (a message, an image from an address, a picture of a plugin; `temporary.json`, drawn by `prepare --temporary` next to the converted photo) holds the scheduled changes and the overlays until its end, then the same photo is shown again with fresh overlays ([`temporary/`](../src/epiframe/temporary/)). Uploaded photos (the bot, the WebUI, the API) wait in the folder `uploads/` with `queue.json` (written by the service, under a lock file): the photo update takes the first one before the photos of the library, and the end of its own time (`2h`, `18:00`) is the next change ([`uploads/queue.py`](../src/epiframe/uploads/queue.py)). One photo change at a time: a request during a change runs after it. ([`scheduler.py`](../src/epiframe/service/scheduler.py)) |
| `web` | The WebUI and the REST API (Flask) when `use_web` is on; with `web_https` the HTTPS server (the TLS handshake in the thread of each connection, with a time limit) and the redirect of `web_port` to it, both served by one `select` loop. The certificate is the user's or a self-signed one made by [`core/certificate.py`](../src/epiframe/core/certificate.py) (EC P-256, 825 days). ([`web/app.py`](../src/epiframe/web/app.py), [`web/https.py`](../src/epiframe/web/https.py)) |
| `stats` | A statistics sample every 10 seconds, written to `stats.db` every 5 minutes (fewer SD card writes). ([`stats/recorder.py`](../src/epiframe/stats/recorder.py)) |
| `telegram` | The Telegram bot when `use_telebot` is on. ([`bot/telegram.py`](../src/epiframe/bot/telegram.py)) |
| `mqtt` | The MQTT client for Home Assistant when `use_mqtt` is on: announces the entities (MQTT discovery), sends the state when it changes (looked at every 2 seconds) and runs the commands of the command list that `mqtt_level` allows. Its library is loaded only when it is on. ([`mqtt/client.py`](../src/epiframe/mqtt/client.py)) |
| `buttons` | The push buttons on the frame when `use_buttons` is on: `gpiozero` watches the pins, this thread runs the commands one after another. ([`buttons/watcher.py`](../src/epiframe/buttons/watcher.py)) |
| `overlays` | Calls `refresh` of the plugins with a `schedule` (once at the start, then at their times) and, when a picture changed or the weather stamp is due (`weather_refresh`), asks the scheduler to put the overlays on the photo again: within the working hours, on e-Paper not more often than `overlay_interval`, not when the next photo change comes within 2 minutes. That runs `epiframe prepare --overlays` (no busy icon) and doesn't move the next photo change. ([`overlays.py`](../src/epiframe/service/overlays.py)) |
| `cleaning` | Asks the scheduler for the nightly cleaning of an e-Paper panel (`nightly_cleaning`). ([`cleaning.py`](../src/epiframe/service/cleaning.py)) |
| `network` | Checks the internet connection every minute: logs the changes, shows the offline icon and restarts the Wi-Fi of a frame that lost it ([network recovery](../INSTALL.md#network-recovery), [`recovery.py`](../src/epiframe/service/recovery.py)). |
| `indexer` | Starts the background indexing when a full scan is due (see below). |
| `prefetch` | While online and the queue has room (`prefetch_photos`): after every photo change, when the internet is back and every 10 minutes it runs `epiframe prefetch` at the lowest priority, the next photos picked and their files fetched into `cache_path` ([`update/prefetch.py`](../src/epiframe/update/prefetch.py)). |
| `releases` | Looks for a new ePiframe release once a day (`check_new_version`). ([`core/releases.py`](../src/epiframe/core/releases.py)) |
| `plugin <folder>` | The `service_thread` of each plugin that has one. |
| `watchdog` | Only under systemd: tells systemd the service is alive while the other threads run and no photo change hangs past its time limit, so systemd restarts a stuck service. ([`watchdog.py`](../src/epiframe/service/watchdog.py)) |

The WebUI, the bot, the MQTT and the buttons threads read the configuration every minute: they start once enabled, and a failed
start (e.g. the port is taken) is tried again a minute later. `epiframe service web` / `epiframe service telegram`
runs only that part. At the start the service also finds an unclean stop of its last run and checks its
databases ([`unclean.py`](../src/epiframe/service/unclean.py), [Unclean stops](../INSTALL.md#unclean-stops)).
It publishes its state for `epiframe status` in `/run/epiframe/status.json` (RAM).

## A photo change

```mermaid
sequenceDiagram
    autonumber
    participant S as scheduler thread
    participant U as photo update<br/>(epiframe prepare)
    participant I as photo index<br/>(photos.db)
    participant Src as sources<br/>(folder, Drive, plugins)
    participant D as display process
    S->>D: busy icon (partial refresh)
    S->>U: start, time limit = slide interval
    U->>U: PID file, verify the configuration
    U->>Src: incremental scan / Drive changes / plugin source_photos or source_changes
    Src-->>I: new, changed and removed photos
    U->>I: filter, pick (random or next), mark shown
    U->>Src: fetch the photo (copy / download / plugin fetch_photo)
    U->>U: preprocess_photo, ImageMagick (clean_photo.bmp),<br/>postprocess_photo, weather stamp
    U-->>S: exit code 0, photo.bmp ready
    S->>D: show photo.bmp
    D->>D: display lock, init, full refresh, sleep
    Note over S,D: on a failure: error icon instead, the photo on the panel stays
```

1. The scheduler ([`daemon.py`](../src/epiframe/service/daemon.py) `start_update`) shows the busy icon and
   starts `python -P -m epiframe prepare` ([`refresh.py`](../src/epiframe/service/refresh.py)). An update
   that runs longer than the slide interval is stopped (SIGINT, then SIGKILL).
2. The update ([`update/flow.py`](../src/epiframe/update/flow.py)) takes the PID file (the WebUI and the bot
   show "Busy" while its process runs) and verifies the configuration.
3. It brings the photo index up to date ([`update/sources.py`](../src/epiframe/update/sources.py)): an
   incremental scan of the local folder (only the folders whose time changed are read, the others are only
   asked for their time), the changes of Google Drive since the last run (Changes API), the
   `source_photos` of the plugins (or their `source_changes` since the stored token). A full scan (a whole listing)
   that is due is left to the background indexing. A plugin source that fails, or lists nothing while the index has
   its photos, keeps them: the error is the plugin's problem, the other sources go on.
4. It filters the photos (dates, number of photos) and picks one ([`update/order.py`](../src/epiframe/update/order.py)):
   a new photo first (found after the first whole scan of its source, `fresh` in the index, taken in the last 30
   days; it doesn't move the order), else random (each photo once per cycle, never the one on the frame, no series:
   one taken minutes from it is drawn again) or the next one in order ([`photos/`](../src/epiframe/photos/)). The cadence of the plugin
   sources ([`update/cadence.py`](../src/epiframe/update/cadence.py), settings in
   [`plugins/cadence.py`](../src/epiframe/plugins/cadence.py)) can give the turn to a source instead: a random
   picture of a source `between` the photos whose wait (`cadence:waited` in its source state) came, or only the
   pictures of the sources `instead` within their hours; such a picture doesn't move the order of the photos.
   With the prefetch queue ([`photos/queue.py`](../src/epiframe/photos/queue.py), a table of the index) the usual
   photo is its first entry that still fits ([`update/queued.py`](../src/epiframe/update/queued.py)); the background
   prefetch ([`update/prefetch.py`](../src/epiframe/update/prefetch.py), `epiframe prefetch`, run by the service)
   picked it before and fetched its file into `cache_path`. When nothing can be fetched, a shown photo of the pool is
   shown again (the cycle isn't touched), else a local one. Every shown photo goes to the history of the index
   ([`photos/history.py`](../src/epiframe/photos/history.py), the last 20): `prepare --previous` (the `previous`
   command) shows the one before the photo on the frame, from the pool or fetched again, without the sync and
   without touching the order.
5. It fetches the original: a copy of a local photo, a download from Drive, or the plugin's `fetch_photo`
   ([`update/fetch.py`](../src/epiframe/update/fetch.py)). A photo that can't be fetched is skipped, three
   tries at most. The hot word of the photo's description sets how much longer it stays. With `photo_pairs` a
   photo of the paired shape gets a second one of that shape (the queue first, else picked and fetched) and
   ImageMagick joins both into the original file, each half like a whole photo
   ([`update/pairs.py`](../src/epiframe/update/pairs.py)); the photo info then holds both.
6. It converts the photo for the display ([`update/pipeline.py`](../src/epiframe/update/pipeline.py)):
   orientation from EXIF, the plugins' `preprocess_photo`, ImageMagick (size, colors, dithering:
   [`processing/imagemagick.py`](../src/epiframe/processing/imagemagick.py)) into the clean converted photo
   (`clean_photo.bmp`; it fills the photo area of `[Display] photo_area`, the rest in `photo_area_color`, and a strip
   of tiles that touches the area takes its edge from the photo: `Grid.reserved`), then the overlays on a copy of it: the
   plugins' `postprocess_photo`, the tiles ([`tiles/`](../src/epiframe/tiles/)), the weather stamp
   ([`weather/`](../src/epiframe/weather/)) and the photo info stamp (date taken, place, caption:
   [`photos/stamp.py`](../src/epiframe/photos/stamp.py)). The photo info is made before the conversion
   ([`update/info.py`](../src/epiframe/update/info.py); the place name by Nominatim, kept in the photo index) and kept
   in `info_photo.json` next to the converted photo. `prepare --overlays` repeats only this step (a plugin's picture
   changed) and draws the kept photo info, without the network. After a failed conversion the
   next photo is tried (three photos at most). When another one was converted, the failed ones are broken, not the
   settings: after two such failures the index skips them for 30 days or until their file changes.
7. The service shows the converted photo through a display process, which also ends the busy and the error
   icons. A failed update shows the error icon instead and leaves the last photo on the panel.

Manual `epiframe` (no command) does all of it in one process, including the display; `epiframe test` stops
before the display.

## Background indexing

A full scan of the local folder (or a full listing of Google Drive) takes minutes for a library of hundreds of
thousands of photos on a Raspberry Pi Zero. So the photo changes of the service only do the incremental part, and
the `indexer` thread checks every minute whether a full scan is due:

```mermaid
flowchart LR
    check{"full scan due<br/>or unfinished?"} -->|no| wait["check again in a minute"]
    check -->|yes| run["epiframe index<br/>nice 19"]
    run --> chunks["scan in chunks,<br/>write each to photos.db"]
    chunks --> done{"finished?"}
    done -->|yes| sweep["remove the photos not seen"] --> wait
    done -->|"no progress for 10 min,<br/>or the service stops"| stop["stopped; the local scan<br/>resumes where it stopped"] --> wait
```

Photo changes meanwhile use the photos indexed so far; on the very first start a photo change waits up to
90 seconds for the first photos. The photo index is SQLite ([`photos/index.py`](../src/epiframe/photos/index.py)):
both processes write it in short transactions, so neither blocks the other for long. Filters and the sorting use
the time a photo was taken when it is known, else the time of its file.

## The display

* **One owner at a time:** whoever drives the panel holds an exclusive lock (`display.lock` in the data
  folder): the service's display processes, `epiframe test-display`, a manual `epiframe`
  ([`display/controller.py`](../src/epiframe/display/controller.py)).
* **A process per refresh:** the vendor libraries (Waveshare, Pimoroni) claim the GPIO lines when they are
  imported and keep them until the process ends. The service runs for days, so every refresh runs in its own
  process ([`display/process.py`](../src/epiframe/display/process.py)). One that hangs is stopped, with the
  stack of its threads in the log: a photo after 5 times its usual refresh time (2 to 8 minutes; 8 before the
  first refresh is measured), then tried once more; a status icon change after 2 minutes (the photo change waits
  for the busy icon). It runs at a lower priority (nice 10): some drivers wait for the panel in a loop without a
  pause (Waveshare `ReadBusy`), which would take all the CPU of a Raspberry Pi Zero, and the network
  connections of the service would time out.
* **Status icons:** busy, error and offline are drawn on the last photo and shown with a partial refresh where the
  panel supports it (every Nth change is a full refresh against ghosting), otherwise with the next full refresh. `epd7in5_V2`
  flashes the whole refreshed window, so it gets only the area of the changed pixels
  ([`display/icons.py`](../src/epiframe/display/icons.py)). The refresh counters and the shown icons are kept
  in `display.json`, shared by all processes.
* **Overlays on e-Paper:** the service shows the photo of `prepare --overlays` with `show --overlays`. On a
  black and white panel with the partial refresh the controller compares it with the shown image (kept as
  `display_shown.png` also without icons): a change in a box of at most `max_partial_area` percent of the panel
  gets a partial refresh, a larger one, colors and grays the full refresh. The partial refreshes of the overlays
  and the icons share the `max_partial_refreshes` count
  ([`display/controller.py`](../src/epiframe/display/controller.py)).
* **Care for an e-Paper panel:** the `clean` and `storage` commands and the nightly cleaning are requests to the
  scheduler thread (`Care`), so they never meet a photo change. The display process shows black, white and the photo
  again (`storage`: stays white, then the frame powers off). `display.json` also counts all refreshes of the panel.
* **Drivers:** [`display/waveshare.py`](../src/epiframe/display/waveshare.py) (SPI e-Paper),
  [`display/pimoroni.py`](../src/epiframe/display/pimoroni.py) (Inky) and
  [`display/hdmi.py`](../src/epiframe/display/hdmi.py) (`fbi` on the framebuffer). The vendor libraries are
  downloaded by the installer into `lib/` at pinned versions.

## Files

Relative paths of the configuration are relative to the frame folder.

| What | install.sh | DEB package |
|---|---|---|
| Configuration (`config.cfg`) | `~/ePiframe` | `/etc/epiframe` |
| Frame folder: photo index, statistics, logs, converted photo | `~/ePiframe` | `/var/lib/epiframe` |
| Data folder: users, display lock and state, service marker, release check, self-signed WebUI certificate | `~/ePiframe/misc` | `/var/lib/epiframe` |
| Plugins | `~/ePiframe/plugins` | `/var/lib/epiframe/plugins` |
| Display libraries | `~/ePiframe/lib` | `/opt/epiframe/lib` |
| Python environment | `~/ePiframe/.venv` | `/opt/epiframe/.venv` |
| Service state for `epiframe status` | `/run/epiframe` (RAM) | `/run/epiframe` (RAM) |

The folders come from `EPIFRAME_CONFIG_DIR`, `EPIFRAME_DATA_DIR`, `EPIFRAME_PLUGINS_DIR` and
`EPIFRAME_LIBRARY_DIR` ([`config/paths.py`](../src/epiframe/config/paths.py)); the DEB package sets them in its
unit and its `epiframe` command. The configuration is an INI file on top of the default file with the help
texts ([`config.default`](../src/epiframe/config/config.default)); every process reads it again when the file
changes, so a saved setting needs no restart (except the ones marked so).

## Plugins

A plugin is a folder in `plugins/` with a `_plugin.py`. ePiframe calls only the hooks a plugin overrides
([`plugins/base.py`](../src/epiframe/plugins/base.py)), in the order of `plugins/order.cfg`:

| Hook | Called by | When |
|---|---|---|
| `settings` | every process | when the plugins are loaded |
| `source_photos` | photo update | every photo change: the plugin's photos replace its part of the index (an exception or an empty list while the index has its photos keeps them) |
| `source_changes` | photo update, background indexing | instead of `source_photos` for a big library ([`sources/plugin.py`](../src/epiframe/sources/plugin.py)): the changes since the stored token at every photo change; the whole listing (`token=None`, in pages, resumable) in the background indexing when there is no token, the plugin's `config.cfg` changed, it raised `ListAgain` or a week passed |
| `fetch_photo` | photo update, prefetch | when a photo of the plugin is picked, or queued ahead into `cache_path` (without it the photo id is a file path); `cache_photos = False`: a new picture every time, fetched only at the change |
| `preprocess_photo` | photo update, WebUI (*Preview*) | before ImageMagick, on a copy of the original; `PhotoFile.info` (the photo info, whole with `photo_info = True`, 2.7), `.area` (the size of the photo in the converted picture) and `.config` (the settings of the conversion: of the previewed display in the preview) |
| `postprocess_photo` | photo update, WebUI (*Preview*) | after ImageMagick, before the weather stamp, on a copy of the clean converted photo: also when only the overlays are put on again |
| `tile_sizes` or `tile_kinds`, `draw_tile` | photo update, WebUI (*Tiles* and *Preview*) | `draw_tile` after `postprocess_photo`, on the plugin's part of the upright photo, at the place of `tiles.cfg`, with the tile's theme and language (drawn with `tiles.paint.Painter`); with `tile_kinds` each kind is a tile source of its own (`<folder>/<kind>` in `tiles.cfg`), `tile.kind` and `tile.settings` say which tile it is |
| `schedule`, `refresh` | service (`overlays` thread) | `refresh` once at the start, then at the times of `schedule`; a changed picture puts the overlays on the photo again |
| `extend_api`, `add_website` | WebUI | when the WebUI starts: a restart of the service is needed after a change |
| `add_action` | service | once, when the WebUI or the bot first needs the commands (`Frame.commands`): a restart of the service is needed after a change |
| `service_thread` | service | when the service starts, until it stops |
| `sensors` | service (`mqtt` thread) | once per plugin, when the plugin is enabled and `use_mqtt` is on; the values ([`mqtt/plugins.py`](../src/epiframe/mqtt/plugins.py)) are read once a minute with the other slow values of the state message |
| `oauth_login` | WebUI | the *Login* tab of the plugin page ([`web/oauth_page.py`](../src/epiframe/web/oauth_page.py)) |

Helpers for plugins (not hooks, [`plugins/`](../src/epiframe/plugins/)):

* `problems.py`: `Plugin.report_problem()` / `report_success()` keep the problems of the plugins in
  `plugin_problems.json` of the data folder (every process writes it, under a lock); ePiframe reports an exception of
  `refresh`, `draw_tile` and `service_thread` itself and ends it when the hook works again. The diagnostics
  (*Plugins* check), the *Problem* entity of Home Assistant and the notifier (after `notify_after`, an hour by
  default) read it; the service forgets the plugins that aren't enabled when it starts.
* `network.py`: sessions with time limits and retries, `get_json` / `fetch_json` with `DataCache` (ETag, the last
  data offline), `redact` and `SecretFilter` (on the loggers of the plugins and urllib3).
* `google.py`: the service account key of Google Drive shared with the plugins, an OAuth client file recognized.
* `catalog.py`: the plugin catalog (`catalog/plugins.json` of `ePiframe_plugin`), kept in the data folder for offline
  use; `installer.py`: installs the ZIP archive of a catalog plugin's GitHub repository (checked: one top folder, no
  paths out of it, no links, sizes, `_plugin.py` and its `requires` read with `ast`), prepared in `.installer` of the
  plugins folder and swapped in by a rename; an update keeps `config.cfg` and the data files; `.git` folders are
  refused. The WebUI page is `web/installer_page.py` (*Plugins* → *Install*); packages of `requirements.txt` stay
  with `install.sh --plugins` / `dpkg-reconfigure` (root). After a change without packages the next page counts 20 s
  down in the browser (a one-time flag in the session, `static/js/restart_waiting.js`) and posts `/plugins/restart`,
  as *Restart now* does: a thread restarts the service once the photo change ends (2 minutes at most).
* `testing.py`: the pytest plugin for the tests of plugins (`pytest_plugins = ["epiframe.plugins.testing"]`): the
  plugin repository bound as its package (`epiframe_plugin` in `pyproject.toml`), `make_plugin`, `make_photo`,
  `make_tile`, `global_config`, the problems file of the test, `check_plugin` (the generic checks). The plugins run it
  in the shared workflow of `ePiframe_plugin` (`plugin-ci.yml`).
* `oauth.py`: the OAuth 2 login with PKCE by a pasted address (no server on the frame), the tokens in
  `oauth_token.json` of the plugin folder (mode 600), refreshed when they expire; with the time of the login, so a
  service whose logins end (`Provider.login_days`, Spotify: 180) gives `login_ends()` and the *Login* tab shows it.

A plugin shows a picture instead of the photo with the temporary content of the core: `frame.show_temporary(Content(
Kind.IMAGE, until, image=..., owner=<folder>))` from its service thread, `frame.extend_temporary(<folder>, until)`
moves the end without drawing it again (only its own content, still shown: not a message of a user, not after
*Resume*). Used by `spotify_ePiframe`.

A plugin's `requires` (e.g. `"2.4"`) is checked before the plugin is created: an older ePiframe skips it
(`PluginManager.not_loaded`, shown on the *Plugins* page).

The [ePiframe_plugin](https://github.com/MikeGawi/ePiframe_plugin) repository has the plugin documentation,
a template and a tutorial.

## Installation and updates

* **[install.sh](../install.sh)** clones the latest release into `~/ePiframe`, creates the environment with
  [uv](https://docs.astral.sh/uv/) from `uv.lock`, downloads the display libraries, writes the systemd unit,
  the sudoers rules and the `epiframe` command. `--update` stops the service, keeps a backup, switches the
  checkout to the new release and runs the new install.sh (`--resume-update`) to finish and start the service
  again. The new install.sh saves the settings and databases first (`frame_files`), then watches the service
  (`service_keeps_running`); when a step or the service fails it checks out the version before, restores them,
  leaves `misc/update-failed.json` (`service/failed_update.py` tells about it) and runs the old install.sh with
  `EPIFRAME_ROLLBACK=done` (it doesn't go back again).
* **The DEB package** ([`scripts/build_deb.sh`](../scripts/build_deb.sh), [`packaging/deb/`](../packaging/deb/))
  installs into `/opt/epiframe` and runs as the `epiframe` user; its `postinst` uses the same functions of
  install.sh. `install.sh --update` of a package installation (`run_package_update`) gets the new package and
  the installed one with [`scripts/fetch_release.py`](../scripts/fetch_release.py) (system Python, checked
  against `SHA256SUMS`), and goes back the same way. A dpkg file trigger on `/usr/bin/python3`
  (`packaging/deb/triggers`) makes `postinst triggered` rebuild the venv when the system Python changed.
* **The update started by the frame**: both installations have the root unit `epiframe-update.service`
  (`misc/epiframe-update.service.org`, `packaging/deb/epiframe-update.service`) with the fixed command
  `install.sh --update --yes`; the sudoers rule lets the service user only start it. The `update` command
  (`service/commands.py`, level admin: WebUI *Tools*, bot `/update`, REST API, Home Assistant *Install* of the
  update entity) starts it through `core/updater.py`, which leaves `update-started.json` in the data folder;
  `Service.check_update` (every minute) tells the result once the unit has ended (`updated` or
  `update_not_done`; a rollback is told by `failed_update.py` already). The Tools page
  (`web/update_page.py`, `static/js/update.js`) shows the release notes (kept in `release.json`, rendered by
  `web/notes.py`: escaped, a few Markdown forms, http(s) links only) and follows the log
  (`/var/log/epiframe-update.log`) through `/tools/update-state`.
* **Releases** ([`release.yml`](../.github/workflows/release.yml)): publishing a GitHub release builds the DEB
  packages, their `SHA256SUMS` and attestations (`actions/attest-build-provenance`) and the OpenAPI document and
  attaches them to it.

## Source code

| Package (`src/epiframe/`) | Contents |
|---|---|
| `cli.py` | The `epiframe` command and its subcommands. |
| `config/` | The configuration (INI + defaults, types, dependencies, legacy names), changes of single settings for the REST API (`changes.py`), which settings are secrets (`secrets.py`) and the paths. |
| `core/` | Logs, files, network, whether the first-run setup is to be done (`first_setup.py`), schedule, system readers (`/proc`, `/sys`), Wi-Fi, releases. |
| `service/` | The service: threads, scheduler, when the welcome screen comes (`welcome.py`), refresher, watchdog, network recovery, unclean stops, the command list (WebUI buttons, `/api/action`, bot commands). |
| `update/` | One photo update: sources, fetch, conversion pipeline, PID file; the preview for other displays (`preview.py`: the pipeline with the display settings of a model put over the configuration, the colors of the panel; *Plugins → Preview*, `epiframe preview`). |
| `photos/`, `sources/` | The SQLite photo index and selection; the local folder and Google Drive sources. |
| `processing/`, `weather/` | ImageMagick conversion and orientation; OpenWeather and the stamp. |
| `display/` | Drivers, the list of supported displays (`models.py`), the test pattern and the welcome screen, the display controller and process, status icons. |
| `web/` | The WebUI (Flask + htmx), the REST API with its OpenAPI document, the protection against cross-site requests (`web/csrf.py`), the first-run setup (`web/setup_page.py`). |
| `bot/` | The Telegram bot. |
| `notify/` | The notifications: what is told and when (`notifier.py`), the checks of every minute (`conditions.py`), the daily summary (`digest.py`), the channels (`telegram.py`, `webhook.py`) and what is remembered over a restart (`memory.py`, `notify.json` of the data folder). |
| `buttons/` | The push buttons on the frame: settings with the check of their pins, and the thread that runs their commands. |
| `mqtt/` | The frame in Home Assistant: settings and topics, the entities, the state message, the sensors of the plugins and the client. |
| `stats/` | Statistics samples, their SQLite store, the chart data of the WebUI and the chart picture of the bot. |
| `users/` | WebUI users, their API keys (stored as hashes) and levels (viewer, control, admin: checked by `web/api.py` for pages and endpoints). The page is `web/users_page.py`. |
| `backup/` | Backup and restore of the frame: the archive (`archive.py`: known names and limits only), its encryption, making it, checking and restoring it, `epiframe backup` / `restore`. The page is `web/backup_page.py`. |
| `diagnostics/` | `epiframe doctor`, the Diagnostics page and the support bundle. |
| `plugins/` | The Plugin API v2 base class, the plugin manager and the schedule of the plugins' refresh. |
| `tiles/` | The tiles: sizes, the grid of cells, the layout file (`tiles.cfg`), drawing them on the converted photo, the preview of the *Tiles* page; the drawing kit of the plugins: themes in the display's colors (`theme.py`), the painter (`paint.py`: cards, texts that fit, badges, icons), names of days and months (`names.py`); the photo area (`PhotoArea` in `model.py`, its cells and pixels in `grid.py`, the margins of the overlays and the color of the rest in `area.py`). |
| `fonts/` | The bundled fonts (OFL): Noto Sans SemiCondensed regular and bold, Weather Icons. |
