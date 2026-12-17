# Advanced Guide — LUXORliving KNX Integration

**Audience:** Power users who want to tune performance, set up push updates,
customize entity behavior, or troubleshoot at a deeper level. Assumes the
integration is already installed and working.

---

## Full Options Reference

All options are accessible via **Settings → Devices & Services → LUXORliving →
Configure**.

The options form has two sections: **Standard** (visible by default) and **Push
Webhook** (collapsed, expand to configure).

### Standard Options

| Option              | Default | Range                          | Notes                                                                                                                                      |
| ------------------- | ------- | ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `scan_interval`     | `30` s  | 5–300                          | Refresh interval of the Home Assistant coordinator. It does **not** read the KNX bus: states arrive as KNX telegrams. The default is fine. |
| `simulation_mode`   | `false` | —                              | Full dry-run: no real KNX telegrams sent. State changes are accepted and stored in memory only.                                            |
| `allow_diagnostics` | `false` | —                              | See [Diagnostics Export](#diagnostics-export) below.                                                                                       |
| `log_level`         | `info`  | debug / info / warning / error | Applied at runtime without restart via the integration's log handler.                                                                      |
| `discovery_timeout` | `2.0` s | 0.5–10.0                       | KNX GroupValueRead timeout during startup. On slow or congested KNX buses, increase to 4–5 s.                                              |

### Push Webhook Options

| Option             | Default | Notes                                                                                                          |
| ------------------ | ------- | -------------------------------------------------------------------------------------------------------------- |
| `push_ws_url`      | —       | WebSocket URL to an external KNX forwarder (e.g. `ws://192.168.1.100:8765`). HA connects as client on startup. |
| `push_auth_method` | `token` | Auth method for incoming HTTP push requests: `token`, `bearer` or `hmac`. Does not apply to the WS client.     |
| `push_token`       | —       | Used as the shared secret for `token` and `hmac` auth.                                                         |
| `push_ws_token`    | —       | Sent as `Authorization: Bearer <token>` when connecting to `push_ws_url`.                                      |

---

## Push Webhook Setup

The push webhook allows external systems (KNX gateways, cloud services,
forwarders) to push KNX state updates directly into HA, in addition to the
telegrams the gateway sends.

### When to Use

- You have a KNX forwarder or event bridge that can POST or stream KNX values
- A device or bridge outside the gateway knows a state the gateway does not
  report

### Incoming HTTP Webhook

The integration registers an HTTP endpoint at `/api/luxor_living/push`:

```bash
curl -X POST http://your-ha:8123/api/luxor_living/push \
  -H "Content-Type: application/json" \
  -H "X-LUXOR-PUSH-TOKEN: <your_token>" \
  -d '{
    "entry_id": "<your_config_entry_id>",
    "address": "1/2/3",
    "value": true,
    "value_type": "binary"
  }'
```

The example uses `push_auth_method` `token`; with `bearer` or `hmac` send the
header from the table below instead.

**`value_type`:** `binary` turns the value into on/off and `percent` into a
whole number (no range check; send 0–100). Without `value_type`, an integer `0`
or `1` becomes off/on, a list or bytes of two values is decoded as a KNX 2-byte
float, and anything else is used as sent.

**Find your `entry_id`:** Developer tools → Actions → `luxor_living.reload`,
switch to YAML mode and choose the gateway in the **Config entry ID** field. The
YAML shows the ID.

### Authentication

Configure `push_auth_method` in the options:

| Method   | How it works                                                                                     |
| -------- | ------------------------------------------------------------------------------------------------ |
| `token`  | Sender must include `X-LUXOR-PUSH-TOKEN: <your_token>` header                                    |
| `bearer` | Sender must include `Authorization: Bearer <your_token>` header                                  |
| `hmac`   | Sender must include `X-LUXOR-PUSH-SIGNATURE: <hex>`. See below for how the signature is computed |

The default is `token`, also for an entry whose options were never saved. Without
a configured `push_token` the webhook answers `403`.

**HMAC signature.** The integration parses the JSON body and signs
`json.dumps(payload, sort_keys=True)` (Python's default separators) with
SHA-256, using `push_token` as the key. The signature is therefore independent
of the whitespace and key order you send, but you must compute it over that
exact string:

```python
import hashlib, hmac, json

signature = hmac.new(
    token.encode(), json.dumps(payload, sort_keys=True).encode(), hashlib.sha256
).hexdigest()
```

### WebSocket Client

Set `push_ws_url` to have HA maintain a persistent connection to an external
WebSocket server. The server sends JSON messages in the same format as the HTTP
webhook, including the `entry_id` of the gateway they are meant for; messages
for another entry are ignored.

The WS client reconnects automatically on disconnect.

---

## Performance Tuning

### How states arrive

State changes come as KNX telegrams over the tunnel, so they show up
immediately. Each entity reads its status address once when it is added to Home
Assistant. There is no periodic read of the bus: it would load the IP1 (see the
tunnel slot problems in #141 and #201). `scan_interval` therefore does not
change latency or gateway load.

### Recommendations

- **Circuit breaker:** If your gateway goes offline repeatedly, the circuit
  breaker opens and commands are rejected immediately. It auto-recovers. No
  configuration needed.

---

## Rate Limiting

The integration prevents runaway automations or UI double-clicks from flooding
the KNX bus:

- **Limit:** 5 or more on/off commands to the same entity within 1 second
- **Result:** Further commands blocked until the rate window resets
- **No configuration required** — always active

---

## Overrides

Adjust or extend what the integration builds from the LXP file, without
modifying the LXP. The file is optional and has three kinds of entries:

| Key                  | What it does                                                                                                                      |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `actuators:`         | Make a switching channel a `switch` instead of a `light` (see below).                                                             |
| `sensors:`           | Add a sensor the LXP does not contain: `role`, `address`, `name`, `device_name`, `device_id`, optional `unit` and `device_class`. |
| `include_unaffected` | `true` imports channels the project marks as not affected.                                                                        |

Place a YAML (or JSON) file named `luxor_living_overrides.yaml` in the Home
Assistant configuration directory, using the format from the example, and reload
the integration:

```bash
cp docs/luxor_living_overrides.example.yaml /config/luxor_living_overrides.yaml
```

See [`luxor_living_overrides.example.yaml`](luxor_living_overrides.example.yaml)
for all supported keys.

### Channels as switch instead of light

Every switching actuator channel becomes a `light` entity, because the LXP file
only says "on/off". If a channel drives a socket, a pump or a similar load, you
can make it a `switch` with an `actuators:` section:

```yaml
actuators:
  - device_name: "Test Device" # or device_id
    channel: 1
    platform: switch
    device_class: outlet # outlet or switch
    name: "Utility Socket" # optional
    icon: "mdi:power-socket" # optional
  - address: "1/2/3" # alternative: match by the control group address
    platform: switch
```

- `platform` is `switch` or `light`. Dimmer channels, covers and climate are not
  affected, and an unknown platform is logged and ignored.
- An entry matches by `address` (the on/off group address), or by `device_id` or
  `device_name` together with `channel`. `channel` is the number LUXORplug and
  the device label show, so the first channel is `1`. The first matching entry
  wins. The `device_id` is shown as "Model ID" on the device page in Home
  Assistant.
- Entries that match nothing are logged as warnings. Reload the integration
  after you change the file.
- Without this section nothing changes. Older versions ignore it.

> **When you change a channel:** it gets a new entity ID (`switch.…` instead of
> `light.…`). Point dashboards, automations and scripts at the new entity,
> because `light.turn_off` no longer reaches it. The old `light` entry is
> removed from the entity registry at the next start. Removing the entry from
> the file later turns the channel back into a light.
>
> If the file has a YAML error or an unusable `actuators:` entry, the log says so
> and no light or switch entity is removed until you fix it.

---

## Sensor Platform

Sensors are auto-detected from the LXP project. Supported types:

| LXP role          | HA sensor device class | Unit                                                 |
| ----------------- | ---------------------- | ---------------------------------------------------- |
| Temperature       | `temperature`          | °C                                                   |
| Humidity          | `humidity`             | %                                                    |
| CO2               | none                   | ppm                                                  |
| Brightness        | `illuminance`          | lx                                                   |
| Wind speed        | `wind_speed`           | m/s (km/h for the German role `Windgeschwindigkeit`) |
| Presence / motion | (binary_sensor)        | —                                                    |

See [Sensor Platform](SENSOR_PLATFORM.md) for detailed role detection logic,
override options, and attribute reference.

---

## Diagnostics Export

Enable `allow_diagnostics` in options, then download via **Settings → Devices &
Services → LUXORliving → ⋮ → Download diagnostics**.

The export includes:

- **Gateway:** connected state, host, simulation mode, datapoint count
- **Entities:** all discovered entities (up to 200) with name, platform, type,
  KNX datapoints, and LXP parameters
- **Devices:** full device list from LXP with actuator/sensor parameters
- **Coordinator:** last update success/failure, update interval
- **Entry:** config entry metadata, options (passwords always `**REDACTED**`)

Attach the downloaded JSON when opening a GitHub issue for faster debugging.

---

## Multiple Gateways

Each LUXORliving IP1 gateway is a separate integration entry:

1. Settings → Devices & Services → Add Integration → **LUXORliving** → configure
   gateway 1
2. Repeat for gateway 2

Each entry has its own options, entities, and push webhook configuration. Entry
IDs are independent.

---

## Advanced Troubleshooting

**Check the health endpoint** (administrator token):

```bash
curl -H "Authorization: Bearer <long-lived access token>" \
  http://your-ha:8123/api/luxor_living/health
```

Returns, per gateway, the connection state and entity counts, plus cache and
circuit breaker statistics. The request needs a Home Assistant access token in
the `Authorization: Bearer` header. Create one under your user profile (Security
→ Long-lived access tokens).

**Enable debug logging:**

```yaml
# configuration.yaml
logger:
  default: info
  logs:
    custom_components.luxor_living: debug
```

**Common advanced issues:**

| Symptom                          | Cause                                   | Fix                                                                  |
| -------------------------------- | --------------------------------------- | -------------------------------------------------------------------- |
| Entities missing after restart   | Discovery timeout too short             | Increase `discovery_timeout` to 4–5 s                                |
| Push webhook returns 403         | Wrong auth header or token              | Verify `push_auth_method` and header name match                      |
| WS client disconnects repeatedly | Forwarder not ready at HA start         | Normal — WS client reconnects automatically                          |
| Circuit breaker stays open       | Gateway unreachable for extended period | Check gateway IP, ports 443 and 3671 reachable, BAOS service running |

---

## Known Limitations

| Limitation                 | Details                                                                                                                                                                                                                                         |
| -------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **LXP file required**      | The integration cannot discover entities without a valid `.lxp` project file exported from Theben LUXORPlug. There is no way to auto-generate entity mapping without this file.                                                                 |
| **KNX/IP only**            | Only KNX/IP (tunneling or routing) is supported. USB or RS232 KNX interfaces are not supported.                                                                                                                                                 |
| **BAOS 777 gateway**       | Tested exclusively with the Theben LUXORliving IP1 (Weinzierl BAOS 777). Other KNX/IP gateways may work but are untested.                                                                                                                       |
| **No periodic bus read**   | States arrive as KNX telegrams. Entities read their status address once when it is added to Home Assistant. A telegram missed during a connection outage is not read again, so a state can stay stale until the device sends its next telegram. |
| **Entity names are fixed** | Entity names come from the LXP file and cannot be changed in the integration — rename them in HA's entity registry instead.                                                                                                                     |
| **Cover tilt precision**   | Tilt position is rounded to 1% steps due to KNX DPT 5.001 resolution.                                                                                                                                                                           |
| **No ETS project support** | Only LXP files (Theben LUXORPlug export) are supported. ETS `.knxproj` files are not parsed.                                                                                                                                                    |
| **Multiple gateways**      | Multiple LUXORliving entries are supported, but each gateway needs its own LXP file and config entry. Cross-gateway automations work normally via HA.                                                                                           |

---

## Further Reading

- [Full Options Reference](REFERENCE.md)
- [Sensor Platform Details](SENSOR_PLATFORM.md)
- [Dashboard Examples](DASHBOARD_EXAMPLES.md) — including push webhook
  automation examples
- [Developer Guide](DEVELOPER_GUIDE.md) — if you want to extend or contribute
