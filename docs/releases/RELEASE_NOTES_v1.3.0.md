# Release Notes — v1.3.0

Release candidate, 2026-12-16. Full detail per change in
[CHANGELOG.md](../../CHANGELOG.md#130---2026-12-16).

## Added

- **Switching channels can be a `switch` instead of a `light` (#254)**: add an
  `actuators:` section to `luxor_living_overrides.yaml` to make a channel a
  `switch` (device class `outlet` or `switch`). Match it by `address`, or by
  `device_name`/`device_id` plus `channel`. Dimmers are not affected, and
  nothing changes without the section. The overrides file is explained in the
  [README](../../README.md#overrides).

## Changed

- **Heating actuator range follows the LXP (#282)**: H6, H6 24V, E1 and E1 S RF
  channels use their `minSollwert` and `maxSollwert` from the LXP file instead
  of a fixed 5 to 35 °C. The usual export gives 6 to 32 °C. Other models keep 5
  to 35 °C. With "off", the channel's own minimum is sent as set point.

## If you switch a channel

A channel you declare a `switch` gets a **new entity ID** (`switch.…` instead of
`light.…`). Point dashboards, automations, scripts and voice assistant routines
at the new entity, because `light.turn_off` no longer reaches it. The old
`light` entry is removed at the next start. Remove the entry from the file and
the channel is a light again.

## Please test

- Install it in HACS with beta versions shown, then restart Home Assistant.
- Without an `actuators:` section nothing should change.
- With one: the channel shows up as a switch, switches on and off, and follows a
  wall switch. The old light is gone.
- Heating: the slider range of your climate entity should match the lower and
  upper limit you set in LUXORplug. If it does not, please tell us the values.
