# Release Notes — v1.3.0

Release candidate 4, 2026-12-22. Full detail per change in
[CHANGELOG.md](../../CHANGELOG.md#130---2026-12-22).

## Added

- **Switching channels can be a `switch` instead of a `light` (#254)**: add an
  `actuators:` section to `luxor_living_overrides.yaml` to make a channel a
  `switch` (device class `outlet` or `switch`). Match it by `address`, or by
  `device_name`/`device_id` plus `channel`, where `channel` is the number
  LUXORplug and the device label show (the first channel is `1`). The device page
  shows the `device_id` as "Model ID". Dimmers are not affected, and nothing
  changes without the section. The overrides file is explained in the
  [README](../../README.md#overrides).

## Changed

- **Heating actuator range follows the LXP (#282)**: H6, H6 24V, E1 and E1 S RF
  channels use their `minSollwert` and `maxSollwert` from the LXP file instead
  of a fixed 5 to 35 °C. The usual export gives 6 to 32 °C. Other models keep 5
  to 35 °C. With "off", the channel's own minimum is sent as set point.

## Fixed

- Your entities no longer go unavailable for a moment every 4 hours (#300). The
  integration renews its gateway session on a timer, and the gateway drops the
  tunnel for that moment. Entities now stay available while it happens. A real
  outage is still shown, a few seconds later.
- The push webhook reads your saved options before the entry data. A token or
  method you changed in the options now applies.
- The health endpoint reports `timestamp` as a date and time (ISO 8601). If you
  read that field in a monitoring tool, you see a different format.
- The log hint for an `actuators:` entry that matches nothing says that only
  light and switch channels are checked.
- A broken overrides file (a YAML error, or an unusable `actuators:` entry) no
  longer deletes your switch entities. Nothing is removed from the entity
  registry until the file is fixed, and the log says why.
- The push webhook accepts the `token` method when you never saved the options,
  as the options form shows.
- Two LXP uploads close together no longer overwrite each other's file.
- The health endpoint lists the configured gateways and reports a disconnected
  one.
- Every auto-discovered sensor is saved, not only the first. Saving one no
  longer restarts the gateway connection a second time.
- A file that is not XML, or names an unknown encoding, shows "invalid LXP file"
  instead of an unknown error. A rejected upload or an unreadable file shows an
  error instead of crashing the dialog.
- An unreachable gateway shows "cannot connect" during setup and
  re-authentication, not "invalid credentials".
- A failed start releases the gateway session before Home Assistant retries.
- The push endpoint answers malformed requests and non-ASCII credentials with a
  client error, not 500.
- The push client waits before it reconnects after the server closed the
  connection.

## Security

- The health endpoint needs an administrator token. If you read it from a
  monitoring tool, use a long-lived token of an administrator.
- Diagnostics and logs no longer contain credentials from `push_ws_url`.
- XML is always parsed with `defusedxml`; the unsafe fallback is gone.
- The release workflow rejects tag names with shell syntax, and third-party
  actions are pinned to a commit.

## If you switch a channel

A channel you declare a `switch` gets a **new entity ID** (`switch.…` instead of
`light.…`). Point dashboards, automations, scripts and voice assistant routines
at the new entity, because `light.turn_off` no longer reaches it. The old
`light` entry is removed at the next start. Remove the entry from the file and
the channel is a light again.

**If you tried rc.1 or rc.2:** `channel` counted from 0 there, so `channel: 1`
selected the second channel. It now counts from 1 as in LUXORplug. Add 1 to the
`channel` of every entry you wrote for rc.1 or rc.2, then restart.

## Please test

- Watch the entities across the 4-hour session refresh (the log says "Proactive
  session refresh"). They should stay available, and automations on them should
  still run.
- Install it in HACS with beta versions shown, then restart Home Assistant.
- Without an `actuators:` section nothing should change.
- With one: the channel shows up as a switch, switches on and off, and follows a
  wall switch. The old light is gone.
- With a `channel:` entry from rc.1 or rc.2: after adding 1, the entry matches
  the channel you meant. The log warns about entries that match nothing.
- Health endpoint: call it with an administrator token; without one it answers
  with an error.
- Heating: the slider range of your climate entity should match the lower and
  upper limit you set in LUXORplug. If it does not, please tell us the values.
