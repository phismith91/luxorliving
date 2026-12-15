# Release Notes — v1.2.4

Release candidate, 2026-12-15. Full detail per change in
[CHANGELOG.md](../../CHANGELOG.md#124---2026-12-15).

## Fixed

- **Weather station M140 is imported automatically (#258)**: wind (km/h), rain
  (`binary_sensor`), temperature and the three brightness values now appear
  without any setup. If you added the station by hand through
  `luxor_living_overrides.yaml` or template sensors, you can remove those. The
  new entities have different IDs, so point dashboards and automations at them.
- **Wind speed has the `wind_speed` device class (#265)**: Home Assistant can
  now offer it as a wind sensor and convert the unit. Value and unit are
  unchanged.
- **Services `reload` and `list_entities` work with several gateways**: they are
  registered once and take an optional `entry_id`. `list_entities` shows the
  real entity IDs.
- **A failed session refresh no longer leaves entities unavailable for hours**:
  it retries with backoff (60 s up to 5 min). After 3 failed attempts a Repairs
  notice appears; it disappears once the refresh succeeds. The connection flag
  now follows the real tunnel state.
- **A malformed number in the LXP file no longer aborts the whole import**: the
  value is replaced by its default and logged as a warning.
- **Debug logs no longer contain response header values.**

## Changed

- `scan_interval` is the refresh interval of the Home Assistant coordinator, not
  a KNX polling interval. States still arrive as KNX telegrams. The option stays
  and the docs and `manifest.json` (`iot_class: local_push`) now say so.
- The documentation is checked against the code, and there is one documented
  release procedure.

## Please test

- Update through HACS with "Pre-releases" enabled and restart Home Assistant.
- Entities load, lights keep their state, and the log has no new errors.
- With an M140 weather station: wind, rain, temperature and brightness appear.
- If a gateway restart or network drop happens, entities should recover and no
  Repairs notice should stay.
