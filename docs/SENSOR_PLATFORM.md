# Sensor Platform Documentation

## Overview

The Sensor platform in LUXORliving provides automatic detection and integration
of float/string-based sensor values from KNX devices.

**Supported sensor types:**

- Temperature (°C)
- Humidity (%)
- Pressure (hPa)
- CO2 (ppm)
- Brightness/Illuminance (lux)
- Wind Speed (m/s)
- Rain Volume (mm)
- Air Quality (ppm)

## Automatic Entity Generation

Sensors are automatically detected from your LXP project file based on their
configured **role** in LUXORliving.

### Supported Roles

| Role                  | Unit | Device Class  | Example                                |
| --------------------- | ---- | ------------- | -------------------------------------- |
| `Temperature`         | °C   | temperature   | iON4 Sensor, Wetterstation             |
| `Humidity`            | %    | humidity      | Wetterstation                          |
| `Pressure`            | hPa  | pressure      | Wetterstation                          |
| `CO2`                 | ppm  | None          | CO2 Sensor                             |
| `Brightness`          | lux  | illuminance   | Light Sensor                           |
| `WindSpeed`           | m/s  | wind_speed    | Wetterstation                          |
| `Windgeschwindigkeit` | km/h | wind_speed    | Wetterstation (M140, German role name) |
| `RainVolume`          | mm   | precipitation | Wetterstation                          |
| `AirQuality`          | ppm  | None          | Air Quality Sensor                     |

### Detection Logic

The EntityMapper uses the following priority:

1. **Sensor Types First**: Check if any datapoint has a sensor role
   (Temperature, Humidity, etc.)
   - If found → Create Sensor platform entity with proper unit and device class

2. **Binary Control**: Check for binary control signals (OnOff, MasterSlave)
   - If found → Create a Binary Sensor entity

3. **Skip**: No mappable roles found

```python
# Example: How EntityMapper detects sensor types
datapoints = {
    "Temperature": "1/2/3",  # This role triggers Platform.SENSOR
}
# Result: LuxorLivingSensor created with °C unit
```

## Entity Attributes

Each sensor entity includes:

- **native_unit_of_measurement**: Automatically set based on role (°C, %, etc.)
- **device_class**: Set according to Home Assistant standards (temperature,
  humidity, etc.)
- **unique_id**: Derived from the LXP device and the KNX address
- **device_info**: Organized under source device (Wetterstation, iON4-1, etc.)

## State Updates

### Initial State Reading

When a sensor entity is added to Home Assistant it reads its status address
once:

```python
await self._knx_gateway.async_read_group_address(
    self._datapoint_address, is_initial=True
)
```

### Real-time Updates

After that, values arrive as KNX telegrams. Each sensor registers a listener for
its address:

```python
self._knx_gateway.register_listener(
    self._datapoint_address,
    self._on_telegram,  # called with (group_address, value)
)
```

The integration does not read the bus periodically. See
[Architecture Overview](ARCHITECTURE_OVERVIEW.md#state-updates).

## Example: Wetterstation Integration

If your LXP file contains a Wetterstation device with these sensors:

```xml
<Sensor Name="Außentemperatur" ...>
  <Datapoint Role="Temperature" Address="5/1/0" />
</Sensor>
<Sensor Name="Luftfeuchte" ...>
  <Datapoint Role="Humidity" Address="5/1/1" />
</Sensor>
<Sensor Name="Luftdruck" ...>
  <Datapoint Role="Pressure" Address="5/1/2" />
</Sensor>
```

LUXORliving automatically creates:

1. **Sensor: Außentemperatur**
   - Platform: sensor
   - Unit: °C
   - Device class: temperature
   - Value: Updated from KNX address 5/1/0

2. **Sensor: Luftfeuchte**
   - Platform: sensor
   - Unit: %
   - Device class: humidity
   - Value: Updated from KNX address 5/1/1

3. **Sensor: Luftdruck**
   - Platform: sensor
   - Unit: hPa
   - Device class: pressure
   - Value: Updated from KNX address 5/1/2

All organized under **Device: Wetterstation 1**

## Example: iON4/iON8 Temperature Sensors

iON4 and iON8 modules often include temperature sensors:

```xml
<Sensor Name="Temperatur Wohnzimmer" Role="Temperature" ...>
  <Datapoint Role="Temperature" Address="2/1/0" />
</Sensor>
```

Creates:

- **Sensor: Temperatur Wohnzimmer**
  - Under device: iON4-1 or iON8-3
  - Unit: °C
  - Value: Real-time from KNX

## Home Assistant Integration

### Automations

Use sensor values in automations:

```yaml
trigger:
  - platform: numeric_state
    entity_id: sensor.aussentemperatur
    above: 25
action:
  - service: light.turn_off
    entity_id: light.living_room
```

### Templates

Reference in template sensors:

```yaml
template:
  - sensor:
      - name: "Temperatur Celsius"
        unique_id: temp_celsius
        unit_of_measurement: "°C"
        state: "{{ (states('sensor.aussentemperatur') | float(0)) }}"
```

### Climate Integration

Combine with climate entities for thermostat control:

```python
sensor.aussentemperatur  # Outside temperature (sensor platform)
climate.wohnzimmer       # Thermostat with setpoint control (climate platform)
```

## Troubleshooting

### Sensor Not Created

**Possible causes:**

1. **Role not recognized**: Check LXP file for correct role name
   (case-sensitive)
   - ✅ Correct: `Role="Temperature"`
   - ❌ Wrong: `Role="temperature"` or `Role="Temp"`

2. **Datapoint missing**: Ensure sensor has at least one datapoint

   ```xml
   <Sensor Name="...">
     <Datapoint Role="Temperature" Address="..." />  <!-- Required -->
   </Sensor>
   ```

3. **Address format**: Validate group address format (M/L/G or decimal)
   - ✅ Correct: `1/2/3` or `2563`
   - ❌ Wrong: `1.2.3`

### Overrides (Fallback, wenn LuxorPlug keine Rollen/Wirksamkeit setzt)

Wenn LuxorPlug die Sensor-Rollen nicht exportiert (oder `affected="0"` bleibt),
kannst du die Sensor-Erzeugung über eine Override-Datei erzwingen:

Hinweis zu `include_unaffected`:

- Bedeutung: Der Parser nimmt auch Elemente mit `affected="0"` auf
  (normalerweise werden diese ausgelassen).
- Wetterstation: Geräte mit Namen wie „Wetterstation“ werden jetzt automatisch
  berücksichtigt – auch wenn `affected="0"` ist. Du brauchst
  `include_unaffected` hierfür nicht.
- Nutzung: Für andere Spezialfälle weiterhin hilfreich (z. B. wenn ein Sensor
  bewusst auf „nicht wirksam“ steht, aber dennoch aus KNX gelesen werden soll).

- Datei im Home Assistant Config-Verzeichnis anlegen:
  `luxor_living_overrides.yaml` (oder `.json`)
- Beispiel YAML:

```yaml
include_unaffected: true  # optional: Parser nimmt auch affected=0 auf
# map_onoff_to_binary: true  # DEPRECATED since v1.1.7 — no longer needed, all sensor OnOff channels always map to binary_sensor

sensors:
   - name: "Außentemperatur"
      device_name: "Wetterstation 1"
      device_id: "wetterstation_1"
      role: Temperature
      address: "5/1/0"    # M/L/G oder dezimal
   - name: "Luftfeuchte"
      device_name: "Wetterstation 1"
      device_id: "wetterstation_1"
      role: Humidity
      address: "5/1/1"
```

Die Integration lädt die Datei automatisch und legt entsprechende
Sensor-Entities an – auch wenn die LXP-Datei diese nicht als „wirksam“
exportiert.

### State Not Updating

1. **KNX connection**: Verify tunneling/routing is active

   ```bash
   # Check Home Assistant logs
   tail -f ~/.homeassistant/home-assistant.log | grep luxor_living
   ```

2. **Telegram listener**: With debug logging, confirm that telegrams for the
   address arrive (`Received telegram for sensor '<name>' from <address>`)

3. **Device address**: Ensure device is responding on KNX network

## Performance Notes

Initial reads are spaced out so a project with many sensors does not overload
the IP1, so startup time grows with the number of entities. Live updates arrive
as soon as the telegram does.

## Testing

All sensor platform functionality is covered by unit tests:

```bash
pytest tests/test_sensor.py -v

```

## Code Examples

The sensor classes in [`sensor.py`](../custom_components/luxor_living/sensor.py)
show the pattern: `async_added_to_hass` registers the telegram listener and
reads the status address once, and `async_will_remove_from_hass` unregisters the
listener.

## Related Documentation

- [Entity Mapper](../custom_components/luxor_living/entity_mapper.py) - Entity
  detection logic
