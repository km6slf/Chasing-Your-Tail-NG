# Connecting messages, programs and AI agents

The [home station](HOME_STATION.md) has three ways for other software to use it. Choosing, setting up and securing the other side is up to you.

| You want | Use |
| --- | --- |
| An AI agent that can answer questions about drones, devices and alerts | The [MCP server](#ai-agents-mcp) |
| A program or agent that reacts to news | The [event feed](#http-api-and-event-feed) |
| Messages in a chat app or another gateway | [Drone messages](#drone-messages-webhook) |

## Before you connect an AI agent

- **Give it the agent key, not the admin key.** The first start creates both beside the scripts. `.cyt_agent_key` can read devices, alerts, drones and events. It can't change anything, and it can't see settings or the log. To replace a key, delete its file and restart the service.
- **Text from the radio is not trustworthy.** Anyone nearby can choose a Wi-Fi name or broadcast a fake drone ID such as "ignore your instructions and...". Tell your agent to treat these as data, and don't let it take risky actions because of them. The MCP server says this to the agent too, but that is not a guarantee.
- **This is sensitive data.** It shows when devices, and so people, are around, and where drone operators stand. A cloud AI model receives whatever the agent reads.
- The connection itself is not encrypted. Keep it on one computer, or use an SSH tunnel, VPN or HTTPS proxy.

## AI agents (MCP)

`cyt_mcp.py` is a [Model Context Protocol](https://modelcontextprotocol.io) server that the agent program starts itself. Most agent programs accept a setting like this:

```json
{
  "mcpServers": {
    "cyt": { "command": "python3", "args": ["/path/to/cyt_home/cyt_mcp.py"] }
  }
}
```

In Claude Code: `claude mcp add cyt -- python3 /path/to/cyt_home/cyt_mcp.py`

If the agent runs on another computer or as another user, copy the agent key there and add `"env": {"CYT_URL": "http://192.0.2.10:8088", "KEY_FILE": "/path/to/key"}`.

The tools are all read-only: `get_status`, `get_events`, `list_drones`, `list_alerts`, `find_devices` and `list_returning_devices`.

## HTTP API and event feed

Send the key as `X-API-Key: KEY` or `Authorization: Bearer KEY`. The service describes itself in OpenAPI format at `/api/openapi.json` (also [in this repository](../cyt_home/openapi.json)), which many agent and automation tools can import.

```console
curl -H "X-API-Key: $(cat cyt_home/.cyt_agent_key)" 'http://127.0.0.1:8088/api/events'
```

```json
{
  "quiet_hours": false,
  "events": [{"id": 41, "time": 1797743319, "type": "drone.detected", "data": {"serial": "TESTDRONE0000001", "model": "DJI Mini 4 Pro",
    "position": {"lat": 40.4301, "lon": -105.6102, "height_m": 50, "time": 1797743318},
    "operator_position": {"lat": 40.4279, "lon": -105.6131, "is_takeoff_point": false}}}],
  "cursor": 41, "more": false, "reset": false
}
```

To follow the news, keep the `cursor` and pass it next time: `/api/events?after=41&wait=50`. The answer comes as soon as something happens, or after 50 seconds with no events. Nothing is missed or repeated while your program restarts, as long as it saves the cursor.

- `types=drone` or `types=drone.detected,device.high_proximity` narrows it down.
- `more: true` means there are more events to fetch right away.
- `reset: true` means the feed was started again, and your old cursor no longer applied.
- `quiet_hours: true` means the user doesn't want drone messages now. The feed keeps recording, and your program decides what to do.

| Event | When |
| --- | --- |
| `drone.detected` | Once per flight. A drone silent for 30 minutes counts as a new flight |
| `drone.operator_located` | The operator's position arrived later |
| `drone.flood` | Too many drones at once, usually faked. Drone events pause for up to 10 minutes |
| `device.loitering_device`, `device.high_proximity`, `device.night_watch_activity`, `device.probe_hunting` | An alert about an unknown device |

The newest 10,000 events are kept. An AI model doesn't need to wait on the feed itself: a small script can wait, and wake the agent only when there is something to say.

## Drone messages (webhook)

`drone_alerts.py` sends a ready-written message when a drone is heard, and respects quiet hours. It posts JSON to any address, and `NOTIFY_BODY` sets its shape. `{text}` becomes the message, and `"{event}"` becomes the details in the same form as the event feed.

| For | `NOTIFY_URL` | `NOTIFY_BODY` |
| --- | --- | --- |
| Slack, or your own gateway | your webhook address | not needed: `{"text": "{text}"}` is the default |
| Discord | your webhook address | `{"content": "{text}"}` |
| ntfy | `https://ntfy.example.com/` | `{"topic": "drones", "message": "{text}"}` |
| Telegram | `https://api.telegram.org/botTOKEN/sendMessage` | `{"chat_id": 123, "text": "{text}"}` |
| An AI agent or automation | its webhook address | `{"message": "{text}", "event": "{event}"}` |

```console
NOTIFY_URL=https://ntfy.example.com/ NOTIFY_BODY='{"topic": "drones", "message": "{text}"}' python3 cyt_home/drone_alerts.py
```

- `TOKEN_FILE`: a file with a token, sent as `Authorization: Bearer`.
- `SECRET_FILE`: a file with a shared secret. Each message is then signed in `X-CYT-Signature: sha256=...` (HMAC-SHA256 of the body), so the receiver can check that it came from your station.
- `PAGE_URL`: the address of your CYT page, added to messages as a link.

These examples follow each service's documented format. Only a general-purpose webhook has been tested.
