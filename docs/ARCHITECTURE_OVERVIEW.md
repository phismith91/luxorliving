---
description:
  System architecture overview for LUXORliving Home Assistant integration
---

# Architecture Overview

How the integration is built and how data moves through it. For the reasons
behind the design see [Architecture Decisions](ARCHITECTURE_DECISION.md); for
the code layout and workflows see the [Developer Guide](DEVELOPER_GUIDE.md).

## Overview

```
Home Assistant
┌──────────────────────────────────────────────────────────────┐
│  luxor_living                                                │
│                                                              │
│  config_flow ──► __init__ (setup) ──► LXPParser              │
│                        │                  │                  │
│                        │             EntityMapper ──► MappedEntity[]
│                        ▼                  │                  │
│                  KNXGateway ◄─────────────┘                  │
│                   ▲      │                                   │
│        commands   │      │  telegrams (listeners)            │
│                   │      ▼                                   │
│   platforms: light · cover · climate · sensor · binary_sensor│
│                   ▲                                          │
│        Coordinator (state cache)      HTTP views:            │
│                                       /health  /push         │
│        PushClient (optional WebSocket) ──► KNXGateway        │
└───────────────────┬──────────────────────────────────────────┘
                    │ REST API (HTTPS 443, Tunneling only)
                    │ KNX/IP (3671)
                    ▼
              IP1 gateway (BAOS 777) ──► KNX bus
```

The integration reads a LUXORplug project file once to learn which devices and
group addresses exist. At runtime it talks KNX/IP to the gateway through xknx.
The gateway's REST API is used only to log in and to enable tunneling.

## Modules

**Setup and configuration**

- `config_flow.py`: setup, reconfigure (new LXP file), reauthentication and the
  options flow.
- `__init__.py`: wires everything at setup, registers the HTTP views and the
  domain actions `reload` and `list_entities`, and tears down on unload.
- `repairs.py`: repair flow when the gateway rejects the credentials.

**Entity creation**

- `lxp_parser.py`: parses the `.lxp` file (XML, through `defusedxml`).
- `entity_mapper.py`: turns devices and datapoints into `MappedEntity` objects.
- `platform_detector.py`: maps a datapoint role to a platform, unit and device
  class.
- `override_handler.py`, `overrides.py`: the optional overrides file.

**Runtime**

- `knx_gateway.py`: the connection. It logs in over REST, enables tunneling,
  starts xknx, sends and receives telegrams, and keeps the connection healthy
  (see [Connection handling](#connection-handling)).
- `rest_client.py`: the BAOS REST API client (login, tunneling control).
- `coordinator.py`: a passive state cache that implements the Home Assistant
  `DataUpdateCoordinator` interface. It never reads the bus.
- `entity.py`: base class for all entities (device info, availability).
- `light.py`, `cover.py`, `climate.py`, `sensor.py`, `binary_sensor.py`: the
  platforms.
- `push_view.py`, `push_client.py`: optional external state updates over HTTP or
  WebSocket.

**Resilience and diagnostics**

- `circuit_breaker.py`: circuit breaker around enabling tunneling and the KNX
  connection setup (closed, open, half-open).
- `health_view.py`: the `/api/luxor_living/health` endpoint.
- `diagnostics.py`: the Home Assistant diagnostics download.

## Data flow

### Startup

1. The user adds the integration and uploads an `.lxp` file. `config_flow.py`
   validates the file and, for Tunneling, the credentials.
2. `async_setup_entry` parses the file with `LXPParser` and builds the
   `MappedEntity` list with `EntityMapper` (applying the overrides file).
3. `KNXGateway.async_setup` connects. With Tunneling it logs in over REST,
   releases stale tunneling sessions, enables tunneling and starts xknx. With
   Routing it starts xknx directly.
4. The coordinator is created and the platforms are set up.
5. Each entity registers a telegram listener for its group addresses and reads
   its status address once (`async_read_group_address`). Reads are spaced out so
   they do not overload the gateway.

### State updates

State arrives as KNX telegrams. There is no periodic read of the bus.

```
KNX device ──► IP1 ──► xknx ──► KNXGateway._telegram_received_callback
                                        │
                                        ▼
                               registered entity listeners
                                        │
                                        ▼
                         entity updates its state and writes it to HA
```

The same path handles values from the push endpoint and the WebSocket client:
`process_incoming_value` converts the value and calls the same listeners.

The coordinator's `scan_interval` is only the refresh interval of the Home
Assistant coordinator object. `_async_update_data` returns the cache and sends
no read requests. After a connection outage, telegrams that were sent while the
connection was down are not read again (tracked in
[#269](https://github.com/phismith91/luxorliving/issues/269)).

### Commands

```
HA service call ──► entity ──► KNXGateway.async_send_telegram ──► xknx ──► IP1 ──► KNX bus
```

Lights are rate limited (5 commands in one second per entity).

## Connection handling

`KNXGateway` contains the logic that keeps the tunnel usable, because the IP1
has few tunneling slots and can lock up when stale sessions pile up (see
[#141](https://github.com/phismith91/luxorliving/issues/141)):

- **Session refresh:** every 4 hours it logs in again so the gateway's session
  table stays clean.
- **Reconnect:** on a connection change xknx reconnects; the gateway renews the
  REST session and tunneling. Repeated disconnects inside a short window force a
  full refresh.
- **Zombie watchdog:** every 30 seconds it checks xknx's error counter. If at
  least 5 new confirmation errors appear in one check window while the tunnel
  still reports connected, it forces a full reconnect, even if other traffic
  succeeds. After a reconnect it waits 5 minutes before it can trigger again.
- **Read pacing:** initial reads and reads after recovery are spaced out and
  slowed down further after a reconnect.
- **Repair issue:** a failed refresh is retried with backoff (60 s, doubling, up
  to 300 s). Only after 3 consecutive failures does a repair issue appear. It is
  removed as soon as a refresh succeeds or the retry loop ends.

## Design decisions

1. **LXP file as the source of truth.** The `.lxp` file lists every device,
   channel and group address. The integration does not use the ETS project. It
   is the primary source. The one addition is sensor discovery: a group address
   that is not in the LXP and sends at least 3 stable float values (DPT 9)
   within 10 minutes becomes a sensor. Discovered sensors are stored and loaded
   again at the next start. Push updates can create them too.
2. **Telegrams instead of polling.** Reading every address periodically would
   load the IP1. Entities read once and then follow the telegrams.
3. **REST only for authentication.** The REST API logs in and enables tunneling.
   State and commands use KNX/IP, so latency is low. The REST API maps to BAOS
   datapoints, not to group addresses, so it cannot replace KNX/IP (see the
   decision record).
4. **Dependency injection for the mapper.** `EntityMapper` receives its
   `PlatformDetector` and `OverrideHandler`, which keeps them testable on their
   own.
5. **Circuit breaker.** Repeated failures of the REST calls (enabling tunneling)
   or of the connection setup open the breaker. While it is open, new connection
   attempts are rejected immediately, which lets the gateway recover instead of
   being hammered.

## Security

- The gateway password is stored in the config entry and is never logged. Debug
  logs list header names only, not their values.
- The gateway uses a self-signed certificate and an old cipher. The REST client
  does not verify the certificate. Everything stays inside your own network.
- The push endpoint does not use Home Assistant's authentication. It checks a
  shared secret (`token`, `bearer` or `hmac`) and answers `403` otherwise.
- `.lxp` files are parsed with `defusedxml`.

## Extending

- **New platform:** add `<platform>.py` modelled on `light.py`, add it to
  `PLATFORMS` in `__init__.py`, and map the roles in `PlatformDetector` and
  `EntityMapper`.
- **New role or unit:** extend the tables in `platform_detector.py`. The
  [Sensor Platform](SENSOR_PLATFORM.md) page lists the current roles. When you
  change a role, unit or option name, also update the documents and the
  changelog.
- **Overrides:** see the [Advanced Guide](ADVANCED_GUIDE.md).

## Tests

Unit tests cover the parser, the mapper and the platform detector. Entity and
config-flow tests use Home Assistant's test harness. `tests/e2e/` runs a device
matrix from LXP file to entities with golden files, and a fuzz test feeds
malformed `.lxp` files to the importer. [Tests](TESTS.md) explains the tiers and
the mutation baseline.
