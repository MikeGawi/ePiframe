# Release checklist

CI covers the code, `install.sh` and the DEB package on clean x86 machines, but not the Raspberry Pi hardware.
Before each release (also the alpha / beta ones) go through this list on real devices: copy it into the release
issue or pull request and tick what passed. Write down what you skipped and why.

Release: `vX.Y.Z` · Date: · Tested by:

## 0. Before the hardware tests

- [ ] CI of the release commit is green on `v2` / `master` (lint, pytest on every Python, smoke, DEB build,
      `install.sh` and DEB on a clean runner)
- [ ] The version in `pyproject.toml` is the release version (`2.0.0a4` for `v2.0.0-alpha.4`, `2.0.0` for
      `v2.0.0`) and `uv.lock` is updated (`uv lock`)
- [ ] The display libraries checked for changes since the pinned commits (`WAVESHARE_COMMIT` and `INKY_COMMIT` in
      `install.sh`, also used by the DEB build), before the hardware tests, so that they run with the final pins:
    - what changed: `https://github.com/waveshareteam/e-Paper/compare/<WAVESHARE_COMMIT>...master` (only
      `RaspberryPi_JetsonNano/python/lib/waveshare_epd` matters) and
      `https://github.com/pimoroni/inky/compare/<INKY_COMMIT>...main` (`inky/`, the changelog and the
      dependencies in its `pyproject.toml`)
    - impact on `src/epiframe/display/waveshare.py`: new, renamed or removed drivers, method names and arguments,
      buffer layouts, the partial refresh recipes and the 4-gray mode, `epdconfig` (GPIO and SPI)
    - impact on `src/epiframe/display/pimoroni.py`: new or removed modules and classes (`CLASSES`,
      `MULTICOLOR`), `set_image` / `show` / `set_border`, the palettes and the blending formula
    - a moved pin: `uv run python scripts/displays.py check` (the CI runs it too) lists new, removed or changed
      displays; correct `src/epiframe/display/models.py`, then `uv run python scripts/displays.py docs`
    - new Python or system packages needed by the libraries (`pyproject.toml`, `install.sh`, the DEB `Depends`)
    - the decision for each library written below: pin moved (then section 2 on a panel of that maker) or kept,
      and why
- [ ] RapiDoc (the API documentation page, vendored in `static/js/rapidoc-min.js`, version in its first line)
      checked the same way: what changed since the vendored version (`https://github.com/rapi-doc/RapiDoc/releases`,
      `npm view rapidoc time`), who publishes it, whether the npm package matches the git tag; move it only to a
      settled version (then the *API* page checked in the browser), else write down why not

| Library | Pinned commit / version | Newest commit / version | Changes that matter | Decision |
|---|---|---|---|---|
| Waveshare e-Paper | | | | |
| Pimoroni Inky | | | | |
| RapiDoc | | | | |

- [ ] DEB packages of the commit built (`scripts/build_deb.sh --check-tag vX.Y.Z`, or the CI artifact
      `deb-packages`) and copied to the devices

## 1. Installation

Devices and systems (tick the ones tested; at least one 32-bit and one 64-bit):

- [ ] Raspberry Pi Zero W, Raspberry Pi OS Lite 32-bit **Trixie**
- [ ] Raspberry Pi Zero W, Raspberry Pi OS Lite 32-bit **Bookworm**
- [ ] Raspberry Pi 4 / 5, Raspberry Pi OS Lite 64-bit **Trixie**

On each:

- [ ] `install.sh` on a fresh card (`sudo bash install.sh --branch <release commit or branch>` before the tag
      exists): no errors, next steps shown, SPI/I2C enabled, reboot asked when needed
- [ ] The question about the setup in a browser: *yes* → the WebUI is on, the next steps show the right address, the
      display shows the welcome screen (after the reboot when one is needed) and a phone reads its QR code; the
      installer shows the address and a QR code in the terminal that a phone reads too (also with the DEB package),
      and none in the install log or with the output piped (`| cat`); *no* and
      `--yes` → the WebUI stays off. The same with the DEB package (`apt` asks in the terminal)
- [ ] The setup in the browser: login, display with the test pattern, photo source, test photo, *Finish*; the home page
      leads to it until then, later it is in the *Settings*; `--update` of an older frame doesn't start it
- [ ] A new frame without photos shows the welcome screen once (no refresh of an e-Paper every photo change), then
      the first photo after photos are added
- [ ] `sudo ~/ePiframe/scripts/smoke_install.sh` passes
- [ ] `sudo ./install.sh --update` from the previous release keeps `config.cfg` and the users, starts the
      service; a second `--update` says "up to date"
- [ ] Wi-Fi power saving is off (`iw wlan0 get power_save`), also after a reboot;
      `/etc/NetworkManager/conf.d/99-epiframe-wifi-powersave.conf` exists, an edited one is kept by `--update`
- [ ] The hardware watchdog is on (`systemctl show -p RuntimeWatchdogUSec` = `15s`), also after a reboot;
      `/etc/systemd/system.conf.d/99-epiframe-watchdog.conf` exists
- [ ] `sudo ./install.sh --uninstall` removes the service, the command, the sudoers rule and the Wi-Fi power
      saving and hardware watchdog files, keeps the folder
- [ ] DEB: `sudo apt install ./epiframe_<version>_<arch>.deb` (armhf on 32-bit, arm64 on 64-bit) on a card
      without `install.sh` (after `install.sh --uninstall` on the same card: `hash -r` first), then the smoke test from a checkout of the release (the package doesn't contain it):
      `git clone --branch <release> https://github.com/MikeGawi/ePiframe.git && sudo ePiframe/scripts/smoke_install.sh`
- [ ] DEB: installing the package again (upgrade path) keeps `/etc/epiframe` and `/var/lib/epiframe`;
      `sudo apt purge epiframe` removes everything
- [ ] The release has `SHA256SUMS`; `sha256sum --check --ignore-missing SHA256SUMS` and
      `gh attestation verify epiframe_<version>_armhf.deb --repo MikeGawi/ePiframe` pass
- [ ] DEB: `sudo /opt/epiframe/install.sh --update` from the previous release (with `SHA256SUMS`) installs the
      new one, keeps it in `/var/cache/epiframe/packages` and the settings in `/var/backups/epiframe`
- [ ] Going back: on a test card, `--update` to a version that doesn't start (e.g. a tag of a checkout with
      `raise SystemExit` at the start of `epiframe service`, install.sh `--branch`): after 90 seconds it goes back,
      the old version runs, a notification about the failed update comes; the same with the DEB package
- [ ] HTTPS (`web_https=1`, restart): `http://<frame>/` redirects to `https://<frame>/`; the browser warning shows the
      SHA-256 fingerprint of *Diagnostics* → *WebUI certificate*; login, settings, upload and the update page work;
      the session cookie is `Secure`; `curl -I http://<frame>/api/get_status` answers `307` with
      `Cache-Control: no-store`; after `web_https=0` and a restart the same browser opens `http://<frame>/` again.
      An own certificate (e.g. `tailscale cert`) gives no warning; a wrong key path logs the error and the self-signed one is used. On a Pi
      Zero: the time of the first page (`curl -so /dev/null -w '%{time_connect} %{time_appconnect} %{time_total}\n'
      -k https://<frame>/`) and the load of a page with the status bar, compared with HTTP (note them in the release
      notes if TLS adds more than a second)
- [ ] Update from the WebUI (on a frame with the previous release that has `epiframe-update.service`): the *Tools*
      page shows *What is new* with the notes of the release, *Update Now* only for an admin; after it the log
      shows up, the page waits while the WebUI is down and reloads with the new version; a notification *ePiframe
      was updated from A to B* comes. The same through `/update` of the bot and *Install* in Home Assistant
      (`mqtt_level=admin`: *in progress* while it runs); `control` users and `mqtt_level=control` don't get it;
      `/var/log/epiframe-update.log` has the output; `sudo -u <user> sudo -n systemctl start epiframe-update.service`
      (without `--no-block`) is refused
- [ ] DEB on a card upgraded to a new Raspberry Pi OS (new Python): the trigger makes the venv again; without
      the internet `epiframe status` says to run `sudo dpkg-reconfigure epiframe`

## 2. Displays

Waveshare e-Paper (e.g. `epd7in5_V2`):

- [ ] Full refresh: `epiframe test-display`, then photo changes by the service
- [ ] *Settings → Display → Choose the display*: the display of the panel is selected, the test pattern shows the
      line at all four edges and bars in the colors of their names (also on a vertical frame); *Done* shows the photo
- [ ] `epiframe doctor` with another `image_width`: a warning of *Display settings*; none with the right one
- [ ] Fast refresh (`fast_refresh=1`): fast changes, every `full_refresh_every`-th one full
- [ ] Status icons with the partial refresh (`busy_icon`, `offline_icon`, `error_icon` = 1): the hourglass
      during a change; the crossed Wi-Fi with the network down (e.g. `sudo ip link set wlan0 down` for a few
      minutes); the exclamation mark after a failed change (e.g. an empty photo folder) and gone after the next
      good one; a full refresh after `max_partial_refreshes`. On `epd7in5_V2` only the corner of the icons flashes;
      no gray traces stay where an icon was; also on a vertical frame and in another corner (`icons_position`)
- [ ] Overlays with the partial refresh (a tile of a plugin with a schedule, or `weather_refresh`, and
      `overlay_interval=1`): a small change (one tile) gets a partial refresh, on `epd7in5_V2` only its box flashes;
      a change over `max_partial_area` percent (e.g. a strip, or `max_partial_area=1`) a full one; with the status
      icons on they stay; a full refresh after `max_partial_refreshes` partial ones of the icons and the overlays
- [ ] Message on the frame: `/message 5m Obiad gotowy! Zejdźcie na dół` (screen and `message_layout=strip` with 1 and 2
      `message_strip_rows`: the tiles above the strip stay; light,
      dark and clear theme): Polish letters, no emoji; *Next update* says *Message until ...*; after 5 minutes the same
      photo with fresh tiles (a strip often with a partial refresh), its time unchanged; `/resume` and `/next` end it
      earlier; a restart of the service keeps it; out of the working hours refused with `allow_triggers=0`.
      `/image 2m <address>` and `show_image` (a Home Assistant snapshot): the image like a photo with the tiles and the
      weather, then the photo
- [ ] Plugin problems: the Calendar plugin with a wrong `calendar_id` (or the frame offline): *Diagnostics* and
      `epiframe doctor` show *Plugins* with the problem at once, Home Assistant *Problem* turns on, a Telegram message
      after an hour; a good `calendar_id` again: all clear (and a "works again" message)
- [ ] 4 grays (`epaper_color=4 grays`, a panel with the 4-gray mode)
- [ ] A color panel, if available (e.g. 7 colors)
- [ ] *Clean Display* (Tools): black, white, the same photo again, with its status icons; the photo time doesn't move
- [ ] `nightly_cleaning=1` with `nightly_cleaning_time` in two minutes, out of the working hours: one cleaning, also when
      the service restarts right after it
- [ ] `epiframe panel` and the diagnostics: every photo adds one full refresh (two with `clear_display`), an icon one
      partial, a cleaning three
- [ ] *Clear and Power Off* (Tools, the last test): the panel is white before the power goes off, and after it is
      plugged in again a photo comes

Pimoroni Inky (if available):

- [ ] The photo is shown (`epiframe test-display`), colors and saturation look right

HDMI:

- [ ] The photo is shown with `fbi` on the configured `tty` (the user has no root: the sudoers rule works)
- [ ] `control_display_power`: the screen goes off and on with the off hours, and with
      `/api/display_power=0` / `=1`

## 3. The frame

- [ ] Local folder with subfolders: photos found, new and deleted photos picked up on the next change
- [ ] Local folder on a mounted share: unmount it, the photo change fails with "missing or empty (not
      mounted?)" and the photos stay in the index; mounted again, the shown ones are not repeated
- [ ] Google Drive: `epiframe setup-drive` (console) and the WebUI setup (`--web` or *Settings → Sources*);
      photos shown, a new photo in Drive picked up
- [ ] Weather stamp: `epiframe test-weather`, the stamp on the photo in the configured corner
- [ ] Photo info stamp (`show_photo_info=1`, `info_place=1`, `info_caption=1`, `language=pl`): a local phone photo
      and a Drive photo with GPS get the date and the place in Polish; a Drive description and a JPEG comment are the
      caption (the hot word left out); the same place again makes no request (log); offline: the photo is shown with
      the date only; `info_position=4` as a tile; `weather_refresh` keeps the stamp between the photo changes
- [ ] Offline (Google Drive, `prefetch_photos=5`): after a few changes `cache/` has 5 queued files; Wi-Fi off: 5 more
      changes from the queue, then the shown ones again (never the same twice in a row), then local photos; Wi-Fi on:
      the queue fills again within a minute; the weather stamp shows `~` and the forecast offline;
      `prefetch_photos=0` empties `cache/`
- [ ] Uploaded photos on the frame: a Telegram album of 3 with the caption `5m keep Test` (the first at once, the others
      after 5 minutes each, one answer; *Uploads* folder in the local folder, the photo not shown again at once with
      `new_photos_first`); `/queue`, `/next`, `/queue clear`; several files with a time on the WebUI *Home*; the API
      with `time`; a restart of the service with photos waiting goes on with them; `/current` has the caption
- [ ] Immich and Nextcloud on the frame (Pi Zero): both installed from *Plugins → Install*; the first listing in the
      background (`epiframe index`), a photo of each shown; a new photo in Immich / Nextcloud comes at the next change
      (Nextcloud: listed again in the background); a HEIC photo comes as the preview; with the server stopped the frame
      goes on with the photos it has, the problem on *Diagnostics*
- [ ] SMB share as the local folder (INSTALL steps): mounted at the start, the frame starts with the NAS off
      (`nofail`) and shows its photos once it is up
- [ ] The photo in a part of the display (*Plugins → Tiles*): `left` with a large tile and the weather on the right
      half (`photo_area_color` white, black, accent on a color e-Paper); `cells` 2,1,3,2; *Preview* shows the area in
      green, *Save* converts the photo again; the photo info, the status icons and the message strip stay on the photo;
      a strip on the free side takes nothing from the photo; with `photo_pairs` two landscape photos in a `left` half
      of a vertical frame
- [ ] A tile of any cells (*Plugins → Tiles*, size `cells`): the calendar 3x2 shows three days side by side, 1x3
      the agenda; Spotify 3x2 and 1x3 (the cover above the title, in the middle); a cells tile across the photo area
      or another tile is refused
- [ ] *Plugins → Preview* on a Pi Zero: the default displays come one after another (the page is there at once), the
      2.13" lists a tile that doesn't fit; *Only* a plugin leaves out the others and the stamps; the sample photo
      without a photo on the frame; `epiframe preview --display epd7in5b_V2/800x480/BW+Red` writes one PNG
- [ ] Kinds of tile of one plugin (*Plugins → Tiles*): each kind a row of its own; *Add a tile* gives a second tile of
      a kind with settings, both saved with their own settings and drawn on the frame; a kind without settings refuses
      a second tile; a `tiles.cfg` of 2.6 is read as before
- [ ] Long pages in the WebUI (*Settings*, a plugin's settings, *Plugins*, *Tiles*): the menu and the tabs stay in
      place while the page scrolls, the round arrow at the bottom right (above the Save bar) goes back to the top;
      on a phone too
- [ ] After the update, without a hard refresh: the pages take the new `epiframe.js` / `epiframe.css` (the
      addresses end with `?v=<time>`, the browser's network tab shows them fetched again)
- [ ] Two photos side by side (`photo_pairs=1`, a horizontal frame): two portrait phone photos fill the halves
      (`background_color` white, crop and photo), a landscape one comes alone; turned to a vertical frame two landscape
      photos stand one above the other; each photo has its own info stamp (in its half, clear
      of the weather stamp); *Original* in the WebUI shows the pair;
      `pair_gap` black and none
- [ ] Photo order: a few photos copied into a new folder of the local photos (taken this month) are shown next, after the
      queued ones, then the order goes on where it was; an old folder copied in is not; with `randomize=1` a burst of
      shots (seconds apart) doesn't come one after another; *Previous Photo* (WebUI, `/previous`, Home Assistant) goes
      back one photo each time, offline too for the cached ones, and *Next Photo* then goes on with the order
- [ ] Cadence of a plugin source (*Plugins* → the plugin → *Cadence*): `between` with `every_photos=2` shows its picture
      every 3rd change and the other photos go on in order; `instead` with `cadence_from=sunset`, `cadence_to=sunrise`
      shows only its pictures after sunset; `with` within `8:00`-`18:00` hides it in the evening
- [ ] Telegram: `epiframe test-telegram` finds the chat id; `/ping`, `/status`, `/next`, `/current`,
      `/original`, `/longer 2`; a photo sent as a file is shown; another chat is refused
- [ ] Telegram buttons under `/current`: *Next* changes the photo (popup *OK*, *busy* during a change),
      *Longer ×2*, *Original* sends the original photo; `/stats`, `/stats week` (picture with 4 charts),
      `/stats` with `show_stats=0` (message); `/log`, `/log 100` (one message, no cut line)
- [ ] `busy_icon=1`: `epiframe` in a terminal shows the hourglass until the new photo; Ctrl+C while it gets the photo
      takes it off. `kill -9` of that process: the WebUI is *Idle* at once
- [ ] Telegram settings: `/weather`, `/filter`, `/interval` and `/sleep` show the current values; `/interval 30m`,
      `/filter 2019-01-01 2019-12-31`, `/sleep 23 6` and `/weather on` are saved (WebUI, log), `/interval 1m` is refused
- [ ] Home Assistant (`use_mqtt=1`, a broker with a login): the frame appears by itself within a minute, *Next Photo*
      changes the photo, *State* shows *Busy* meanwhile; `mqtt_photo=1` shows the new photo after the change;
      `mqtt_level=admin` adds *Interval* and *Reboot*, a reboot runs once and the frame comes back from *unavailable*;
      *Load* and *Wi-Fi signal* match `cat /proc/loadavg` and the diagnostics; *Internet* goes off within a minute with
      the router's internet down (the frame stays available), *Problem* turns on after a failed change (an empty photo
      folder) with the reason in its attributes and off after the next photo; *Software* shows *Up-to-date* on this
      release and an update on a frame with an older one (never *unknown*: the Home Assistant log has no *Unable to
      process payload*); the WebUI menu links to `home_assistant_url` (the logo above API, not with `use_mqtt=0` or an
      empty address); `use_mqtt=0` removes it. The REST package of `docs/API.md` works with a `control` key. Compare the memory of the service (`systemctl status ePiframe`) with it off and on
- [ ] Sensors of plugins in Home Assistant (2.7): with the *Weather* plugin enabled the frame's device gets *Outdoor
      air quality (European AQI)*, *Outdoor PM2.5* and *Outdoor PM10* with the values of its *Air quality* tile (history
      graphs, µg/m³); disabling the plugin in the WebUI removes them within seconds, enabling it brings them back
      without a restart; the Home Assistant log has no template error.
- [ ] Buttons (`use_buttons=1`; a wire between GPIO 5 and the ground works too): a press changes the photo and is in
      the log, also right after a photo change (the display process and the service use the GPIO at the same time); one
      press = one command; `poweroff` only after 3 seconds; `button_d=next` on a Waveshare display is refused (its pin
      24). On an Inky Impression: A to D
- [ ] Telegram notifications (`notify_chat_id`): a failed photo change (e.g. `use_local=1` with an empty folder
      only) sends the problem with its reason within a minute, the next shown photo sends the resolution; pull the
      power plug: a message about the unclean stop after the start; a problem out of the working hours comes at
      the wake-up; with `use_telebot=0` the notifications still come
- [ ] More notifications (`[Notifications]`): the router off for 15 minutes: one message with the times after it is
      back; `notify_digest` a few minutes ahead: the summary comes, once a day, also after a restart
- [ ] Webhook: `epiframe test-webhook` with a webhook of Home Assistant; `webhook_photo=1`: a photo change starts its
      automation; with Home Assistant off for some minutes the notifications come later, in order
- [ ] WebUI on the device, light and dark theme: home (photos, upload, next photo), logs (follow, download),
      stats (charts of every metric and period), settings (save, discard, reset, import / export), tools
      (restart, reboot), plugins, API docs
- [ ] Cross-site requests: with a user logged in, a link on another page (e.g. a local HTML file) to
      `http://<frame>/api/action=next` is refused (403); the WebUI buttons (next, tools, display), the upload, the
      login, the settings and the Drive setup still work in Chrome, Firefox and Safari; `curl .../api/action=next`
      (with the key when there are users) works; *Try* in `/api-docs` works
- [ ] WebUI users: `epiframe users` adds a user; the WebUI asks to log in; the API refuses requests without the
      key and accepts `?api_key=` and `Authorization: Basic`; `/api-docs/public` works without login
- [ ] Settings over the API: `GET /api/settings` hides the Telegram token and the OpenWeather key; `PATCH /api/settings`
      with a new `slide_interval` shows in the WebUI and in the log, a wrong value is refused with its message
- [ ] The *Users* page: an admin adds a user, makes the key (shown once, *Copy* works over plain http), revokes it; a
      `viewer` sees only *Account*; after the update from the previous release the old keys still work; *Try* in `/api-docs`
      works with the login alone, also for `action=next`
- [ ] User levels: a `viewer` user sees only Home, Stats, API and Account in the menu, its key gets `403` for
      `action=next`; a `control` user has Tools without restart / power off; an older `users.db` keeps its users
      as admins; the log shows who ran a command (WebUI, API key, Telegram chat) and failed logins
- [ ] Backup: *Settings → Full backup and restore* with the logins and a password; on another card (or after
      `--uninstall` and a fresh folder) the check page lists the settings, the plugins to install and the users; after
      *Restore* and *Restart now* the plugins, the tiles, the users and Google Drive work; `epiframe restore` with
      `before-restore.zip` takes it back. DEB package: `epiframe backup` in the folder of another user says where in
      `/tmp` it saved the file. `epiframe restore <file> --extract <new folder>` of the encrypted backup asks for the
      password, writes the files (folder `0700`, files `0600`), restores nothing and refuses a folder with files
- [ ] WebUI on port 80 by the service (no root)
- [ ] Diagnostics: `epiframe doctor` on the device shows every check (OK or skipped where it doesn't apply,
      e.g. Power supply OK, Hardware watchdog On, Service watchdog On); the *Diagnostics* page (nothing
      runs before *Run diagnostics*, *Run again* is disabled until then) and `/api/get_diagnostics` show the same; turning SPI off (or a wrong `display`) gives a problem with a hint
      and exit code 1
- [ ] Support bundle: `epiframe support-bundle` (install.sh and DEB: in a folder the `epiframe` user can't write,
      it goes to `/tmp`) and *Support bundle* on the Diagnostics page; the ZIP has the diagnostics, system.txt
      (device, library commits, plugins), config.cfg without the token / API key / coordinates / chat ids, the
      logs of 7 days and journal.txt
- [ ] New version notice: on a frame with an older release (e.g. the previous tag) the service logs
      `ePiframe vX is available` within a minute of the start; the WebUI status bar shows *Update: vX available*
      (the link opens the release), `epiframe status` shows it with the install.sh / DEB update steps, the
      *Version* diagnostics check warns; `epiframe status` shows the next photo change (from
      `/run/epiframe/status.json`, both units have `RuntimeDirectory=epiframe`); `check_new_version=0` hides it
- [ ] `sudo systemctl restart ePiframe` keeps the photo: no refresh, `epiframe status` shows the same next change as
      before; HDMI shows the photo again. The same after a reboot; after a power cut longer than `slide_interval` a new
      photo comes within a minute or two
- [ ] `change_times` with a time in a few minutes: the photo changes then, also after a restart in between; switched off
      over the time: it changes after the start; `/times off` goes back to the interval
- [ ] Hold Photo on the Tools page for 1 hour and *until resumed*: the status bar says *on hold*, the photo stays, also
      after a restart; *Next Photo* works; *Resume* changes an overdue photo at once. The switch in Home Assistant,
      `/hold 2h` and a button with `hold toggle` do the same
- [ ] A damaged photo (e.g. `head -c 2000 photo.jpg > broken.jpg`, and a text file named `.jpg`): the next photo is shown
      in the same change, no error icon; from its third turn the log says `Skipped, it couldn't be converted`
- [ ] Off hours: no changes outside `start_times` / `stop_times`; `allow_triggers=0` ignores *Next Photo* then;
      a stop after midnight (`/sleep 1 7`) works until 1:00;
      `start_times` with `sunrise` and a set `lat` / `lon`: the next start in `epiframe status` is the local sunrise
- [ ] Photos with an EXIF orientation (`auto_orientation=1`, e.g. a vertical phone photo): upright on the display, in
      the WebUI (displayed and original photo) and in the Telegram `/current` and `/original`
- [ ] `background_color=photo`: a smooth blurred background around a vertical and a 4:3 photo; `auto`: a 3:2 photo
      fills the display, a vertical one has the blurred background; the same on a vertical frame (`horizontal=0`);
      `background_blur=light` blurs it less, `strong` more
- [ ] `epaper_enhance=1` on a black and white panel: more contrast and sharper details, also with `4 grays`; dark photos
      keep details with `contrast=0`
- [ ] Stats: after a few photo changes *Photo change* shows the times of getting the photo, the conversion, the
      display and the whole change; the log has the `Times:` line of each change
- [ ] Spotify plugin (`spotify_ePiframe`, an app in the Spotify Developer Dashboard with a Premium owner): the *Login*
      tab (paste the `127.0.0.1` address), `mode=screen` on HDMI and on e-Paper (`play_seconds`, `cover_interval`,
      back to the same photo `pause_minutes` after the music, a `/message` isn't covered, `/resume` ends the cover
      until the next song), a speaker in `devices` vs. the phone, `mode=tile` with "Nothing playing", off hours
      (nothing), the login end shown on the *Login* tab
- [ ] Plugin installer (*Plugins* → *Install*): install the Calendar plugin, the 20 s countdown restarts the service by
      itself (the page reloads, the photo stays; during a photo change the restart waits for its end), its settings page;
      install another one and press *Later*: no restart, the banner lists it, *Restart now* restarts; leaving the page
      during the countdown restarts nothing; *Update*
      keeps its `config.cfg` and its cache; *Remove* deletes the folder; offline the kept list with a warning; a
      `git clone` of a plugin shows "A git checkout" (DEB and install.sh)
- [ ] A plugin with `requirements.txt` (e.g. one of the example plugins): installed with `install.sh --plugins`
      (DEB: `dpkg-reconfigure epiframe`), its settings page, its effect on the photo, after a service restart
- [ ] The service survives a reboot (`sudo reboot`: it starts, the next photo changes on time) and a power cut
      (pull the plug during a photo change: it starts again, the display is not left half refreshed)
- [ ] `sudo systemctl restart ePiframe` stops cleanly (no "Threads still running" in the log)

## 4. Big library and performance (Raspberry Pi Zero)

- [ ] A local library of 300 000 photos (hard links of a few test photos; ext4 allows at most 65 000 links per
      file): the first photo within seconds, "Indexing:" progress in the WebUI status bar, the full scan
      finishes in the background (low priority, the photo changes keep going), a restart in the middle continues
      the scan
- [ ] The details of the same library after the full scan (`photo details` in the log of the background indexing):
      the time it takes (written below), the photo changes keep going, a restart in the middle goes on with the
      photos not read yet; a few HEIC photos (ImageMagick) among them; the sorting by date uses the EXIF time of
      photos copied without their file times; a frame with an old index (2.5) opens it and is migrated
- [ ] Google Drive after the update from 2.5: one full listing, then a vertical phone photo (EXIF orientation 6)
      has a portrait size in the index (`sqlite3 photos.db "SELECT width, height FROM photos WHERE ..."`)
- [ ] Benchmark on the Zero, numbers written below and compared with the previous release:
      `~/ePiframe/.venv/bin/python ~/ePiframe/scripts/benchmark_photo_index.py --photos 300000`

| Operation (Pi Zero W, 300 000 photos) | Previous release | This release |
|---|---|---|
| Random pick | 5 ms (2.0.0-alpha, 2026-11-30) | |
| Random pick with a date filter | 13 ms | |
| Mark shown | 25 ms | |
| Count | 20 ms | |
| First photo after the service start (local, 300 000 files) | ~10 s | |
| Full local scan in the background | ~4.5 min | |
| Incremental local scan, nothing changed (part of every photo change) | 13-19 s (2.0) | |
| The end of a full local scan (longest write of one transaction) | 22 s (2.0, one transaction) | |
| Details of the local photos in the background (first time) | - | |

## 5. Release

- [ ] `v2` merged into `master` (for `v2.0.0`; the alphas are released from `v2`)
- [ ] GitHub release published with the tag `vX.Y.Z` (pre-release for alpha / beta) and the release notes
- [ ] A new version (`vX.Y.0`) has its announcement: the release creates a discussion in *Announcements*
      (*Create a discussion for this release*, or `gh release create ... --discussion-category Announcements`);
      after a release without it: `gh release edit vX.Y.Z --discussion-category Announcements`
- [ ] The release workflow attached `epiframe_<version>_armhf.deb`, `_arm64.deb`, `_amd64.deb` and
      `openapi.json` to the release
- [ ] The README install command (`wget .../master/install.sh` + `sudo bash install.sh`) installs this release
      on a fresh card (for `v2.0.0` and later)
- [ ] The README badges show the release (version, tests, coverage)
- [ ] The docs workflow published the site from `master` (https://mikegawi.github.io/ePiframe/ shows the
      documentation of this release)
- [ ] The plugin repositories (`ePiframe_plugin` and the example plugins) are released together when the Plugin
      API changed (their `master` matches this release)
- [ ] The plugin workflows (`.github/workflows/plugin.yml` of the template and the plugins) check against the
      released ePiframe: `epiframe-ref` back to `master` (it is the branch of the release while it is developed, e.g.
      `v2.4`); their badges are green after the change
