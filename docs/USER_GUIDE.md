# User Guide

For Home Assistant users who want to connect a Theben LUXORliving KNX system.
You need no KNX or programming knowledge. The [README](../README.md) has the
short version; this guide adds the details.

## What you need

- A LUXORliving IP1 gateway (BAOS 777) in your network.
- The `.lxp` project file, exported from the LUXORplug software on your PC.
- The IP address of the gateway. Look it up in your router or in LUXORplug.
- For `Tunneling`: the gateway's REST API user name and password.
- Home Assistant 2026.4.4 or newer.

The gateway must be reachable from Home Assistant on port 443 (REST API) and
port 3671 (KNX/IP). `Routing` uses port 3671 only.

## Installation

### With HACS

1. Open HACS, then ⋮ → **Custom repositories**.
2. Add `https://github.com/phismith91/luxorliving` as an **Integration**.
3. Download **LUXORliving** and restart Home Assistant.

To try a release candidate, open the integration in HACS → ⋮ → **Redownload**,
enable **Show beta versions**, and pick the `-rc` version.

### Manually

Download `luxor_living.zip` from the
[latest release](https://github.com/phismith91/luxorliving/releases/latest),
unpack it into `config/custom_components/luxor_living` (so that `manifest.json`
sits directly in that folder) and restart Home Assistant.

## Setup

1. Go to Settings → Devices & Services → **Add Integration** and choose
   **LUXORliving**.
2. Choose where the project file comes from: download it from the gateway
   (recommended) or upload an `.lxp` you exported with LUXORPlug. With the
   upload path, select the file in the file picker.
3. Enter the gateway data:

   | Field               | What to enter                                                                          |
   | ------------------- | -------------------------------------------------------------------------------------- |
   | Gateway IP address  | Taken from the `.lxp` and shown read-only when you uploaded a file; otherwise enter the address, for example `192.168.1.50`. |
   | Connection type     | `Tunneling` (recommended) or `Routing`.                                                |
   | Username / password | REST API credentials. Only asked for with `Tunneling`. The user name is often `admin`. |

4. Submit. The integration connects and creates the entities. For a large
   project this takes a few seconds.

If the gateway rejects the credentials later, Home Assistant asks you to sign in
again (Repairs). To load a new `.lxp` file, use **Reconfigure** on the
integration. Entities that disappeared from the new file stay in the registry
until you delete them.

You can add several gateways. Each is its own entry with its own `.lxp` file.

## What gets created

The entities come from your `.lxp` file:

- **Lights**: switching and dimming circuits.
- **Covers**: blinds and shutters, with tilt where the project has it.
- **Climate**: heating zones and room thermostats with setpoint and current
  temperature.
- **Sensors**: temperature, humidity, brightness, wind speed and similar values.
- **Binary sensors**: motion detectors, window and door contacts, input channels
  and the rain sensor of a weather station.
- **Connection health**: a binary sensor that shows whether the gateway is
  connected.

Entities are grouped into devices that follow the devices in your LXP project
(for example one device per actuator). Names come from the project too. Rename
entities in the Home Assistant entity registry if you want other names.

## Options

Open Settings → Devices & Services → LUXORliving → **Configure**.

| Option            | Default | What it does                                                                                                              |
| ----------------- | ------- | ------------------------------------------------------------------------------------------------------------------------- |
| Refresh interval  | 30 s    | How often the coordinator refreshes. It does not read the KNX bus, see [How state updates work](#how-state-updates-work). |
| Simulation mode   | off     | Accepts commands but sends no KNX telegrams. For testing automations without hardware.                                    |
| Allow diagnostics | off     | When on, the diagnostics download includes gateway state, entities and devices. Passwords are always redacted.            |
| Log level         | Info    | Set to `debug` when you report a problem.                                                                                 |
| Discovery timeout | 2.0 s   | How long to wait for group address answers at startup. Raise it if entities are missing after a restart.                  |

The push webhook options are described in the
[Advanced Guide](ADVANCED_GUIDE.md).

## How state updates work

The integration does not poll the KNX bus. Each entity reads its status address
once when it is added, and after that its state arrives as KNX telegrams. A
change made at a wall switch shows up in Home Assistant immediately.

If the connection to the gateway drops, the integration reconnects. A telegram
that was sent during the outage is not read again, so an entity can show an old
value until its device sends the next telegram. Toggling the device or reloading
the integration (see below) refreshes it.

## Actions

Developer tools → Actions:

| Action                       | What it does                                                                                                       |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `luxor_living.reload`        | Reloads the integration without restarting Home Assistant. `entry_id` limits it to one gateway.                    |
| `luxor_living.list_entities` | Lists the entity IDs of the integration. `entry_id` and `platform` filter the list. Handy after a new `.lxp` file. |

## Supported devices

| Device                                     | Home Assistant entities                                             |
| ------------------------------------------ | ------------------------------------------------------------------- |
| S 4 / S 8 / S 16 switching actuator        | `light` (or `switch`, see [Overrides](#overrides))                  |
| D 2 / D 4 dimming actuator                 | `light` with brightness                                             |
| J 4 / J 8 blind actuator                   | `cover` with position and tilt                                      |
| H 6 heating actuator                       | `climate` with setpoint and valve                                   |
| RTR 718 room thermostat                    | `climate` with setpoint and current temperature                     |
| B 6 binary input module                    | `binary_sensor`                                                     |
| Weather station                            | `sensor` (temperature, wind, brightness) and `binary_sensor` (rain) |
| Motion detectors, window and door contacts | `binary_sensor`                                                     |

Not supported or not tested: scene actuators, multi-gang switches with mixed
functions, KNX-RF devices and energy metering actuators. Tell us in an
[issue](https://github.com/phismith91/luxorliving/issues) if your device works
or fails.

## Overrides

Most installations need no extra configuration. If the `.lxp` file does not
describe something the way you want it, an optional file adjusts the result
without touching the `.lxp`: put `luxor_living_overrides.yaml` in your Home
Assistant configuration folder (where `configuration.yaml` is) and reload the
integration.

What it can do:

- **Channel as switch**: a switching channel that drives a socket or a pump
  becomes a `switch` instead of a `light`.
- **Extra sensors**: add a sensor that the `.lxp` does not contain, for example
  a weather station you entered by hand.
- **Unexported channels**: `include_unaffected: true` imports channels the
  project marks as not affected.

Example for a socket:

```yaml
actuators:
  - device_name: "Cellar"
    channel: 1
    platform: switch
    device_class: outlet
    name: "Utility Socket"
```

A channel you switch this way gets a new entity ID (`switch.…` instead of
`light.…`), so point dashboards and automations at it. Without the file nothing
changes. Every key is listed in the
[Advanced Guide](ADVANCED_GUIDE.md#overrides) and a complete example is in
[`luxor_living_overrides.example.yaml`](luxor_living_overrides.example.yaml).

## Automations and dashboards

All entities work with standard Home Assistant automations, scenes and
dashboards. Entity IDs follow the names in your `.lxp` file; check yours with
`luxor_living.list_entities`.

- [Automation examples](AUTOMATIONS.md)
- [Dashboard examples](DASHBOARD_EXAMPLES.md)

## Troubleshooting

| Problem                               | What to try                                                                                        |
| ------------------------------------- | -------------------------------------------------------------------------------------------------- |
| The integration does not load         | Open Settings → System → Logs and filter for `luxor_living`.                                       |
| The gateway is unreachable            | Check the IP address. `Tunneling` needs ports 443 and 3671, `Routing` needs 3671.                  |
| Login fails                           | Check user name and password of the REST API. Home Assistant asks again if the credentials change. |
| Tunneling does not work               | Check the credentials and port 443, or try `Routing`.                                              |
| Entities are not created              | Check that the `.lxp` file contains group addresses, then use **Reconfigure** to upload it again.  |
| Entities are missing after a restart  | Raise **Discovery timeout** in the options.                                                        |
| A value is old after a network outage | Toggle the device or call `luxor_living.reload`.                                                   |

To report a bug, enable debug logging and reproduce the problem:

```yaml
logger:
  default: info
  logs:
    custom_components.luxor_living: debug
```

Alternatively set **Log level** to `debug` in the options. Attach the log and,
if you enabled it, the diagnostics download to your
[issue](https://github.com/phismith91/luxorliving/issues).

## More

- [Advanced Guide](ADVANCED_GUIDE.md): push webhook, overrides, diagnostics
- [Reference](REFERENCE.md): every option and behaviour
