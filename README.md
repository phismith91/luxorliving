# LUXORliving KNX Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![CI](https://github.com/phismith91/luxorliving/actions/workflows/ci-cd.yml/badge.svg)](https://github.com/phismith91/luxorliving/actions/workflows/ci-cd.yml)
[![Validate](https://github.com/phismith91/luxorliving/actions/workflows/validate.yml/badge.svg)](https://github.com/phismith91/luxorliving/actions/workflows/validate.yml)
[![Home Assistant](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fphismith91%2Fluxorliving%2Fmain%2Fhacs.json&query=%24.homeassistant&label=Home%20Assistant&prefix=%E2%89%A5%20&color=41BDF5)](https://www.home-assistant.io/)
[![Python](https://img.shields.io/badge/Python-3.13%2B-3776AB.svg)](https://www.python.org/)
[![Codecov](https://codecov.io/gh/phismith91/luxorliving/branch/main/graph/badge.svg)](https://codecov.io/gh/phismith91/luxorliving)
[![GitHub release (latest by date)](https://img.shields.io/github/v/release/phismith91/luxorliving?include_prereleases)](https://github.com/phismith91/luxorliving/releases)
[![License](https://img.shields.io/github/license/phismith91/luxorliving.svg)](https://github.com/phismith91/luxorliving/blob/main/LICENSE)
[![Tests](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Fphismith91%2Fluxorliving%2Fbadges%2Ftests.json)](https://github.com/phismith91/luxorliving/blob/main/docs/TESTS.md)

Home Assistant integration for **Theben LUXORliving KNX** systems. It reads your
LUXORplug project file (`.lxp`) and creates lights, covers, climate, sensors and
binary sensors for you, with no YAML to write. It talks to the system through
the IP1 gateway (BAOS 777).

<!-- RELEASE_NOTES_START -->

**Pre-release:**
[v1.3.0-rc.4](https://github.com/phismith91/luxorliving/releases/tag/v1.3.0-rc.4)
— switching channels can be a `switch` instead of a `light` through the
overrides file (#254), heating actuators use the set-point range from the LXP
file (#282), entities that stay available during the 4-hour gateway refresh
(#300), and a round of fixes for uploads, discovery, the health endpoint and
logged credentials. Install it in HACS with beta versions shown. Latest
stable:
[v1.2.4](https://github.com/phismith91/luxorliving/releases/tag/v1.2.4).
<!-- RELEASE_NOTES_END -->

## Installation

**You need:** a LUXORliving IP1 gateway, the `.lxp` project file from LUXORplug,
and Home Assistant 2026.4.4 or newer.

**With HACS:**

1. Open HACS, then ⋮ → Custom repositories.
2. Add `https://github.com/phismith91/luxorliving` as an Integration.
3. Download **LUXORliving** and restart Home Assistant.

**Manually:** download `luxor_living.zip` from the
[latest release](https://github.com/phismith91/luxorliving/releases), unpack it
into `config/custom_components/luxor_living` and restart Home Assistant.

## Configuration

Go to Settings → Devices & Services → Add Integration → **LUXORliving**. The
setup asks for:

| Field               | Description                                                                                                                             |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| LXP project file    | The `.lxp` file exported from LUXORplug, chosen with the file picker.                                                                   |
| Gateway IP address  | IP address of the IP1 gateway, for example `192.168.1.3`.                                                                               |
| Username / password | REST API credentials of the gateway. Only asked for with `Tunneling`; `Routing` needs no credentials. The username defaults to `admin`. |
| Connection type     | `Tunneling` (recommended) or `Routing`.                                                                                                 |

Home Assistant stores the password in its config-entry storage and the
integration does not log it.

To change the project file later, use **Reconfigure** on the integration.
Entities that no longer exist in the new file stay in the registry until you
delete them.

You can add several gateways. Each one is its own configuration entry.

Options (Settings → Devices & Services → LUXORliving → Configure):

| Option            | Description                                                                                                                                                                                                                                                                          |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Refresh interval  | How often the coordinator refreshes. It does not read the KNX bus, see [Data updates](#data-updates).                                                                                                                                                                                |
| Discovery timeout | How long to wait for group address answers at startup. Raise it on slow networks.                                                                                                                                                                                                    |
| Log level         | Set to `debug` when you report a problem.                                                                                                                                                                                                                                            |
| Allow diagnostics | Includes gateway state and entity details in the diagnostics download. Passwords are always redacted.                                                                                                                                                                                |
| Simulation mode   | Accepts commands but sends no KNX telegrams. For testing automations without hardware.                                                                                                                                                                                               |
| Push webhook      | Receives state updates from an external forwarder at `/api/luxor_living/push`. Authentication is `token`, `bearer` or `hmac`; requests without valid credentials are rejected. See the [Advanced Guide](https://github.com/phismith91/luxorliving/blob/main/docs/ADVANCED_GUIDE.md). |

## Supported devices

Tested with real hardware:

| Device                                     | Function                        | Home Assistant platform                                             |
| ------------------------------------------ | ------------------------------- | ------------------------------------------------------------------- |
| S 4 / S 8 / S 16                           | Switching actuator              | `light` (or `switch` through an [override](#overrides))             |
| D 2 / D 4                                  | Dimming actuator                | `light` (with brightness)                                           |
| J 4 / J 8                                  | Blind / shutter actuator        | `cover` (position and tilt)                                         |
| H 6                                        | Heating actuator                | `climate` (setpoint and valve)                                      |
| RTR 718                                    | Room thermostat                 | `climate` (setpoint and current temperature)                        |
| B 6                                        | Binary input module, 6 channels | `binary_sensor`                                                     |
| Weather station                            | Multi-sensor                    | `sensor` (temperature, wind, brightness) and `binary_sensor` (rain) |
| Motion detectors, window and door contacts | Binary input                    | `binary_sensor`                                                     |

The integration also creates a connection health `binary_sensor`. With several
gateways it is shared, see
[#268](https://github.com/phismith91/luxorliving/issues/268).

Not supported or not tested yet: scene actuators (no role mapping in the LXP
file), multi-gang switches with mixed functions, KNX-RF devices, energy metering
actuators. If a device works or fails for you, please
[open an issue](https://github.com/phismith91/luxorliving/issues).

## Overrides

The integration builds its entities from your `.lxp` file. An optional file
named `luxor_living_overrides.yaml` (or `.json`) in your Home Assistant
configuration folder, next to `configuration.yaml`, adds to or adjusts that. You
do not need it for a normal setup. Reload the integration after you change it.

Two examples:

```yaml
# Make a switching channel a switch (for example a socket) instead of a light
actuators:
  - device_name: "Cellar"
    channel: 1 # as LUXORplug shows it, the first channel is 1
    platform: switch
    device_class: outlet
    name: "Utility Socket"

# Add a sensor that is not in the LXP file
sensors:
  - name: "Outdoor temperature"
    device_name: "Weather station"
    device_id: "weather_station"
    role: Temperature
    address: "5/0/2"
    unit: "°C"
```

All keys, a complete example file and the effect on entity IDs are in the
[Advanced Guide](https://github.com/phismith91/luxorliving/blob/main/docs/ADVANCED_GUIDE.md#overrides).

## Actions

| Action                       | What it does                                                                                                                            |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `luxor_living.reload`        | Reloads the integration without restarting Home Assistant. Optional `entry_id` limits it to one gateway.                                |
| `luxor_living.list_entities` | Lists the entity IDs the integration created. Optional `entry_id` and `platform` filter the result. Useful when you update automations. |

## Data updates

The integration does not poll the KNX bus. Each entity reads its status address
once when it is added, and after that state arrives as KNX telegrams from the
gateway. The refresh interval only sets how often the coordinator refreshes.

If the connection drops, the integration reconnects. Telegrams that were sent
during the outage are not read again. An entity can therefore show an old value
until the next telegram arrives for it.

## Known limitations

- The gateway uses a self-signed certificate and an old cipher. The integration
  therefore does not verify the certificate. The hardware cannot use a custom
  CA.
- Devices that the LXP file describes without wired group addresses, such as
  RF-only devices, may not produce entities.
- Entity detection for multi-gang switches relies on datapoint heuristics and
  can misidentify channels.

## Troubleshooting

| Problem                              | What to try                                                                                                                                  |
| ------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------- |
| The integration does not load        | Open Settings → System → Logs and filter for `luxor_living`.                                                                                 |
| The gateway is unreachable           | Check the IP address. `Tunneling` needs port 443 (REST API) and port 3671 (KNX/IP) reachable from Home Assistant, `Routing` needs 3671 only. |
| Tunneling fails                      | Check the gateway credentials and port 443, or try `Routing`.                                                                                |
| Entities are missing after a restart | Raise **Discovery timeout** in the options.                                                                                                  |
| Entities are not created             | Check that the LXP file contains group addresses, then upload it again.                                                                      |

For a bug report, set the log level to `debug`, reproduce the problem and attach
the log (and the diagnostics download if you enabled it). More in the
[User Guide](https://github.com/phismith91/luxorliving/blob/main/docs/USER_GUIDE.md).

## Removing the integration

1. Go to Settings → Devices & Services → LUXORliving → ⋮ → **Delete**.
2. Home Assistant removes the entities and the configuration entry.
3. If you installed with HACS, open HACS → LUXORliving → **Remove**.

## Documentation

**Using the integration**

- [User Guide](https://github.com/phismith91/luxorliving/blob/main/docs/USER_GUIDE.md):
  setup, entities, troubleshooting
- [Automations](https://github.com/phismith91/luxorliving/blob/main/docs/AUTOMATIONS.md)
  and
  [Dashboard examples](https://github.com/phismith91/luxorliving/blob/main/docs/DASHBOARD_EXAMPLES.md)

**Going further**

- [Advanced Guide](https://github.com/phismith91/luxorliving/blob/main/docs/ADVANCED_GUIDE.md):
  push webhook, overrides, tuning
- [Reference](https://github.com/phismith91/luxorliving/blob/main/docs/REFERENCE.md):
  every option and behaviour
- [Sensor platform](https://github.com/phismith91/luxorliving/blob/main/docs/SENSOR_PLATFORM.md):
  how sensors are detected

**Contributing**

- [How to contribute](https://github.com/phismith91/luxorliving/blob/main/CONTRIBUTING.md):
  one topic per pull request, review and release rules
- [Developer Guide](https://github.com/phismith91/luxorliving/blob/main/docs/DEVELOPER_GUIDE.md),
  [Architecture overview](https://github.com/phismith91/luxorliving/blob/main/docs/ARCHITECTURE_OVERVIEW.md),
  [Tests](https://github.com/phismith91/luxorliving/blob/main/docs/TESTS.md)
- [Release operations](https://github.com/phismith91/luxorliving/blob/main/docs/RELEASE_OPERATIONS.md)
  and
  [Incident response runbook](https://github.com/phismith91/luxorliving/blob/main/docs/INCIDENT_RESPONSE_RUNBOOK.md)
  are for maintainers
- [Changelog](https://github.com/phismith91/luxorliving/blob/main/CHANGELOG.md)

## Support

Found a bug? [Open an issue](https://github.com/phismith91/luxorliving/issues).
For security issues see
[SECURITY.md](https://github.com/phismith91/luxorliving/blob/main/SECURITY.md).

[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20me%20a%20coffee-Donate-FFDD00?style=flat-square&logo=buymeacoffee)](https://buymeacoffee.com/philsmith91)

## License

[MIT](https://github.com/phismith91/luxorliving/blob/main/LICENSE). Built with
[xknx](https://github.com/XKNX/xknx) for
[Theben LUXORliving](https://www.theben.de/).
