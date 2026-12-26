# ePiframe API

ePiframe has a REST API under `/api/` of the [web interface](../INSTALL.md#web-user-interface) (`[Web interface]->use_web=1`):
the current photo, the next photo, the status, the log, the statistics, the display power, photo upload and the
endpoints added by plugins.

## Documentation on the frame

The full reference is generated from the ePiframe code (so it always matches the installed version, plugin
endpoints included):

* **`/api-docs`** - *API* in the WebUI menu: the documentation where every request can be tried, with the login of
  the WebUI.
* **`/api-docs/public`** - the same documentation on its own, for people without a WebUI login (they enter an API key there).
* **`/api/openapi.json`** - the [OpenAPI](https://spec.openapis.org/oas/v3.1.0) 3.1 document, for OpenAPI viewers
  and client generators. It needs no API key.

Every [release](https://github.com/MikeGawi/ePiframe/releases) has the document of its version attached as
`openapi.json` (without plugin endpoints), e.g. for writing a client without a frame at hand.

## Authentication

Without [WebUI users](../INSTALL.md#webui-users) the API is open to everybody on the network. With at least one
user every request needs the API key of a user (made on the [*Users* page](../INSTALL.md#api) of the WebUI or with
`epiframe users`, and shown only then), either:

* as the `api_key` query parameter: `/api/get_status?api_key=<key>`, or
* in the `Authorization` header: `Authorization: Basic <key>` (the key may be Base64 encoded).

A logged-in WebUI session works too for reading; a request that changes something (`action`, `display_power`,
`upload_photo`, `PATCH /api/settings`) with only the session also needs its CSRF token in the `X-CSRFToken` header (the WebUI's own
pages and *Try* in `/api-docs` send it; see [Cross-site requests](#cross-site-requests)).

### Cross-site requests

Since ePiframe 2.2 a browser request that changes something (any `POST`, `action`, `display_power`, and the forms
of the WebUI) is refused with `403` (`{"error": "Refused: a request from another site"}`) when the browser marks it
as coming from another site (the `Sec-Fetch-Site` header, or an `Origin` of another host in older browsers). So a
link or a page on another site can't make your browser change the photo or reboot the frame, also without users.
Requests with a valid API key and clients that aren't browsers (curl, Home Assistant, scripts) are not affected;
reading (the photo, the status) from other sites works as before.

### Levels

What a request may do depends on the [level of the user](../INSTALL.md#webui-users) of the key: `viewer` (reads
the photo, the status, the statistics, the commands), `control` (also changes the photo and the display) or `admin`
(everything). The level of each endpoint is in the [table](#commands) below and in the OpenAPI document (the
`x-level` field of every operation, also in its description). A key of a lower level gets `403`. Without users
every request may do everything.

A wall tablet or Home Assistant should get a user of its own with the lowest level it needs, e.g. `viewer` for a
dashboard showing the photo and the status, `control` for buttons that change the photo.

## Responses and errors

Commands answer with JSON (or the photo). Errors always come as `{"error": "<message>"}`:

| HTTP status | When |
|---|---|
| 400 | wrong parameters, e.g. `{"error": "Unknown action 'what'!"}` |
| 401 | no valid API key (when there are users): `{"error": "Unauthorized"}` |
| 403 | the user's level is too low (`{"error": "Forbidden: this needs the control level"}`), a change from another site in a browser, or a change by the WebUI session without its CSRF token |
| 404 | unknown command, or no photo yet (`{"error": "No photo!"}`) |
| 405 | wrong HTTP method |
| 409 | the frame is changing the photo (`action=next`): try again when it is shown; the WebUI has unsaved changes (`PATCH /api/settings`) |

## Commands

| Method and path | Level | What it does |
|---|---|---|
| `GET /api/get_status` | viewer | The status of the frame (see [below](#status)) |
| `GET /api/get_image` | viewer | The displayed photo; `thumb` - its thumbnail, `original` - the original photo (both can be combined) |
| `GET /api/action=<action>` | the command's | `next` - change the photo, `previous` - show the photo shown before (each time one further back), `longer` - show it longer (`argument` - how many times, e.g. `?argument=2`), `hold` - keep the photo (`argument` - `2h`, `3d`, `18:00`, `tomorrow`; without it until `resume`), `resume` - end the hold, `restart` - restart the ePiframe service, `reboot`, `update` - update ePiframe to the newest release (with the update unit of 2.5 or newer; see *Update from the WebUI, the bot or Home Assistant* in INSTALL.md), `poweroff`, `clean` - clean an e-Paper display, `storage` - clear it to white and power off, or an action added by a plugin; answers `{"status": "OK"}`, `400` for a missing or wrong `argument`, `403` when the command needs a higher level (`level` in [`get_commands`](#commands-list): `next`, `previous`, `longer`, `hold`, `resume`, `clean` and plugin actions are `control`, `restart`, `reboot`, `update`, `poweroff`, `storage` are `admin`), `409` when it can't run now (`update` without a newer release or while it runs, `next`, `previous` and `clean` while the frame changes the photo, `previous` without a photo shown before, `clean` and `storage` with an HDMI display, `longer` when `[Display]->interval_mult` is off) |
| `GET /api/get_commands` | viewer | The commands of the frame and its plugins (see [below](#commands-list)) |
| `GET /api/display_power=<power>` | control | Switch the HDMI display on (`on`, `1`, `true`) or off (`off`, `0`, `false`) |
| `GET /api/display_power=` | viewer | The display power state: `{"state": "1"}` (1: on, 0: off or unknown) |
| `POST /api/upload_photo` | control | Put the uploaded photo into the [queue of the uploads](../INSTALL.md#uploaded-photos) (`multipart/form-data`: `file`; optional `time` e.g. `2h` or `18:00`, `keep=1` (also in the library), `caption`); shown now when no uploaded photo is on the frame and none waits; answers its `position` and whether it is shown `now` |
| `GET /api/get_log` | admin | The log of the frame |
| `GET /api/get_stats` | viewer | Statistics (see [below](#statistics)); `period` - `day` (default), `week`, `month` or `year`; `metrics` - comma separated names (default: all) |
| `GET /api/get_diagnostics` | admin | Runs the checks of `epiframe doctor` (a few seconds) and answers the results (see [below](#diagnostics)) |
| `GET /api/get_support_bundle` | admin | The support bundle: a ZIP file with the diagnostics, the system, the configuration without secrets and the logs (see [INSTALL.md](../INSTALL.md#support-bundle)) |
| `GET /api/settings` | admin | The settings of the frame (see [below](#settings)) |
| `GET /api/settings/<section>` | admin | The settings of one section, e.g. `/api/settings/Display` (`404`: no such section) |
| `PATCH /api/settings` | admin | Change settings (see [below](#settings)); `400` with every wrong value, `409` while the WebUI has unsaved changes |
| `GET /api/openapi.json` | none | The OpenAPI document |

Endpoints added by plugins need the `admin` level unless the plugin declares a lower one.

Boolean parameters (`thumb`, `original`) take `1`/`true`/`yes`/`on` (or no value) and `0`/`false`/`no`/`off`.

### Status

```json
{
  "converted": 1764582810.59,
  "indexing": "",
  "load": "0.84 0.68 0.44",
  "mem": "39%",
  "new_version": "v2.5.0",
  "new_version_url": "https://github.com/MikeGawi/ePiframe/releases/tag/v2.5.0",
  "original": 1764582806.73,
  "service": "Running",
  "state": "Idle",
  "temp": "45.0°C",
  "unclean": "",
  "update": "at 10:46:39\nin 9 mins 59 secs",
  "uptime": "up 1 hour, 45 minutes",
  "version": "v2.0.0"
}
```

* `converted`, `original` - modification times (Unix time, 0: none) of the displayed and the original photo: a
  change means a new photo
* `indexing` - the progress of background photo indexing (a full scan of a big library), empty: none
* `unclean` - the last unclean stop of the service in the last 7 days, e.g. `Power cut or hang before 2026-12-04
  15:14` or `Service crash before ...`, empty: none (see [INSTALL.md](../INSTALL.md#unclean-stops))
* `new_version`, `new_version_url` - a newer ePiframe release and its page on GitHub (checked once a day, see
  [INSTALL.md](../INSTALL.md#new-version-notice)), empty: none or `check_new_version=0`
* `load`, `mem`, `temp`, `uptime` - system load (1, 5, 15 minutes), used memory, CPU temperature in the configured
  units, time since the system start
* `service` - `Running` or `Not running!`; `state` - `Idle` or `Busy` (changing the photo, until the display shows it)
* `update` - when the photo changes next; `version` - the ePiframe version

### Commands list

`get_commands` answers `{"commands": [...]}`, one entry per command in the order of the WebUI:
* `name`, `description` - e.g. `next`, `Show the next photo`
* `level` - what running it needs: `viewer`, `control` (changes the photo) or `admin` (restarts, reboots or powers
  off the frame)
* `argument` - the name of its argument (e.g. `times` of `longer`), empty: none
* `api`, `bot`, `button` - whether `/api/action=<name>`, the Telegram bot or a button on the WebUI *Tools* page runs
  it
* `plugin` - the plugin that added it, empty: ePiframe

### Settings

Since ePiframe 2.3. `GET /api/settings` answers `{"sections": [{"name": "Display", "settings": [...]}, ...]}` in the
order of the WebUI (`GET /api/settings/<section>`: one such section), one entry per setting:
* `name`, `description` - e.g. `slide_interval`, and its help text
* `value`, `default` - texts, as in `config.cfg` (switches: `1` or `0`); `<hidden>` is a secret that is set (the
  Telegram `token`, the OpenWeather `apikey`, the `webhook_url`)
* `type`, `choices`, `minimum`, `maximum` - what it takes
* `active` - whether it is used now; `false`: it depends on another setting (e.g. `font` on `show_weather`)
* `restart` - a change is used after a restart of the service

`PATCH /api/settings` takes a JSON object with the new values by name; settings that aren't in it stay as they are:

```json
{"slide_interval": 1800, "show_weather": false, "sorting": "desc"}
```

```json
{"changed": ["slide_interval", "show_weather", "sorting"], "restart": [], "warnings": {}}
```

* The values are texts, numbers or (switches) `true` / `false`; lists are texts as in `config.cfg`, e.g.
  `"start_times": "6:00,6:00,6:00,6:00,6:00,8:00,8:00"`.
* They are checked as in the WebUI. When any is wrong **nothing is saved** and the answer (`400`) has a message for each:
  `{"error": "...", "errors": {"slide_interval": "slide_interval configuration entry should be >= 180!"}}`.
* `changed` - the settings with a new value (the others already had it); `warnings` - saved, but suspicious.
* `restart` - the changed settings that are used after a restart of the service (`/api/action=restart`); the others are
  used from the next photo change.
* `409` - somebody changed the settings in the WebUI and has neither saved nor discarded them.
* The Telegram bot has commands for the few settings changed most often (see [INSTALL.md](../INSTALL.md#telegram-bot)).
* A change is logged with who made it. The settings of the plugins are changed in the WebUI only.

### Statistics

The ePiframe service gathers statistics when `[Web interface]->show_stats` is enabled. Samples are taken every 10
seconds and kept for a day; averages are kept for 10 minutes (a week), hours (a month) and days (a year).

Metrics: `load1`, `load5`, `load15` (system load), `cpu` (%), `memory_total`, `memory_used`, `swap_total`,
`swap_used` (MiB), `temperature` (configured units), `disk` (usage of the disk with the statistics database, %) and the times of a photo
change (s): `photo_getting` (reading the photo sources and getting the photo), `photo_conversion`, `photo_display` and
`photo_total` (from the start of the change to the end of the display refresh). A sample has these times only after a
photo change (`null` in the others).

The answer has the `period`, `step` (seconds between the points), `time` (Unix times of the points) and `metrics`
(`name`, `label`, `unit` and `values`: one value per point, `null` where nothing was measured).

### Diagnostics

```json
{
  "level": "warning",
  "results": [
    {"group": "Display", "name": "SPI", "level": "ok", "message": "Enabled", "hint": ""},
    {"group": "Network", "name": "Wi-Fi power saving", "level": "warning", "message": "On (wlan0)",
     "hint": "It drops the Wi-Fi of a Raspberry Pi: see INSTALL.md 'Wi-Fi power saving' (the installer turns it off)."}
  ],
  "time": 1764946000,
  "version": "v2.1.0"
}
```

* `level` - the worst result: `ok`, `warning` or `error`
* `results` - one per check, in the order of the WebUI page: `group`, `name`, `level` (`ok`, `warning`, `error` or
  `skipped`: doesn't apply to this frame), `message` (what was found) and `hint` (how to fix it, empty: nothing to
  fix); the checks are described in [INSTALL.md](../INSTALL.md#diagnostics)
* `time` - when the checks ran (Unix time); `version` - the ePiframe version

## Examples

```sh
FRAME=http://192.168.0.123        # the address (and port) of the WebUI
# with HTTPS (web_https=1): FRAME=https://192.168.0.123 and, for the self-signed
# certificate of the frame, --cacert web-certificate.pem (copied from the frame)
KEY=1a2b3c4d5e6f...               # the API key, when there are WebUI users

# the status
curl "$FRAME/api/get_status?api_key=$KEY"

# change the photo now
curl "$FRAME/api/action=next?api_key=$KEY"

# show the current photo 3 times longer
curl "$FRAME/api/action=longer?argument=3&api_key=$KEY"

# download the original of the current photo
curl -o photo.jpg "$FRAME/api/get_image?original&api_key=$KEY"

# show a photo from this computer
curl -F "file=@holidays.jpg" "$FRAME/api/upload_photo?api_key=$KEY"
curl -F "file=@party.jpg" -F "time=2h" -F "keep=1" -F "caption=New Year" \
  "$FRAME/api/upload_photo?api_key=$KEY"

# switch the HDMI display off, with the key in the header
curl -H "Authorization: Basic $KEY" "$FRAME/api/display_power=off"

# the loads of the last week
curl "$FRAME/api/get_stats?period=week&metrics=load1,load5,load15&api_key=$KEY"

# the settings of a section: names and values
curl -s "$FRAME/api/settings/Display?api_key=$KEY" | jq -r '.settings[] | "\(.name) = \(.value)"'

# change the photo every 30 minutes, without the weather
curl -X PATCH -H "Content-Type: application/json" -d '{"slide_interval": 1800, "show_weather": false}' \
  "$FRAME/api/settings?api_key=$KEY"

# the support bundle for a GitHub issue
curl -OJ "$FRAME/api/get_support_bundle?api_key=$KEY"

# the problems the diagnostics find
curl -s "$FRAME/api/get_diagnostics?api_key=$KEY" | jq '.results[] | select(.level == "error" or .level == "warning")'
```

## Home Assistant

The easiest way to have the frame in [Home Assistant](https://www.home-assistant.io/) is an
[MQTT broker](../INSTALL.md#home-assistant): nothing to write, and changes come at once. Without a broker, Home
Assistant can read the status and run the commands with this API:

1. Add a user of its own for Home Assistant with the `control` level (*Users* in the WebUI, or `viewer` without the buttons),
   make its API key and copy it. Without WebUI users any text
   works as the key.
2. Put the key in `secrets.yaml` of Home Assistant, after the word `Basic`:
   `epiframe_authorization: "Basic 1a2b3c4d5e6f..."`
3. Turn on [packages](https://www.home-assistant.io/docs/configuration/packages/) in its `configuration.yaml` (the first
   block below).
4. Save the second block as `packages/epiframe.yaml` next to it. Replace `192.168.0.123` with the address (and port)
   of the WebUI and `YOUR_KEY` with the key, remove what you don't need and restart Home Assistant.

```yaml
homeassistant:
  packages: !include_dir_named packages
```

With [HTTPS](../INSTALL.md#https) use `https://` and, for the self-signed certificate, `verify_ssl: false` in each
`rest` and `rest_command` entry (the connection is still encrypted, but the certificate isn't checked), or an own
certificate that Home Assistant trusts.

```yaml
rest:
  # the status, every 30 seconds
  - resource: http://192.168.0.123/api/get_status
    headers:
      Authorization: !secret epiframe_authorization
    scan_interval: 30
    sensor:
      - name: ePiframe state
        unique_id: epiframe_rest_state
        icon: mdi:image-frame
        value_template: "{{ value_json.state }}"
      - name: ePiframe next photo
        unique_id: epiframe_rest_next_photo
        icon: mdi:clock-outline
        value_template: "{{ value_json['update'].split('\n')[0] }}"
      - name: ePiframe photo changed
        unique_id: epiframe_rest_photo_changed
        device_class: timestamp
        value_template: >-
          {{ value_json.converted | as_datetime if value_json.converted else none }}
      - name: ePiframe CPU temperature
        unique_id: epiframe_rest_temperature
        device_class: temperature
        unit_of_measurement: "°C" # "°F" with imperial units
        value_template: "{{ value_json.temp[:-2] | float(none) }}"
      - name: ePiframe used memory
        unique_id: epiframe_rest_memory
        icon: mdi:memory
        unit_of_measurement: "%"
        value_template: "{{ value_json.mem[:-1] | int(none) }}"
  # only for an HDMI display
  - resource: http://192.168.0.123/api/display_power=
    headers:
      Authorization: !secret epiframe_authorization
    scan_interval: 60
    binary_sensor:
      - name: ePiframe display power
        unique_id: epiframe_rest_display_power
        value_template: "{{ value_json.state == '1' }}"

rest_command:
  epiframe_next:
    url: http://192.168.0.123/api/action=next
    headers:
      Authorization: !secret epiframe_authorization
  epiframe_longer:
    url: "http://192.168.0.123/api/action=longer?argument={{ times | default(2) }}"
    headers:
      Authorization: !secret epiframe_authorization
  # only for an HDMI display
  epiframe_display:
    url: "http://192.168.0.123/api/display_power={{ power }}"
    headers:
      Authorization: !secret epiframe_authorization

  # a message for a time (empty time: message_minutes), then the photo again
  epiframe_message:
    url: "http://192.168.0.123/api/show_message?text={{ text | urlencode }}&time={{ time | default('') }}"
    headers:
      Authorization: !secret epiframe_authorization
  # a picture saved by Home Assistant in /config/www (e.g. by the camera.snapshot
  # action) for a time (empty: image_minutes), then the photo again; the frame
  # downloads it from the address of Home Assistant
  epiframe_show_image:
    url: "http://192.168.0.123/api/show_image?url={{ ('http://192.168.0.10:8123/local/' ~ file) | urlencode }}&time={{ time | default('') }}"
    headers:
      Authorization: !secret epiframe_authorization

template:
  - button:
      - name: ePiframe next photo
        unique_id: epiframe_rest_next
        icon: mdi:skip-next
        press:
          - action: rest_command.epiframe_next
      - name: ePiframe show longer
        unique_id: epiframe_rest_longer
        icon: mdi:timer-sand
        press:
          - action: rest_command.epiframe_longer
            data:
              times: 2
  # a new photo has a new address, so Home Assistant loads it
  - image:
      - name: ePiframe photo
        unique_id: epiframe_rest_photo
        availability: "{{ has_value('sensor.epiframe_photo_changed') }}"
        url: >-
          http://192.168.0.123/api/get_image?api_key=YOUR_KEY&changed={{
          states('sensor.epiframe_photo_changed') | urlencode }}
  # only for an HDMI display
  - switch:
      - name: ePiframe display
        unique_id: epiframe_rest_display
        icon: mdi:monitor
        availability: "{{ has_value('binary_sensor.epiframe_display_power') }}"
        state: "{{ is_state('binary_sensor.epiframe_display_power', 'on') }}"
        turn_on:
          - action: rest_command.epiframe_display
            data:
              power: "on"
          - action: homeassistant.update_entity
            target:
              entity_id: binary_sensor.epiframe_display_power
        turn_off:
          - action: rest_command.epiframe_display
            data:
              power: "off"
          - action: homeassistant.update_entity
            target:
              entity_id: binary_sensor.epiframe_display_power
```

* The state is read every 30 seconds, so a new photo shows up in Home Assistant that much later. A shorter
  `scan_interval` costs a Pi Zero processor time.
* *next photo* is refused while the frame is changing the photo: Home Assistant logs a warning with the status `409`.
* The address of the photo has the key, so the key is in `packages/epiframe.yaml` too: don't share this file.
* `clean` is a command like `next`. `restart`, `reboot`, `update`, `poweroff` and `storage` need a key of the `admin` level. The commands of
  plugins are listed by `/api/get_commands`.

An automation that shows who rings at the door for 2 minutes, then the photo again (the camera and the button are
yours, `192.168.0.10` in `epiframe_show_image` is the address of Home Assistant; works with MQTT too when the
`rest_command` above is set). A message works the same way: `rest_command.epiframe_message` with `text` (and `time`),
or the *Message* text entity of [MQTT](../INSTALL.md#home-assistant) (`text.set_value`):

```yaml
automation:
  - alias: Show the door on the frame
    triggers:
      - trigger: state
        entity_id: binary_sensor.doorbell
        to: "on"
    actions:
      - action: camera.snapshot
        target:
          entity_id: camera.door
        data:
          filename: /config/www/door.jpg
      - action: rest_command.epiframe_show_image
        data:
          file: door.jpg
          time: 2m
```

Everybody who can open Home Assistant can read the files in `/config/www`, also without logging in.

## Plugin endpoints

Plugins can add their own endpoints and actions (see [ePiframe_plugin](https://github.com/MikeGawi/ePiframe_plugin)).
They use the same authentication and appear in `/api-docs` and `/api/openapi.json` once the plugin is installed and
the service restarted.
