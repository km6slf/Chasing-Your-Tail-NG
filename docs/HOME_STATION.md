# Home station: web page and drone map

`cyt_home/` is an addition in this fork. It watches the radio surroundings of one fixed place, unlike the portable `cyt_core` runtime, and does not share code or data with it. It needs a running [Kismet](https://www.kismetwireless.net/), Linux, and Python 3.10 or newer. There is nothing to install with pip, except `paho-mqtt` if you want Home Assistant alerts.

## What it does

- Learns which devices are normally around, and alerts on unknown ones that stay a while, come very close, appear at night, or search for your Wi-Fi names.
- Shows devices, alerts, returning devices, searched Wi-Fi names, aircraft (from Kismet's ADS-B), settings and the log on a page that also works on a phone.
- **Drone detection:** a switch points Kismet's Wi-Fi radio at the channels drones use. Drones and their operators appear on a map in matching colors, with tracks, your own names for them, and how often they have been seen.
- Optional: make and model, and the registered owner when it is public, from FAA lists.

## Start it

```console
python3 cyt_home/cyt_home_monitor.py --daemon
python3 cyt_home/cyt_web.py
```

Run both as the same user, one that can read Kismet's files. Open <http://127.0.0.1:8766>. From another computer, use an SSH tunnel: `ssh -L 8766:127.0.0.1:8766 you@station`.

The first start creates `cyt_home_config.json` and the key files `.cyt_admin_key` and `.cyt_agent_key` beside the scripts. Everything below can then be changed on the **Settings** tab.

### Kismet connection

| Setting | Meaning |
| --- | --- |
| Kismet address | Where Kismet's own page opens, such as `http://127.0.0.1:2501` |
| Login | *Automatic* reads `/etc/kismet/kismet_site.conf` and works only for a Kismet on the same computer. Otherwise enter a username and password, or an API token. Switching the radio for drones needs a login that is allowed to change Kismet |
| Read devices from | *Files* reads `*.kismet` databases, including their history. *Connection* asks Kismet itself, for a Kismet on another computer |

**Test connection** tries the values without saving them. A saved password is never sent to a new address: enter it again when you change the address. Passwords and tokens are stored in `cyt_home_config.json`, readable only by the user running CYT, and are never shown again. Use `https://` or a trusted network for a Kismet elsewhere, because the login travels with every request.

Files are only read from `/var/log/kismet`. Set `"kismet_log_dir"` in the config file if yours are somewhere else.

### Map

Any tile server with `{z}`, `{x}` and `{y}` in its address works: a public one, one with a key in the address, or your own. Street map, satellite photos, and a transparent roads-and-labels layer are separate settings; the last two are optional. CYT fetches the tiles itself, so the map server sees the address of this computer and which area you look at. Follow your provider's terms and fill in the credit it asks for.

The default is OpenStreetMap's public server, which is fine for light personal use under its [tile usage policy](https://operations.osmfoundation.org/policies/tiles/).

## Drone detection: what to expect

- It hears drones that broadcast **Remote ID over Wi-Fi**, and older DJI drones that send DroneID over Wi-Fi. Remote ID over Bluetooth needs a Bluetooth radio in Kismet. A drone that broadcasts nothing stays invisible.
- While the switch is on, the Wi-Fi radio listens only on the drone channels (6 and 149 unless changed), so **other alerts miss most devices**. Switching off restores the previous channels. You can list every channel your radio supports instead, at the cost of less time on each.
- When a drone is heard, its channel gets every other turn and the full scan takes the turns in between. More drones on other channels join the list, up to four channels, which then share those turns. A channel leaves the list after five minutes without a drone. A second Wi-Fi adapter avoids the compromise, but is not supported here yet.
- Positions, serial numbers and IDs are whatever the drone sends. They can be wrong or faked.
- Some drones send their takeoff point instead of the operator's live position. The page says which.
- Tested with one real consumer drone, and with made-up Remote ID broadcasts decoded by Kismet 2026-10-R1 (`cyt_home/tests/make_rid_pcap.py`).

Follow the law where you live. Use this to be aware of what is around you, not to confront or track people.

### FAA lists (United States)

```console
python3 cyt_home/faa_update.py
```

Downloads about 75 MB, takes a few minutes, and keeps a small local copy in `cyt_home/data/`. Run it weekly. Lookups then happen locally. Most drones are registered in a way that is **not public**, so an owner is shown only for drones in the public aircraft registry. The model list comes from the website behind `uasdoc.faa.gov`, which has no documented API and may change. "Probably" marks a model that was matched by the beginning of its serial number.

### Messages when a drone is heard

`drone_alerts.py` posts `{"text": "..."}` to an address you choose, once per flight:

```console
NOTIFY_URL=http://127.0.0.1:9000/hook PAGE_URL=https://cyt.example.com/ python3 cyt_home/drone_alerts.py
```

Which messaging service to use, and setting it up, is up to you. [Connecting messages, programs and AI agents](AGENT_ACCESS.md) has examples, and also covers the event feed and the MCP server for AI agents.

**Quiet hours** (Settings, under Drone detection) hold these messages, for example overnight. When they end you get one summary of the flights that were heard. The map keeps recording, and other alerts are not affected. Quiet hours follow the time zone chosen under Alerts. Messages show the time zone of the computer that runs `drone_alerts.py`.

## Security

- The CYT service listens on `127.0.0.1:8088` and needs the API key for everything. To let other programs on your network use it, set `"bind"` under `"api"` in the config file and give them the read-only key `.cyt_agent_key`, not the admin key. `"require_key": false` opens device data **and the whitelist** to anyone who can reach the port; settings and drone data always need the key.
- The page has **no password of its own**. Without a sign-in proxy it runs only on `127.0.0.1`, and refuses any other address.
- To reach it from elsewhere, put it behind a proxy that signs people in and sets a header with their name (Authentik, Authelia and similar):

  | Variable | Example |
  | --- | --- |
  | `TRUSTED_PEER` | `10.0.0.2`, the only address requests are accepted from |
  | `ALLOWED_USERS` | `ann,bob` |
  | `LOGIN_HEADER` | `X-authentik-username` (the default) |
  | `ORIGIN` | `https://cyt.example.com` |
  | `BIND_ADDR`, `PORT` | `10.0.0.3`, `8080` |
  | `SIGN_OUT_URL` | `/outpost.goauthentik.io/sign_out` |

  The proxy must remove that header from incoming requests, and nothing else should be able to connect from its address.
- If the page and the service run on different computers, set `CYT_URL` and give the page a copy of the key with `KEY_FILE`.

## Keep it running

```ini
# /etc/systemd/system/cyt-home.service (a second unit runs cyt_web.py the same way)
[Unit]
After=network.target kismet.service

[Service]
User=YOUR_USER
ExecStart=/usr/bin/python3 /path/to/cyt_home/cyt_home_monitor.py --daemon
Restart=always

[Install]
WantedBy=multi-user.target
```

## Development

```console
cd cyt_home/tests
for t in test_monitor test_drones test_web test_alerts test_agents; do python3 -B $t.py || break; done
python3 -B dev_stack.py   # the whole page with made-up data on http://127.0.0.1:18090
```

The tests use only made-up devices and places. `static/lib/` contains [Leaflet](https://leafletjs.com) 1.9.4 under its BSD 2-Clause license (`static/lib/LICENSE-leaflet.txt`).
