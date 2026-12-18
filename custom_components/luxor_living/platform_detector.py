"""Platform detection for KNX datapoint roles.

This module is responsible for detecting the appropriate Home Assistant platform
from KNX datapoint roles (e.g., "OnOff" → Light, "Temperature" → Sensor).

Extracted from EntityMapper to follow Single Responsibility Principle.
"""

from __future__ import annotations

from homeassistant.const import Platform


class PlatformDetector:
    """Detects Home Assistant platform from KNX datapoint role.

    This class provides mapping from KNX datapoint roles to Home Assistant
    platforms, units of measurement, and device classes.

    Example:
        detector = PlatformDetector()
        platform = detector.detect_platform("OnOff")  # Platform.LIGHT
        unit = detector.get_unit("Temperature")  # "°C"
        device_class = detector.get_device_class("Temperature")  # "temperature"
    """

    # Mapping rules based on datapoint roles
    ROLE_TO_PLATFORM = {
        # Light-related roles
        "OnOff": Platform.LIGHT,
        "SchaltenOnOff": Platform.LIGHT,
        "StatusOnOff": None,  # Status only, paired with control
        "status@OnOff": None,  # Status only
        "Dimmen%": Platform.LIGHT,
        "DimmenRel": None,  # Relative dimming, paired with absolute
        "status@Dim": None,  # Status only
        # Cover-related roles
        "UpDown": Platform.COVER,
        "StepStop": None,  # Paired with UpDown
        "status@UpDown": None,  # Status only
        # Binary sensor roles
        "MasterSlave": Platform.BINARY_SENSOR,
        # Sensor roles (Temperature, Humidity, Pressure, etc.)
        "Temperature": Platform.SENSOR,
        "Humidity": Platform.SENSOR,
        "Pressure": Platform.SENSOR,
        "CO2": Platform.SENSOR,
        "Brightness": Platform.SENSOR,
        "WindSpeed": Platform.SENSOR,
        "RainVolume": Platform.SENSOR,
        "AirQuality": Platform.SENSOR,
        # German role names. ROLE_TO_UNIT and ROLE_TO_DEVICE_CLASS already
        # defined these, but they were missing here, so LUXORplug exports made
        # with the German UI (the common case for this integration) silently
        # dropped the channel instead of creating a sensor entity.
        "Temperatur": Platform.SENSOR,
        "HelligkeitMitte": Platform.SENSOR,
        "HelligkeitLinks": Platform.SENSOR,
        "HelligkeitRechts": Platform.SENSOR,
        "Windgeschwindigkeit": Platform.SENSOR,
        # Climate-related (future)
        "Setpoint": Platform.CLIMATE,
        # KNX scene addresses (DPT 17.001) carry a raw preset number (1–64) that
        # activates a fixed state stored inside the KNX actuator. HA's own scene
        # system is strictly more powerful: scenes can span any entity, include
        # templates, and are managed via the UI. Exposing a KNX "Scene" role as
        # a Platform.SCENE entity would offer no benefit over defining HA scenes
        # that write directly to the relevant light/cover/climate entities.
        # Deliberately set to None so the mapper skips these datapoints cleanly
        # and logs a one-time info message instead of silently dropping them.
        "Scene": None,
        # Theben "actual value" (actual temperature on Taster/iON channels).
        # Deliberately None for now: it is usually the *same* value the channel's
        # climate entity already reports as current_temperature, and the DPT is
        # not confirmed per device type, so mapping it would create duplicate
        # entities with a guessed unit. Listing it here marks it as known, which
        # is what stops it being reported as an unknown role.
        "Istwert": None,
        # "StatusHöhe%" is the cover height status (0-100 %) reported alongside
        # UpDown. The cover entity already tracks its position from its own
        # UpDown/position datapoints, so this status channel creates no extra
        # entity -- but naming it here stops it being reported as an unknown
        # role, which is what buried the genuine gaps in the log.
        "StatusHöhe%": None,
        # Generic
        "ZentralAus": None,  # Central off, not an entity
        "Panik": None,  # Panic mode, not an entity
    }

    # Unit of measurement mapping for sensor roles
    ROLE_TO_UNIT = {
        "Temperature": "°C",
        "Temperatur": "°C",  # German variant
        "Humidity": "%",
        "Pressure": "hPa",
        "CO2": "ppm",
        "Brightness": "lx",
        "HelligkeitMitte": "lx",  # German variant
        "HelligkeitLinks": "lx",
        "HelligkeitRechts": "lx",
        "WindSpeed": "m/s",
        "Windgeschwindigkeit": "km/h",  # German variant, km/h as per Wetterstation
        "RainVolume": "mm",
        "AirQuality": "ppm",
    }

    # Sensor device class mapping
    ROLE_TO_DEVICE_CLASS = {
        "Temperature": "temperature",
        "Temperatur": "temperature",  # German variant
        "Humidity": "humidity",
        "Pressure": "pressure",
        "CO2": None,  # No standard device class for CO2
        "Brightness": "illuminance",
        "HelligkeitMitte": "illuminance",  # German variant
        "HelligkeitLinks": "illuminance",
        "HelligkeitRechts": "illuminance",
        "WindSpeed": "wind_speed",
        "Windgeschwindigkeit": "wind_speed",  # German variant
        "RainVolume": "precipitation",
        "AirQuality": None,
    }

    def detect_platform(self, role: str) -> Platform | None:
        """Detect Home Assistant platform from KNX datapoint role.

        Args:
            role: KNX datapoint role (e.g., "OnOff", "Temperature", "Dimmen%")

        Returns:
            Platform enum if role maps to a platform, None otherwise.
            None is returned for:
            - Status-only roles (e.g., "StatusOnOff", "status@OnOff")
            - Paired roles (e.g., "DimmenRel", "StepStop")
            - Special roles (e.g., "ZentralAus", "Panik")
            - Unknown roles

        Example:
            >>> detector = PlatformDetector()
            >>> detector.detect_platform("OnOff")
            <Platform.LIGHT: 'light'>
            >>> detector.detect_platform("Temperature")
            <Platform.SENSOR: 'sensor'>
            >>> detector.detect_platform("StatusOnOff")
            None
        """
        return self.ROLE_TO_PLATFORM.get(role)

    def get_unit(self, role: str) -> str | None:
        """Get unit of measurement for sensor role.

        Args:
            role: KNX datapoint role (e.g., "Temperature", "Humidity")

        Returns:
            Unit of measurement string or None if role has no unit.

        Example:
            >>> detector = PlatformDetector()
            >>> detector.get_unit("Temperature")
            '°C'
            >>> detector.get_unit("Humidity")
            '%'
            >>> detector.get_unit("OnOff")
            None
        """
        return self.ROLE_TO_UNIT.get(role)

    def get_device_class(self, role: str) -> str | None:
        """Get Home Assistant device class for sensor role.

        Args:
            role: KNX datapoint role (e.g., "Temperature", "Humidity")

        Returns:
            Device class string or None if role has no device class.

        Example:
            >>> detector = PlatformDetector()
            >>> detector.get_device_class("Temperature")
            'temperature'
            >>> detector.get_device_class("Brightness")
            'illuminance'
            >>> detector.get_device_class("CO2")
            None
        """
        return self.ROLE_TO_DEVICE_CLASS.get(role)
