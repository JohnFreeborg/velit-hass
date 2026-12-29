"""DataUpdateCoordinator implementations for Velit heater and AC devices.

Both coordinators share a common base that handles connection lifecycle and
temperature unit detection. Subclasses override _async_poll() to issue the
device-specific queries and return a data dict.

Temperature unit detection (on first connect):
  Query the device's current setpoint. If the value falls in 16–30 it is in
  Celsius mode; 61–86 means Fahrenheit. Anything else falls back to the HA
  system unit preference (hass.config.units.temperature_unit). The detected
  unit is stored and used for all subsequent SET commands and sensor decoding.
  We never send a value that would flip the device's display unit.
"""

from __future__ import annotations

import logging
import time
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from abc import abstractmethod
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .ac_client import VelitACClient
from .const import (
    CONF_POLL_INTERVAL,
    CONF_SELF_HEAL_ALT_DELTA,
    CONF_SELF_HEAL_ALTITUDE,
    CONF_SELF_HEAL_ENABLED,
    CONF_SELF_HEAL_HOURS,
    CONF_SELF_HEAL_MIN_HOLD,
    CONF_SELF_HEAL_REF_DELTA,
    CONF_SELF_HEAL_REF_ENTITY,
    DOMAIN,
    SELF_HEAL_ALT_DELTA_FT,
    SELF_HEAL_ALT_DELTA_M,
    SELF_HEAL_HOURS_DEFAULT,
    SELF_HEAL_MIN_HOLD_DEFAULT,
    SELF_HEAL_REF_DELTA_C,
    SELF_HEAL_REF_DELTA_F,
    HEATER_CMD_QUERY_STATE_1,
    HEATER_CMD_QUERY_STATE_2,
    HEATER_CMD_SET_THERMOSTAT_TEMP,
    HEATER_CMD_GET_FIRMWARE_VERSION,
    AC_CMD_ONOFF_STATE,
    AC_CMD_OPERATION_MODE,
    AC_CMD_THERMOSTAT_TEMP,
    AC_CMD_FAN_SPEED,
    AC_CMD_INLET_AIR_TEMP,
    AC_CMD_FAULT
)
from .heater_client import VelitHeaterClient
from .packet_utils import fahrenheit_to_celsius

_LOGGER = logging.getLogger(__name__)

POLL_INTERVAL_DEFAULT = 30  # seconds
_ACTIVE_POLL_INTERVAL = timedelta(seconds=5)
# Number of consecutive poll failures tolerated before entities go unavailable.
# A single BLE notification timeout is common during active device operations
# and should not immediately surface as "unavailable" in the UI.
_POLL_FAILURE_TOLERANCE = 2

# Version value (func 0x6A) the heater sends before it is ready to report the
# real one, seen shortly after connecting.
_FIRMWARE_NOT_READY = 0xFFFF

# Machine states that warrant faster polling — device is mid-transition.
# Settled states: 0 (Standby), 1 (Normal), 3 (Overtemp Standby). Overtemp Standby
# is the thermostat idling the burner at setpoint and can last 40+ minutes
# (observed 2026-10-17), so polling it at 5s only adds BLE load.
# Actual device behaviour during cleaning and cooldown must be validated on hardware.
_ACTIVE_MACHINE_STATES = {2, 4, 5}  # Cooling Down, Cleaning, Clean Complete

# Setpoint ranges used to infer whether the device is in Celsius or Fahrenheit mode.
# These ranges are non-overlapping so the unit can be determined unambiguously.
# Confirmed hardware range: 4–37°C / 40–99°F (firmware 3.26 and 3.8, 2026-04-02).
_CELSIUS_SETPOINT_MIN = 4
_CELSIUS_SETPOINT_MAX = 37
_FAHRENHEIT_SETPOINT_MIN = 40
_FAHRENHEIT_SETPOINT_MAX = 99

# Maximum plausible altitude per unit. Values above these indicate an
# uninitialized or garbage sensor reading and are reported as None.
# Bounds are deliberately generous (well above Everest) to avoid masking
# legitimate high-altitude use while still filtering device startup glitches.
_MAX_ALTITUDE_M = 9000   # metres — above Everest (8849 m)
_MAX_ALTITUDE_FT = 30000 # feet   — above Everest (29032 ft)

# Error 16 self-heal (opt-in). The heater shows Error 16 on its LCD without
# reporting it over BLE; while it is up, the inlet reading stops changing
# (voltage and altitude stay live). Re-sending the current setpoint clears it.
# A freeze is inferred from the inlet holding still in Standby or Overtemp
# Standby, confirmed by time, an optional reference sensor, or an altitude
# change.
_SELF_HEAL_MIN_GAP_S = 3600       # never re-send more than once an hour
# Standby and Overtemp Standby. In Overtemp Standby the heater relights from
# the inlet reading, so a frozen inlet can keep it from restarting.
_SELF_HEAL_STATES = (0, 3)
# Thresholds are compared as exact fractions in the user's unit. Only
# differences are compared, so unit offsets drop out and conversions are
# exact scale factors (a temperature step of 1 °F is exactly 5/9 °C; the
# international foot is exactly 0.3048 m).
_TEMP_STEP_IN_C = {
    UnitOfTemperature.CELSIUS: Fraction(1),
    UnitOfTemperature.KELVIN: Fraction(1),
    UnitOfTemperature.FAHRENHEIT: Fraction(5, 9),
}
_M_PER_FT = Fraction(3048, 10000)

# Heater fault codes from protocol V1.02.
HEATER_FAULT_CODES: dict[int, str] = {
    0: "No Fault",
    1: "Ignition Failure",
    2: "Abnormal Flame Out",
    3: "Voltage Deviation",
    4: "Heat Exchanger Temp Anomaly",
    5: "Ignition Sensor Fault",
    6: "Outlet Temp Sensor Fault",
    7: "Fuel Pump Fault",
    8: "Fan Fault",
    9: "Inlet Temp Sensor Fault",
    10: "Glow Plug Fault",
    11: "Operating Ambient Temp Anomaly",
    12: "Altitude Out of Range",
    13: "Fan Blockage Fault",
    14: "CO Pollution Exceeded",
    15: "LIN Communication Fault",
}

# Heater machine states from Query 1 response (offset 3 of data payload).
HEATER_MACHINE_STATES: dict[int, str] = {
    0: "Standby",
    1: "Normal",
    2: "Cooling Down",
    3: "Overtemp Standby",
    4: "Cleaning",
    5: "Clean Complete",
}


def _exact(value) -> Fraction | None:
    """Parse a state string or option value exactly; None if not a finite number."""
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return Fraction(number) if number.is_finite() else None


def _validate_altitude(raw: int, unit: str) -> int | None:
    """Return raw altitude if plausible, else None.

    Filters the 0xFFFF unavailable sentinel and values above a generous
    ceiling that no camping heater could realistically report. Startup glitches
    sometimes produce large non-sentinel values before the sensor initialises.
    """
    if raw == 0xFFFF:
        return None
    max_alt = _MAX_ALTITUDE_FT if unit == UnitOfTemperature.FAHRENHEIT else _MAX_ALTITUDE_M
    return raw if raw <= max_alt else None


class _VelitBaseCoordinator(DataUpdateCoordinator):
    """Shared base for Velit coordinators.

    Manages connect/disconnect lifecycle and temperature unit detection.
    Subclasses implement _async_poll() to issue device-specific queries.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        name: str,
    ) -> None:
        poll_seconds = entry.options.get(CONF_POLL_INTERVAL, POLL_INTERVAL_DEFAULT)
        super().__init__(
            hass,
            _LOGGER,
            name=name,
            update_interval=timedelta(seconds=poll_seconds),
            always_update=False,
        )
        self._entry = entry
        self._address: str = entry.data["address"]
        self.domain = DOMAIN
        self._configured_interval = timedelta(seconds=poll_seconds)
        # Detected on first connect — preserved for the lifetime of the entry.
        self.temp_unit: str = UnitOfTemperature.CELSIUS
        # Prime pump state — owned by VelitHeaterFuelPrimingSwitch, read by the
        # countdown sensor. Stored here so both entities share it without coupling.
        self.priming: bool = False
        self.prime_remaining: int = 0
        self._prime_tick_callbacks: list = []
        # Cleaning state — managed by start_cleaning(); cleared here when the
        # device returns to Standby after having been active.
        self.cleaning: bool = False
        self._cleaning_seen_active: bool = False
        self._cleaning_timeout_polls: int = 0
        # Poll failure tolerance — see _async_update_data.
        self._consecutive_failures: int = 0
        self._last_data: dict | None = None
        # Fast polling window armed after any command. Holds 5s interval for N
        # cycles so state transitions are caught quickly without waiting 30s.
        self._post_command_fast_polls: int = 0

    def register_prime_tick(self, callback) -> None:
        """Register a callback to fire on each prime countdown tick."""
        self._prime_tick_callbacks.append(callback)

    def _notify_prime_tick(self) -> None:
        """Notify all registered prime tick listeners (e.g. countdown sensor).

        A listener that has already been removed from HA (e.g. during entry
        unload) must not prevent the remaining listeners from updating.
        """
        for cb in self._prime_tick_callbacks:
            try:
                cb()
            except Exception as exc:
                _LOGGER.debug("Prime tick listener failed: %s", exc)

    def start_cleaning(self) -> None:
        """Mark a cleaning cycle as initiated and reset confirmation tracking."""
        self.cleaning = True
        self._cleaning_seen_active = False
        self._cleaning_timeout_polls = 0

    async def async_connect(self) -> None:
        """Connect the BLE client. Called from async_setup_entry."""
        await self._client.connect()  # type: ignore[attr-defined]

    async def async_disconnect(self) -> None:
        """Disconnect the BLE client. Called from async_unload_entry."""
        await self._client.disconnect()  # type: ignore[attr-defined]

    def _detect_temp_unit(self, setpoint: int) -> str:
        """Infer device temperature unit from the current setpoint value.

        Returns UnitOfTemperature.CELSIUS or FAHRENHEIT. Falls back to the
        HA system unit when the setpoint is outside both known ranges (e.g.
        on first boot or after a fault reset where the value is 0x00).
        """
        if _CELSIUS_SETPOINT_MIN <= setpoint <= _CELSIUS_SETPOINT_MAX:
            return UnitOfTemperature.CELSIUS
        if _FAHRENHEIT_SETPOINT_MIN <= setpoint <= _FAHRENHEIT_SETPOINT_MAX:
            return UnitOfTemperature.FAHRENHEIT
        # Indeterminate — honour whatever the user has configured in HA.
        ha_unit = self.hass.config.units.temperature_unit
        _LOGGER.debug(
            "Setpoint %d outside both unit ranges; falling back to HA system unit %s",
            setpoint,
            ha_unit,
        )
        return ha_unit

    def to_celsius(self, value: float) -> float:
        """Convert a value in the device's active unit to Celsius for HA reporting."""
        if self.temp_unit == UnitOfTemperature.FAHRENHEIT:
            return fahrenheit_to_celsius(value)
        return float(value)

    def _adjust_poll_interval(self, machine_state: int) -> None:
        """Switch to fast polling during active state transitions, restore when settled.

        Also uses fast polling while a cleaning cycle is pending confirmation or
        while the post-command window is active, so state changes after any
        command are caught within seconds rather than 30s.

        Pass machine_state=0 for device types that have no transitional states (AC).
        """
        if self.cleaning or machine_state in _ACTIVE_MACHINE_STATES or self._post_command_fast_polls > 0:
            if self.update_interval != _ACTIVE_POLL_INTERVAL:
                self.update_interval = _ACTIVE_POLL_INTERVAL
            if self._post_command_fast_polls > 0:
                self._post_command_fast_polls -= 1
        elif self.update_interval != self._configured_interval:
            self.update_interval = self._configured_interval

    @abstractmethod
    async def _async_poll(self) -> dict:
        """Issue device queries and return a data dict. Raise UpdateFailed on error."""

    async def _async_update_data(self) -> dict:
        """Called by DataUpdateCoordinator on each poll cycle.

        Tolerates up to _POLL_FAILURE_TOLERANCE consecutive failures before
        marking entities unavailable. On a tolerated failure the last known
        data is returned so the UI stays stable across transient BLE timeouts.
        """
        try:
            data = await self._async_poll()
        except UpdateFailed as exc:
            self._consecutive_failures += 1
            if self._consecutive_failures < _POLL_FAILURE_TOLERANCE and self._last_data is not None:
                _LOGGER.debug(
                    "Poll failed (%d/%d), returning stale data: %s",
                    self._consecutive_failures,
                    _POLL_FAILURE_TOLERANCE,
                    exc,
                )
                return self._last_data
            raise
        except Exception as exc:
            self._consecutive_failures += 1
            if self._consecutive_failures < _POLL_FAILURE_TOLERANCE and self._last_data is not None:
                _LOGGER.debug(
                    "Poll failed (%d/%d), returning stale data: %s",
                    self._consecutive_failures,
                    _POLL_FAILURE_TOLERANCE,
                    exc,
                )
                return self._last_data
            raise UpdateFailed(f"Unexpected error polling {self._address}: {exc}") from exc

        self._consecutive_failures = 0
        self._last_data = data
        self._update_fault_issue(data)
        return data

    def _update_fault_issue(self, data: dict) -> None:
        """Raise or clear a Repairs issue based on the current fault code.

        A repair issue is created when fault_code is non-zero so the user sees
        a prominent alert in Settings → Repairs with the fault description.
        The issue is auto-resolved when the fault clears.
        """
        fault_code = data.get("fault_code", 0)
        issue_id = f"fault_{self._address}"
        device_name = self._entry.data.get("name", self._address)

        if fault_code != 0:
            fault_name = data.get("fault_name", f"Unknown ({fault_code})")
            ir.async_create_issue(
                self.hass,
                self.domain,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key="device_fault",
                translation_placeholders={
                    "device_name": device_name,
                    "fault_name": fault_name,
                    "fault_code": str(fault_code),
                    "fault_code_display": f"E{fault_code:02d}",
                },
                learn_more_url="https://velitcamping.com/pages/velit-heater-error-code-guide",
            )
        else:
            ir.async_delete_issue(self.hass, self.domain, issue_id)


class VelitHeaterCoordinator(_VelitBaseCoordinator):
    """Coordinator for Velit heater devices (protocol V1.02).

    Polls Query 1 (0x0A) for device state and Query 2 (0x0B) for sensor
    readings on each cycle. Temperature unit is detected from the Query 1
    setpoint on first connect.

    Data dict keys:
      fault_code        int     — raw fault code (0 = no fault)
      fault_name        str     — human-readable fault description
      work_mode         int     — 1 = Manual, 2 = Thermostat
      current_gear      int     — 1–5
      set_temp_c        float   — target temperature in Celsius
      set_temp_raw      int     — setpoint byte as the device reports it
      machine_state     int     — raw machine state code
      machine_state_str str     — human-readable machine state
      heater_power_w    int     — heater power in Watts
      fuel_pump_hz      float   — fuel pump frequency in Hz
      voltage_v         float | None  — supply voltage in V (None if unavailable)
      fan_rpm           int | None    — fan speed in RPM (None if unavailable)
      inlet_temp_c      float | None  — inlet temperature in Celsius (None if unavailable)
      casing_temp_c     float | None  — casing temperature in Celsius (None if unavailable)
      outlet_temp_c     float | None  — outlet temperature in Celsius (None if unavailable)
      altitude          int | None    — altitude in device unit (None if unavailable)
      inlet_raw         int     — raw inlet word, for freeze detection
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry, name=f"Velit Heater {entry.data['address']}")
        self._client = VelitHeaterClient(self.hass, self._address)
        self._unit_detected = False
        # Populated on first successful poll via func 0x6A. Exposed as sw_version
        # in DeviceInfo. None until queried; remains None if the query fails.
        self.firmware_version: str | None = None
        # Firmware that does not answer 0x6A would otherwise be re-queried (and
        # re-warned about) on every poll cycle forever.
        self._fw_query_attempts = 0
        # Error 16 self-heal — see _maybe_self_heal.
        self.self_heal_enabled: bool = entry.options.get(CONF_SELF_HEAL_ENABLED, False)
        self._self_heal_window_s: float = (
            float(entry.options.get(CONF_SELF_HEAL_HOURS, SELF_HEAL_HOURS_DEFAULT)) * 3600
        )
        self._self_heal_min_hold_s: float = (
            float(entry.options.get(CONF_SELF_HEAL_MIN_HOLD, SELF_HEAL_MIN_HOLD_DEFAULT)) * 60
        )
        self._self_heal_ref_entity: str | None = entry.options.get(CONF_SELF_HEAL_REF_ENTITY) or None
        self._self_heal_altitude: bool = entry.options.get(CONF_SELF_HEAL_ALTITUDE, False)
        # Thresholds are entered in the HA system unit: °F and ft, or °C and m.
        self._self_heal_unit: str = hass.config.units.temperature_unit
        imperial = self._self_heal_unit == UnitOfTemperature.FAHRENHEIT
        self._self_heal_ref_delta = _exact(entry.options.get(
            CONF_SELF_HEAL_REF_DELTA, SELF_HEAL_REF_DELTA_F if imperial else SELF_HEAL_REF_DELTA_C
        ))
        self._self_heal_alt_delta = _exact(entry.options.get(
            CONF_SELF_HEAL_ALT_DELTA, SELF_HEAL_ALT_DELTA_FT if imperial else SELF_HEAL_ALT_DELTA_M
        ))
        self._self_heal_alt_imperial: bool = imperial
        self._freeze_inlet: int | None = None
        self._freeze_since: float = 0.0
        self._freeze_ref: tuple[Fraction, str] | None = None  # (reading, unit)
        self._freeze_alt_min: int | None = None
        self._freeze_alt_max: int | None = None
        self._last_self_heal_mono: float | None = None
        self.last_self_heal: datetime | None = None
        self.last_self_heal_trigger: str | None = None

    async def _async_query_firmware_version(self) -> None:
        """Query device firmware version via func 0x6A and cache the result.

        Response payload bytes [14:16] encode the version as a big-endian uint16
        decimal integer: e.g. 0x0139 = 313 → "3.13". Confirmed on firmware 3.13
        (single data point — encoding consistent with known decimal-integer convention).
        Logs a warning and leaves firmware_version as None on any failure.
        Gives up after 3 attempts — some firmware never answers 0x6A and
        re-querying every poll cycle only produces log spam. A 0xFFFF reply does
        not count toward that: the heater answers, it just is not ready yet.
        """
        self._fw_query_attempts += 1
        try:
            rsp = await self._client.send_command(HEATER_CMD_GET_FIRMWARE_VERSION, bytes([0x01]))
            if rsp is None or len(rsp.get("data", b"")) < 16:
                _LOGGER.warning("Firmware version query (0x6A) returned no usable response")
                return
            val = int.from_bytes(rsp["data"][14:16], "big")
            if val == _FIRMWARE_NOT_READY:
                self._fw_query_attempts = 0
                _LOGGER.debug("Heater %s: firmware version not ready, asking again next poll", self._address)
                return
            self.firmware_version = f"{val // 100}.{val % 100:02d}"
            _LOGGER.debug("Heater %s: firmware version %s", self._address, self.firmware_version)
        except Exception as exc:
            _LOGGER.warning("Firmware version query (0x6A) failed: %s", exc)
            return
        self._update_device_firmware_version()

    def _update_device_firmware_version(self) -> None:
        """Show the version on the device page.

        HA reads an entity's device_info only when the entity is added, so a
        version learned on a later poll has to be written to the registry.
        """
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(registry, self._entry.entry_id):
            if (DOMAIN, self._address) in device.identifiers:
                registry.async_update_device(device.id, sw_version=self.firmware_version)

    async def _async_update_data(self) -> dict:
        data = await super()._async_update_data()
        self._adjust_poll_interval(data.get("machine_state", 0))
        if self.firmware_version is None and self._fw_query_attempts < 3:
            await self._async_query_firmware_version()
        # Track cleaning cycle completion.
        # Only clear once the device has confirmed it left Standby (cycle started)
        # and then returned to Standby (cycle complete). If the device never leaves
        # Standby within the timeout window, the command was not accepted.
        if self.cleaning:
            machine_state = data.get("machine_state", 0)
            if machine_state != 0:
                self._cleaning_seen_active = True
                self._cleaning_timeout_polls = 0
            elif self._cleaning_seen_active:
                # Returned to Standby after being active — cycle complete.
                self.cleaning = False
                self._cleaning_seen_active = False
                self._cleaning_timeout_polls = 0
            else:
                # Still in Standby — waiting for device to transition.
                self._cleaning_timeout_polls += 1
                if self._cleaning_timeout_polls >= 6:
                    # ~30s at 5s poll rate with no transition — command not accepted.
                    _LOGGER.warning(
                        "Cleaning command not confirmed by device after %d polls — clearing",
                        self._cleaning_timeout_polls,
                    )
                    self.cleaning = False
                    self._cleaning_seen_active = False
                    self._cleaning_timeout_polls = 0
        return data

    async def _async_poll(self) -> dict:
        q1 = await self._client.send_command(HEATER_CMD_QUERY_STATE_1, bytes([0x00]))
        if q1 is None:
            raise UpdateFailed("No response to Query 1 (0x0A)")

        q2 = await self._client.send_command(HEATER_CMD_QUERY_STATE_2, bytes([0x00]))
        if q2 is None:
            raise UpdateFailed("No response to Query 2 (0x0B)")

        data = self._parse(q1["data"], q2["data"])
        # Evaluated here rather than in _async_update_data so only fresh polls
        # count — stale data returned on a tolerated failure would look frozen.
        if self.self_heal_enabled:
            await self._maybe_self_heal(data)
        return data

    def _ref_reading(self) -> tuple[Fraction, str] | None:
        """Reference sensor reading as an exact value in its own unit, or None."""
        if self._self_heal_ref_entity is None:
            return None
        state = self.hass.states.get(self._self_heal_ref_entity)
        if state is None:
            return None
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if unit not in _TEMP_STEP_IN_C:
            return None
        value = _exact(state.state)
        return None if value is None else (value, unit)

    def _ref_moved(self) -> bool:
        """True when the reference has moved by the threshold since freeze start."""
        current = self._ref_reading()
        if current is None or self._freeze_ref is None:
            return False
        (start, start_unit), (now, unit) = self._freeze_ref, current
        if unit != start_unit:
            # Sensor unit changed mid-freeze: restart its baseline.
            self._freeze_ref = current
            return False
        moved = abs(now - start) * _TEMP_STEP_IN_C[unit] / _TEMP_STEP_IN_C[self._self_heal_unit]
        return moved >= self._self_heal_ref_delta

    def _altitude_moved(self) -> bool:
        """True when the altitude range since freeze start reaches the threshold."""
        if self._freeze_alt_min is None:
            return False
        span = Fraction(self._freeze_alt_max - self._freeze_alt_min)
        device_ft = self.temp_unit == UnitOfTemperature.FAHRENHEIT
        if device_ft != self._self_heal_alt_imperial:
            # Device reports in the other unit: scale the span to the user's unit.
            span = span * _M_PER_FT if device_ft else span / _M_PER_FT
        return span >= self._self_heal_alt_delta

    async def _maybe_self_heal(self, data: dict) -> None:
        """Re-send the current setpoint when the inlet reading looks frozen.

        Only Standby and Overtemp Standby count (moving between the two keeps
        the baseline), and never during a prime, cleaning cycle, or
        post-command window. The freeze baseline restarts whenever the inlet
        changes or an ineligible poll intervenes; a command sets the
        post-command window, so commands restart it too.
        """
        now = time.monotonic()
        inlet = data["inlet_raw"]
        altitude = data["altitude"]
        eligible = (
            data["machine_state"] in _SELF_HEAL_STATES
            and not self.priming
            and not self.cleaning
            and self._post_command_fast_polls == 0
            and inlet != 0xFFFF
        )
        if not eligible or inlet != self._freeze_inlet:
            self._freeze_inlet = inlet if eligible else None
            self._freeze_since = now
            self._freeze_ref = self._ref_reading()
            self._freeze_alt_min = self._freeze_alt_max = altitude
            return

        if altitude is not None:
            self._freeze_alt_min = altitude if self._freeze_alt_min is None else min(self._freeze_alt_min, altitude)
            self._freeze_alt_max = altitude if self._freeze_alt_max is None else max(self._freeze_alt_max, altitude)
        if self._freeze_ref is None:
            self._freeze_ref = self._ref_reading()

        frozen_s = now - self._freeze_since
        trigger = None
        if frozen_s >= self._self_heal_window_s:
            trigger = "time"
        elif frozen_s < self._self_heal_min_hold_s:
            # Too soon for the reference or altitude trigger to mean anything.
            pass
        elif self._ref_moved():
            trigger = "reference sensor"
        elif self._self_heal_altitude and self._altitude_moved():
            trigger = "altitude"
        if trigger is None:
            return
        if (
            self._last_self_heal_mono is not None
            and now - self._last_self_heal_mono < _SELF_HEAL_MIN_GAP_S
        ):
            return

        self._last_self_heal_mono = now
        setpoint_raw = data["set_temp_raw"]
        try:
            await self._client.send_command(HEATER_CMD_SET_THERMOSTAT_TEMP, bytes([setpoint_raw]))
        except Exception as exc:
            _LOGGER.warning("Self-heal setpoint re-send failed: %s", exc)
            return
        _LOGGER.info(
            "Self-heal: heater inlet unchanged %.1f h (trigger: %s), re-sent setpoint %d",
            frozen_s / 3600, trigger, setpoint_raw,
        )
        self.last_self_heal = dt_util.utcnow()
        self.last_self_heal_trigger = trigger
        self._post_command_fast_polls = 6
        # Start a fresh baseline: if the inlet stays frozen the next attempt
        # waits a full window (or a fresh reference/altitude change).
        self._freeze_inlet = None

    def _parse(self, q1_data: bytes, q2_data: bytes) -> dict:
        """Parse Query 1 and Query 2 data payloads into a normalised data dict.

        Raises UpdateFailed if either payload is shorter than its documented
        layout — parse_response only validates framing and checksum, not that
        the data section is long enough for these specific queries.
        """
        if len(q1_data) < 7:
            raise UpdateFailed(f"Query 1 payload too short: {len(q1_data)} bytes (expected 7)")
        if len(q2_data) < 13:
            raise UpdateFailed(f"Query 2 payload too short: {len(q2_data)} bytes (expected 13)")

        # Query 1 layout: [fault][work_mode][gear][set_temp][machine_state][power][pump_freq]
        fault_code = q1_data[0]
        work_mode = q1_data[1]
        current_gear = q1_data[2]
        set_temp_raw = q1_data[3]
        machine_state = q1_data[4]
        heater_power_w = q1_data[5]
        fuel_pump_hz = q1_data[6] / 10.0

        # TEMP: remove after cleaning and cooldown state transitions confirmed on hardware
        _LOGGER.debug(
            "machine_state raw=%d (%s)",
            machine_state,
            HEATER_MACHINE_STATES.get(machine_state, f"Unknown ({machine_state})"),
        )

        # Detect unit on first successful poll.
        if not self._unit_detected:
            self.temp_unit = self._detect_temp_unit(set_temp_raw)
            self._unit_detected = True
            _LOGGER.debug("Heater %s: detected temp unit %s", self._address, self.temp_unit)

        set_temp_c = self.to_celsius(set_temp_raw)

        # Query 2 layout: [fault][voltage 2B][fan_rpm 2B][inlet 2B][casing 2B][outlet 2B][alt 2B]
        # Each sensor pair is big-endian unsigned int. 0xFFFF = sensor unavailable.
        def _read_u16(data: bytes, offset: int) -> int:
            return (data[offset] << 8) | data[offset + 1]

        def _sensor_temp(raw: int) -> float | None:
            if raw == 0xFFFF:
                return None
            # Protocol offset encoding: raw - 50 = °C, raw - 60 = °F.
            if self.temp_unit == UnitOfTemperature.FAHRENHEIT:
                return float(raw - 60)
            return float(raw - 50)

        voltage_raw = _read_u16(q2_data, 1)   # offset 0 = fault byte, skip
        fan_raw = _read_u16(q2_data, 3)
        inlet_raw = _read_u16(q2_data, 5)
        casing_raw = _read_u16(q2_data, 7)
        outlet_raw = _read_u16(q2_data, 9)
        alt_raw = _read_u16(q2_data, 11)

        inlet_native = _sensor_temp(inlet_raw)
        casing_native = _sensor_temp(casing_raw)
        outlet_native = _sensor_temp(outlet_raw)

        return {
            "fault_code": fault_code,
            "fault_name": HEATER_FAULT_CODES.get(fault_code, f"Unknown ({fault_code})"),
            "work_mode": work_mode,
            "current_gear": current_gear,
            "set_temp_c": set_temp_c,
            "set_temp_raw": set_temp_raw,
            "machine_state": machine_state,
            "machine_state_str": HEATER_MACHINE_STATES.get(machine_state, f"Unknown ({machine_state})"),
            "heater_power_w": heater_power_w,
            "fuel_pump_hz": fuel_pump_hz,
            "voltage_v": voltage_raw / 10.0 if voltage_raw != 0xFFFF else None,
            "fan_rpm": fan_raw if fan_raw != 0xFFFF else None,
            "inlet_temp_c": self.to_celsius(inlet_native) if inlet_native is not None else None,
            "casing_temp_c": self.to_celsius(casing_native) if casing_native is not None else None,
            "outlet_temp_c": self.to_celsius(outlet_native) if outlet_native is not None else None,
            "altitude": _validate_altitude(alt_raw, self.temp_unit),
            "inlet_raw": inlet_raw,
        }


class VelitACCoordinator(_VelitBaseCoordinator):
    """Coordinator for Velit AC devices (protocol V1.01).

    Polls power (0x01), mode (0x02), temperature (0x03), fan speed (0x04),
    swing (0x10), inlet air temperature (0x07), and fault info (0x0B) on
    each cycle.

    Data dict keys:
      power             int     — 0x01 = off, 0x02 = on (func 0x01 response)
      mode              int     — current operation mode code (see AC protocol 0x02)
      set_temp_c        float   — current setpoint in Celsius
      fan_speed         int     — current fan speed 1–5
      inlet_temp_c      float | None  — inlet air temperature in Celsius (raw byte = °C)
      fault_code        int     — raw fault code (0 = no fault)
      fault_name        str     — human-readable fault description
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry, name=f"Velit AC {entry.data['address']}")
        self._client = VelitACClient(self.hass, self._address)
        self._unit_detected = False

    async def _async_update_data(self) -> dict:
        data = await super()._async_update_data()
        # AC has no machine state transitions — pass 0 so only the post-command
        # fast poll window drives the interval, not machine states.
        self._adjust_poll_interval(0)
        return data

    async def _async_poll(self) -> dict:
        power_rsp = await self._client.send_command(AC_CMD_ONOFF_STATE, bytes([0x00]))
        if power_rsp is None:
            raise UpdateFailed("No response to power query (0x01)")

        mode_rsp = await self._client.send_command(AC_CMD_OPERATION_MODE, bytes([0x00]))
        if mode_rsp is None:
            raise UpdateFailed("No response to mode query (0x02)")

        temp_rsp = await self._client.send_command(AC_CMD_THERMOSTAT_TEMP, bytes([0x00]))
        if temp_rsp is None:
            raise UpdateFailed("No response to temperature query (0x03)")

        fan_rsp = await self._client.send_command(AC_CMD_FAN_SPEED, bytes([0x00]))
        if fan_rsp is None:
            raise UpdateFailed("No response to fan speed query (0x04)")

        # Inlet temp and fault: do not raise on failure — device may not respond
        # to these while powered off.
        inlet_rsp = await self._client.send_command(AC_CMD_INLET_AIR_TEMP, bytes([0x00]))
        fault_rsp = await self._client.send_command(AC_CMD_FAULT, bytes([0x00]))

        set_temp_raw = temp_rsp["data"][0]
        if not self._unit_detected:
            self.temp_unit = self._detect_temp_unit(set_temp_raw)
            self._unit_detected = True
            _LOGGER.debug("AC %s: detected temp unit %s", self._address, self.temp_unit)

        # Inlet temp: single byte, always in Celsius. Confirmed on hardware (0x18 = 24°C).
        inlet_temp_c: float | None = None
        if inlet_rsp is not None and inlet_rsp["data"]:
            inlet_temp_c = float(inlet_rsp["data"][0])

        # Fault: single byte, 0x00 = no fault. Code table not in protocol doc.
        fault_code = 0
        if fault_rsp is not None and fault_rsp["data"]:
            fault_code = fault_rsp["data"][0]
        fault_name = "No Fault" if fault_code == 0 else f"Unknown ({fault_code})"

        return {
            "power": power_rsp["data"][0],
            "mode": mode_rsp["data"][0],
            "set_temp_c": self.to_celsius(set_temp_raw),
            "fan_speed": fan_rsp["data"][0],
            "inlet_temp_c": inlet_temp_c,
            "fault_code": fault_code,
            "fault_name": fault_name,
        }
