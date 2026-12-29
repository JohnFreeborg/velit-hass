"""Unit tests for VelitHeaterClimateEntity and VelitACClimateEntity.

Coordinator is mocked — tests verify that the correct commands are sent
for each action and that state properties read correctly from coordinator data.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.climate import ClimateEntityFeature, HVACAction, HVACMode
from homeassistant.const import UnitOfTemperature

from custom_components.velit.climate import (
    VelitACClimateEntity,
    VelitHeaterClimateEntity,
    AC_PRESET_ENERGY_SAVING,
    AC_PRESET_NONE,
    AC_PRESET_SLEEP,
    AC_PRESET_TURBO,
)

from custom_components.velit.const import (
    HEATER_CMD_START,
    HEATER_CMD_SHUTDOWN,
    HEATER_CMD_SET_MODE,
    HEATER_CMD_SET_THERMOSTAT_TEMP,
    HEATER_CMD_SET_MANUAL_LEVEL,
    AC_CMD_ONOFF_STATE,
    AC_CMD_OPERATION_MODE,
    AC_CMD_THERMOSTAT_TEMP,
    AC_CMD_FAN_SPEED,
    AC_CMD_SWING,
    CONF_SWING_ENABLED,
    )

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_entry(device_type="heater", address="AA:BB:CC:DD:EE:FF", options=None):
    entry = MagicMock()
    entry.data = {"device_type": device_type, "address": address, "name": "Test Heater"}
    entry.options = options if options is not None else {}
    return entry


_UNSET = object()


def _make_heater_coord(data=_UNSET, temp_unit=UnitOfTemperature.CELSIUS):
    coord = MagicMock()
    coord.data = data if data is not _UNSET else {
        "fault_code": 0,
        "fault_name": "No Fault",
        "work_mode": 1,
        "current_gear": 3,
        "set_temp_c": 22.0,
        "machine_state": 1,
        "machine_state_str": "Normal",
        "heater_power_w": 80,
        "fuel_pump_hz": 0.5,
        "voltage_v": 12.7,
        "fan_rpm": 0,
        "inlet_temp_c": 21.7,
        "casing_temp_c": 16.7,
        "outlet_temp_c": 11.7,
        "altitude": 1415,
    }
    coord.temp_unit = temp_unit
    coord.async_request_refresh = AsyncMock()
    coord._client = MagicMock()
    coord._client.send_command = AsyncMock()
    coord._post_command_fast_polls = 0
    return coord


def _make_ac_coord(data=_UNSET, temp_unit=UnitOfTemperature.CELSIUS):
    coord = MagicMock()
    coord.data = data if data is not _UNSET else {
        "power": 0x02,
        "mode": 1,
        "set_temp_c": 22.0,
        "fan_speed": 3,
        "inlet_temp_c": None,
        "fault_code": 0,
        "fault_name": "No Fault",
    }
    coord.temp_unit = temp_unit
    coord.async_request_refresh = AsyncMock()
    coord._client = MagicMock()
    coord._client.send_command = AsyncMock()
    coord._post_command_fast_polls = 0
    return coord


def _heater_entity(data=_UNSET, temp_unit=UnitOfTemperature.CELSIUS, options=None):
    coord = _make_heater_coord(data, temp_unit)
    entry = _make_entry(options=options)
    entity = VelitHeaterClimateEntity.__new__(VelitHeaterClimateEntity)
    entity.coordinator = coord
    entity._entry = entry
    entity._attr_unique_id = "test_climate"
    entity._attr_name = "Test Heater"
    entity._attr_device_info = MagicMock()
    entity._optimistic_hvac_mode = None
    entity._optimistic_preset_mode = None
    entity.async_write_ha_state = MagicMock()
    return entity, coord


def _ac_entity(data=_UNSET, temp_unit=UnitOfTemperature.CELSIUS):
    coord = _make_ac_coord(data, temp_unit)
    entry = _make_entry(device_type="ac")
    entity = VelitACClimateEntity.__new__(VelitACClimateEntity)
    entity.coordinator = coord
    entity._entry = entry
    entity._attr_unique_id = "test_climate_ac"
    entity._attr_name = "Test AC"
    entity._attr_device_info = MagicMock()
    entity._last_hvac_mode = HVACMode.COOL
    entity._optimistic_hvac_mode = None
    entity._optimistic_preset_mode = None
    entity.async_write_ha_state = MagicMock()
    return entity, coord


# ---------------------------------------------------------------------------
# Heater — state properties
# ---------------------------------------------------------------------------


class TestHeaterClimateState:
    def test_hvac_mode_off_when_standby(self):
        entity, _ = _heater_entity(data={**_make_heater_coord().data, "machine_state": 0})
        assert entity.hvac_mode == HVACMode.OFF

    def test_hvac_mode_heat_when_running(self):
        entity, _ = _heater_entity()
        assert entity.hvac_mode == HVACMode.HEAT

    def test_preset_manual(self):
        entity, _ = _heater_entity()
        assert entity.preset_mode == "Manual"

    def test_preset_auto(self):
        data = {**_make_heater_coord().data, "work_mode": 2}
        entity, _ = _heater_entity(data=data)
        assert entity.preset_mode == "Auto"

    def test_current_temperature(self):
        entity, _ = _heater_entity()
        assert entity.current_temperature == pytest.approx(21.7)

    def test_target_temperature(self):
        entity, _ = _heater_entity()
        assert entity.target_temperature == pytest.approx(22.0)

    def test_fan_mode_returns_current_gear(self):
        entity, _ = _heater_entity()
        assert entity.fan_mode == "3"

    def test_fan_mode_none_when_no_data(self):
        entity, _ = _heater_entity(data=None)
        assert entity.fan_mode is None

    def test_supported_features_include_fan_mode_in_manual(self):
        entity, _ = _heater_entity()  # default data: work_mode=1 (Manual)
        assert ClimateEntityFeature.FAN_MODE in entity.supported_features

    def test_supported_features_exclude_fan_mode_in_auto(self):
        data = {**_make_heater_coord().data, "work_mode": 2}
        entity, _ = _heater_entity(data=data)
        assert ClimateEntityFeature.FAN_MODE not in entity.supported_features

    def test_supported_features_include_turn_on_off(self):
        # Required for climate.turn_on/turn_off — used by tile card toggle (issue #54).
        entity, _ = _heater_entity()
        assert ClimateEntityFeature.TURN_ON in entity.supported_features
        assert ClimateEntityFeature.TURN_OFF in entity.supported_features

    def test_hvac_action_heating_when_normal(self):
        data = {**_make_heater_coord().data, "machine_state": 1, "fault_code": 0}
        entity, _ = _heater_entity(data=data)
        assert entity.hvac_action == HVACAction.HEATING

    def test_hvac_action_fan_when_cooling_down(self):
        data = {**_make_heater_coord().data, "machine_state": 2, "fault_code": 0}
        entity, _ = _heater_entity(data=data)
        assert entity.hvac_action == HVACAction.FAN

    def test_hvac_action_off_when_standby(self):
        data = {**_make_heater_coord().data, "machine_state": 0, "fault_code": 0}
        entity, _ = _heater_entity(data=data)
        assert entity.hvac_action == HVACAction.OFF

    def test_hvac_action_off_when_fault_active(self):
        data = {**_make_heater_coord().data, "machine_state": 0, "fault_code": 1}
        entity, _ = _heater_entity(data=data)
        assert entity.hvac_action == HVACAction.OFF

    def test_hvac_action_none_when_no_data(self):
        entity, _ = _heater_entity(data=None)
        assert entity.hvac_action is None

    def test_extra_state_attributes_contains_machine_state_and_fault(self):
        entity, _ = _heater_entity()
        attrs = entity.extra_state_attributes
        assert attrs["machine_state"] == "Normal"
        assert attrs["fault"] == "No Fault"

    def test_extra_state_attributes_empty_when_no_data(self):
        entity, _ = _heater_entity(data=None)
        assert entity.extra_state_attributes == {}

    def test_none_data_returns_none(self):
        entity, _ = _heater_entity(data=None)
        assert entity.hvac_mode is None
        assert entity.current_temperature is None
        assert entity.target_temperature is None


# ---------------------------------------------------------------------------
# Heater — actions
# ---------------------------------------------------------------------------


class TestHeaterClimateActions:
    async def test_set_hvac_off(self):
        entity, coord = _heater_entity()
        await entity.async_set_hvac_mode(HVACMode.OFF)
        coord._client.send_command.assert_called_once_with(HEATER_CMD_SHUTDOWN, bytes([0x00]))
        coord.async_request_refresh.assert_called_once()

    async def test_set_hvac_heat_manual(self):
        entity, coord = _heater_entity()
        await entity.async_set_hvac_mode(HVACMode.HEAT)
        coord._client.send_command.assert_called_once_with(HEATER_CMD_START, bytes([0x01]))

    async def test_set_hvac_heat_auto(self):
        data = {**_make_heater_coord().data, "work_mode": 2}
        entity, coord = _heater_entity(data=data)
        await entity.async_set_hvac_mode(HVACMode.HEAT)
        coord._client.send_command.assert_called_once_with(HEATER_CMD_START, bytes([0x02]))

    async def test_set_fan_mode_sends_gear_command(self):
        entity, coord = _heater_entity()
        await entity.async_set_fan_mode("4")
        coord._client.send_command.assert_called_once_with(HEATER_CMD_SET_MANUAL_LEVEL, bytes([4]))

    async def test_set_fan_mode_arms_fast_polls(self):
        entity, coord = _heater_entity()
        await entity.async_set_fan_mode("2")
        assert coord._post_command_fast_polls == 6

    async def test_set_preset_auto(self):
        entity, coord = _heater_entity()
        await entity.async_set_preset_mode("Auto")
        coord._client.send_command.assert_called_once_with(HEATER_CMD_SET_MODE, bytes([0x02]))

    async def test_set_preset_manual(self):
        entity, coord = _heater_entity()
        await entity.async_set_preset_mode("Manual")
        coord._client.send_command.assert_called_once_with(HEATER_CMD_SET_MODE, bytes([0x01]))

    async def test_set_temperature_celsius(self):
        entity, coord = _heater_entity(temp_unit=UnitOfTemperature.CELSIUS)
        await entity.async_set_temperature(temperature=24.0)
        coord._client.send_command.assert_called_once_with(HEATER_CMD_SET_THERMOSTAT_TEMP, bytes([24]))

    async def test_set_temperature_converts_to_fahrenheit_for_f_device(self):
        """Device is in °F mode — we must send °F to avoid flipping the LCD unit."""
        entity, coord = _heater_entity(temp_unit=UnitOfTemperature.FAHRENHEIT)
        # 24°C → 75.2°F → rounds to 75
        await entity.async_set_temperature(temperature=24.0)
        coord._client.send_command.assert_called_once_with(HEATER_CMD_SET_THERMOSTAT_TEMP, bytes([75]))

    async def test_refresh_called_after_fan_mode(self):
        entity, coord = _heater_entity()
        await entity.async_set_fan_mode("3")
        coord.async_request_refresh.assert_called_once()

    async def test_turn_on_sends_heat_command(self):
        # climate.turn_on uses the ClimateEntity default, which resolves to
        # async_set_hvac_mode(HEAT) since OFF/HEAT are the only modes.
        entity, coord = _heater_entity()
        await entity.async_turn_on()
        coord._client.send_command.assert_called_once_with(HEATER_CMD_START, bytes([0x01]))

    async def test_turn_off_sends_shutdown_command(self):
        entity, coord = _heater_entity()
        await entity.async_turn_off()
        coord._client.send_command.assert_called_once_with(HEATER_CMD_SHUTDOWN, bytes([0x00]))


# ---------------------------------------------------------------------------
# AC — state properties
# ---------------------------------------------------------------------------


class TestACClimateState:
    def test_hvac_mode_cool(self):
        entity, _ = _ac_entity()
        assert entity.hvac_mode == HVACMode.COOL

    def test_hvac_mode_off(self):
        data = {**_make_ac_coord().data, "power": 0x01}
        entity, _ = _ac_entity(data=data)
        assert entity.hvac_mode == HVACMode.OFF

    def test_preset_none_for_base_modes(self):
        entity, _ = _ac_entity()
        assert entity.preset_mode == AC_PRESET_NONE

    def test_preset_energy_saving(self):
        data = {**_make_ac_coord().data, "mode": 4}
        entity, _ = _ac_entity(data=data)
        assert entity.preset_mode == AC_PRESET_ENERGY_SAVING

    def test_preset_sleep(self):
        data = {**_make_ac_coord().data, "mode": 5}
        entity, _ = _ac_entity(data=data)
        assert entity.preset_mode == AC_PRESET_SLEEP

    def test_preset_turbo(self):
        data = {**_make_ac_coord().data, "mode": 6}
        entity, _ = _ac_entity(data=data)
        assert entity.preset_mode == AC_PRESET_TURBO

    def test_fan_mode(self):
        entity, _ = _ac_entity()
        assert entity.fan_mode == "3"

    def test_hvac_mode_fan_only(self):
        data = {**_make_ac_coord().data, "mode": 3}
        entity, _ = _ac_entity(data=data)
        assert entity.hvac_mode == HVACMode.FAN_ONLY

    def test_preset_none_in_fan_only_mode(self):
        data = {**_make_ac_coord().data, "mode": 3}
        entity, _ = _ac_entity(data=data)
        assert entity.preset_mode is None

    def test_hvac_mode_none_when_no_data(self):
        entity, _ = _ac_entity(data=None)
        assert entity.hvac_mode is None

    def test_preset_mode_none_when_no_data(self):
        entity, _ = _ac_entity(data=None)
        assert entity.preset_mode is None

    def test_current_temperature_from_inlet(self):
        data = {**_make_ac_coord().data, "inlet_temp_c": 24.0}
        entity, _ = _ac_entity(data=data)
        assert entity.current_temperature == 24.0

    def test_current_temperature_none_when_no_data(self):
        entity, _ = _ac_entity(data=None)
        assert entity.current_temperature is None

    def test_target_temperature_from_coord(self):
        entity, _ = _ac_entity()
        assert entity.target_temperature == 22.0

    def test_target_temperature_none_when_no_data(self):
        entity, _ = _ac_entity(data=None)
        assert entity.target_temperature is None


# ---------------------------------------------------------------------------
# AC — hvac_action
# ---------------------------------------------------------------------------


class TestACClimateAction:
    def test_action_off_when_powered_off(self):
        data = {**_make_ac_coord().data, "power": 0x01}
        entity, _ = _ac_entity(data=data)
        assert entity.hvac_action == HVACAction.OFF

    def test_action_off_when_fault_active(self):
        data = {**_make_ac_coord().data, "fault_code": 1}
        entity, _ = _ac_entity(data=data)
        assert entity.hvac_action == HVACAction.OFF

    def test_action_cooling_in_cool_mode(self):
        entity, _ = _ac_entity()  # default: on, mode=1 (cool)
        assert entity.hvac_action == HVACAction.COOLING

    def test_action_fan_in_fan_mode(self):
        data = {**_make_ac_coord().data, "mode": 3}
        entity, _ = _ac_entity(data=data)
        assert entity.hvac_action == HVACAction.FAN

    def test_action_fan_in_vent_mode(self):
        data = {**_make_ac_coord().data, "mode": 8}
        entity, _ = _ac_entity(data=data)
        assert entity.hvac_action == HVACAction.FAN

    def test_action_none_when_no_data(self):
        entity, _ = _ac_entity(data=None)
        assert entity.hvac_action is None

    def test_action_uses_last_hvac_mode_during_preset(self):
        # Preset active (energy saving, mode=4) — action resolves from last base mode.
        data = {**_make_ac_coord().data, "mode": 4}
        entity, _ = _ac_entity(data=data)
        entity._last_hvac_mode = HVACMode.COOL
        assert entity.hvac_action == HVACAction.COOLING


# ---------------------------------------------------------------------------
# AC — optimistic state
# ---------------------------------------------------------------------------


class TestACClimateOptimistic:
    def test_optimistic_hvac_mode_returned_immediately(self):
        entity, coord = _ac_entity()
        # Set optimistic before coordinator confirms.
        entity._optimistic_hvac_mode = HVACMode.FAN_ONLY
        coord._post_command_fast_polls = 3
        assert entity.hvac_mode == HVACMode.FAN_ONLY

    def test_optimistic_hvac_mode_clears_when_confirmed(self):
        # Coordinator data already shows FAN_ONLY — optimistic agrees, so it clears.
        data = {**_make_ac_coord().data, "mode": 3}
        entity, coord = _ac_entity(data=data)
        entity._optimistic_hvac_mode = HVACMode.FAN_ONLY
        coord._post_command_fast_polls = 3
        result = entity.hvac_mode
        assert result == HVACMode.FAN_ONLY
        assert entity._optimistic_hvac_mode is None

    def test_optimistic_hvac_mode_clears_when_fast_polls_exhausted(self):
        # Fast poll window expired without confirmation — revert to actual.
        entity, coord = _ac_entity()  # actual = COOL (mode=1)
        entity._optimistic_hvac_mode = HVACMode.FAN_ONLY
        coord._post_command_fast_polls = 0
        result = entity.hvac_mode
        assert result == HVACMode.COOL
        assert entity._optimistic_hvac_mode is None

    def test_optimistic_preset_mode_returned_immediately(self):
        entity, coord = _ac_entity()
        entity._optimistic_preset_mode = AC_PRESET_TURBO
        coord._post_command_fast_polls = 3
        assert entity.preset_mode == AC_PRESET_TURBO

    def test_optimistic_preset_mode_clears_when_confirmed(self):
        # Coordinator data shows turbo (mode=6) — matches optimistic, so it clears.
        data = {**_make_ac_coord().data, "mode": 6}
        entity, coord = _ac_entity(data=data)
        entity._optimistic_preset_mode = AC_PRESET_TURBO
        coord._post_command_fast_polls = 3
        result = entity.preset_mode
        assert result == AC_PRESET_TURBO
        assert entity._optimistic_preset_mode is None


# ---------------------------------------------------------------------------
# AC — actions
# ---------------------------------------------------------------------------


class TestACClimateActions:
    async def test_set_hvac_off(self):
        entity, coord = _ac_entity()
        await entity.async_set_hvac_mode(HVACMode.OFF)
        coord._client.send_command.assert_called_once_with(0x01, bytes([0x01]))

    async def test_set_hvac_cool(self):
        entity, coord = _ac_entity(data={**_make_ac_coord().data, "power": 0x01})
        await entity.async_set_hvac_mode(HVACMode.COOL)
        # Powers on first, then sets mode.
        calls = coord._client.send_command.call_args_list
        assert calls[0].args == (0x01, bytes([0x02]))
        assert calls[1].args == (0x02, bytes([0x01]))

    async def test_set_preset_energy_saving(self):
        entity, coord = _ac_entity()
        await entity.async_set_preset_mode(AC_PRESET_ENERGY_SAVING)
        coord._client.send_command.assert_called_once_with(AC_CMD_OPERATION_MODE, bytes([0x04]))

    async def test_set_preset_none_restores_last_mode(self):
        entity, coord = _ac_entity()
        entity._last_hvac_mode = HVACMode.FAN_ONLY
        await entity.async_set_preset_mode(AC_PRESET_NONE)
        coord._client.send_command.assert_called_once_with(AC_CMD_OPERATION_MODE, bytes([0x03]))

    async def test_set_temperature_celsius(self):
        entity, coord = _ac_entity(temp_unit=UnitOfTemperature.CELSIUS)
        await entity.async_set_temperature(temperature=25.0)
        coord._client.send_command.assert_called_once_with(AC_CMD_THERMOSTAT_TEMP, bytes([25]))

    async def test_set_temperature_fahrenheit_device(self):
        entity, coord = _ac_entity(temp_unit=UnitOfTemperature.FAHRENHEIT)
        # 25°C → 77°F
        await entity.async_set_temperature(temperature=25.0)
        coord._client.send_command.assert_called_once_with(AC_CMD_THERMOSTAT_TEMP, bytes([77]))

    async def test_set_fan_mode(self):
        entity, coord = _ac_entity()
        await entity.async_set_fan_mode("4")
        coord._client.send_command.assert_called_once_with(AC_CMD_FAN_SPEED, bytes([4]))

    async def test_refresh_called_after_action(self):
        entity, coord = _ac_entity()
        await entity.async_set_fan_mode("1")
        coord.async_request_refresh.assert_called_once()

    async def test_write_ha_state_called_after_hvac_set(self):
        entity, coord = _ac_entity()
        await entity.async_set_hvac_mode(HVACMode.OFF)
        entity.async_write_ha_state.assert_called_once()

    async def test_write_ha_state_called_after_preset_set(self):
        entity, coord = _ac_entity()
        await entity.async_set_preset_mode(AC_PRESET_SLEEP)
        entity.async_write_ha_state.assert_called_once()

    async def test_post_command_fast_polls_armed_after_temperature(self):
        entity, coord = _ac_entity()
        await entity.async_set_temperature(temperature=25.0)
        assert coord._post_command_fast_polls == 6

    async def test_post_command_fast_polls_armed_after_fan(self):
        entity, coord = _ac_entity()
        await entity.async_set_fan_mode("2")
        assert coord._post_command_fast_polls == 6

    async def test_turn_on_restores_last_hvac_mode(self):
        # Device is off; async_turn_on should power on and restore last mode.
        entity, coord = _ac_entity(data={**_make_ac_coord().data, "power": 0x01})
        entity._last_hvac_mode = HVACMode.FAN_ONLY
        await entity.async_turn_on()
        calls = coord._client.send_command.call_args_list
        assert calls[0].args == (0x01, bytes([0x02]))      # power on
        assert calls[1].args == (0x02, bytes([0x03]))      # FAN_ONLY = 0x03

    async def test_turn_off_sends_power_off(self):
        # No override: the ClimateEntity default routes to async_set_hvac_mode(OFF).
        entity, coord = _ac_entity()
        await entity.async_turn_off()
        coord._client.send_command.assert_called_once_with(AC_CMD_ONOFF_STATE, bytes([0x01]))


# ---------------------------------------------------------------------------
# Heater — icon
# ---------------------------------------------------------------------------


class TestHeaterClimateIcon:
    def test_icon_alert_when_fault_active(self):
        data = {**_make_heater_coord().data, "fault_code": 1}
        entity, _ = _heater_entity(data=data)
        assert entity.icon == "mdi:alert-circle"

    def test_icon_thermostat_when_no_fault(self):
        entity, _ = _heater_entity()
        assert entity.icon == "mdi:thermostat"

    def test_icon_thermostat_when_no_data(self):
        entity, _ = _heater_entity(data=None)
        assert entity.icon == "mdi:thermostat"


# ---------------------------------------------------------------------------
# Heater — available (unavailable_on_fault option)
# ---------------------------------------------------------------------------


class TestHeaterClimateAvailable:
    def test_available_by_default_even_with_fault(self):
        """Option defaults off — entity stays available on fault."""
        data = {**_make_heater_coord().data, "fault_code": 1}
        entity, _ = _heater_entity(data=data)
        assert entity.available is True

    def test_unavailable_when_option_enabled_and_fault_active(self):
        from custom_components.velit.const import CONF_UNAVAILABLE_ON_FAULT
        data = {**_make_heater_coord().data, "fault_code": 3}
        entity, _ = _heater_entity(data=data, options={CONF_UNAVAILABLE_ON_FAULT: True})
        assert entity.available is False

    def test_available_when_option_enabled_but_no_fault(self):
        from custom_components.velit.const import CONF_UNAVAILABLE_ON_FAULT
        entity, _ = _heater_entity(options={CONF_UNAVAILABLE_ON_FAULT: True})
        assert entity.available is True

    def test_available_when_option_enabled_but_no_data(self):
        from custom_components.velit.const import CONF_UNAVAILABLE_ON_FAULT
        entity, _ = _heater_entity(data=None, options={CONF_UNAVAILABLE_ON_FAULT: True})
        assert entity.available is True


# ---------------------------------------------------------------------------
# Write validation — service calls bypass the UI and must be range-checked
# ---------------------------------------------------------------------------


class TestHeaterWriteValidation:
    async def test_set_temperature_clamps_above_max(self):
        entity, coord = _heater_entity()
        await entity.async_set_temperature(temperature=50.0)
        coord._client.send_command.assert_awaited_once_with(HEATER_CMD_SET_THERMOSTAT_TEMP, bytes([37]))

    async def test_set_temperature_clamps_below_min(self):
        entity, coord = _heater_entity()
        await entity.async_set_temperature(temperature=-10.0)
        coord._client.send_command.assert_awaited_once_with(HEATER_CMD_SET_THERMOSTAT_TEMP, bytes([4]))

    async def test_set_temperature_clamps_above_max_fahrenheit_device(self):
        entity, coord = _heater_entity(temp_unit=UnitOfTemperature.FAHRENHEIT)
        await entity.async_set_temperature(temperature=100.0)
        coord._client.send_command.assert_awaited_once_with(HEATER_CMD_SET_THERMOSTAT_TEMP, bytes([99]))

    async def test_set_temperature_in_range_unchanged(self):
        entity, coord = _heater_entity()
        await entity.async_set_temperature(temperature=22.0)
        coord._client.send_command.assert_awaited_once_with(HEATER_CMD_SET_THERMOSTAT_TEMP, bytes([22]))

    async def test_set_fan_mode_rejects_out_of_range_gear(self):
        entity, coord = _heater_entity()
        await entity.async_set_fan_mode("9")
        coord._client.send_command.assert_not_awaited()

    async def test_set_fan_mode_rejects_non_numeric(self):
        entity, coord = _heater_entity()
        await entity.async_set_fan_mode("high")
        coord._client.send_command.assert_not_awaited()


class TestACWriteValidation:
    async def test_set_temperature_clamps_above_max(self):
        entity, coord = _ac_entity()
        await entity.async_set_temperature(temperature=45.0)
        coord._client.send_command.assert_awaited_once_with(AC_CMD_THERMOSTAT_TEMP, bytes([30]))

    async def test_set_temperature_clamps_below_min(self):
        entity, coord = _ac_entity()
        await entity.async_set_temperature(temperature=5.0)
        coord._client.send_command.assert_awaited_once_with(AC_CMD_THERMOSTAT_TEMP, bytes([17]))

    async def test_set_fan_mode_rejects_out_of_range_speed(self):
        entity, coord = _ac_entity()
        await entity.async_set_fan_mode("0")
        coord._client.send_command.assert_not_awaited()

    async def test_set_fan_mode_rejects_non_numeric(self):
        entity, coord = _ac_entity()
        await entity.async_set_fan_mode("turbo")
        coord._client.send_command.assert_not_awaited()


# ---------------------------------------------------------------------------
# Failed commands — no reply from the device
# ---------------------------------------------------------------------------


class TestFailedCommands:
    async def test_heater_off_raises_and_keeps_state(self):
        from homeassistant.exceptions import HomeAssistantError

        entity, coord = _heater_entity()
        coord._client.send_command = AsyncMock(return_value=None)
        with pytest.raises(HomeAssistantError):
            await entity.async_set_hvac_mode(HVACMode.OFF)
        assert entity._optimistic_hvac_mode is None
        entity.async_write_ha_state.assert_not_called()
        coord.async_request_refresh.assert_not_called()

    async def test_heater_preset_raises_and_keeps_state(self):
        from homeassistant.exceptions import HomeAssistantError

        entity, coord = _heater_entity()
        coord._client.send_command = AsyncMock(return_value=None)
        with pytest.raises(HomeAssistantError):
            await entity.async_set_preset_mode("Auto")
        assert entity._optimistic_preset_mode is None

    async def test_heater_level_raises(self):
        from homeassistant.exceptions import HomeAssistantError

        entity, coord = _heater_entity()
        coord._client.send_command = AsyncMock(return_value=None)
        with pytest.raises(HomeAssistantError):
            await entity.async_set_fan_mode("3")

    async def test_ac_off_raises_and_keeps_state(self):
        from homeassistant.exceptions import HomeAssistantError

        entity, coord = _ac_entity()
        coord._client.send_command = AsyncMock(return_value=None)
        with pytest.raises(HomeAssistantError):
            await entity.async_set_hvac_mode(HVACMode.OFF)
        assert entity._optimistic_hvac_mode is None
        entity.async_write_ha_state.assert_not_called()

    async def test_ac_temperature_raises(self):
        from homeassistant.exceptions import HomeAssistantError

        entity, coord = _ac_entity()
        coord._client.send_command = AsyncMock(return_value=None)
        with pytest.raises(HomeAssistantError):
            await entity.async_set_temperature(temperature=22)


# ---------------------------------------------------------------------------
# AC swing — opt-in through the options
# ---------------------------------------------------------------------------


class TestACSwing:
    @staticmethod
    def _entity(options=None, swing=None):
        coord = _make_ac_coord(data={**_make_ac_coord().data, "swing": swing})
        entry = _make_entry(device_type="ac", options=options)
        return VelitACClimateEntity(coord, entry), coord

    def test_hidden_by_default(self):
        entity, _ = self._entity()
        assert not entity.supported_features & ClimateEntityFeature.SWING_MODE

    def test_shown_when_enabled(self):
        entity, _ = self._entity(options={CONF_SWING_ENABLED: True})
        assert entity.supported_features & ClimateEntityFeature.SWING_MODE
        assert entity.supported_features & ClimateEntityFeature.FAN_MODE
        assert entity.swing_modes == ["on", "off"]
        # Enabling one AC must not turn swing on for another.
        other, _ = self._entity()
        assert not other.supported_features & ClimateEntityFeature.SWING_MODE

    @pytest.mark.parametrize(("code", "expected"), [(1, "on"), (2, "off"), (None, None), (9, None)])
    def test_state(self, code, expected):
        entity, _ = self._entity(options={CONF_SWING_ENABLED: True}, swing=code)
        assert entity.swing_mode == expected

    @pytest.mark.parametrize(("mode", "code"), [("on", 0x01), ("off", 0x02)])
    async def test_set_swing(self, mode, code):
        entity, coord = self._entity(options={CONF_SWING_ENABLED: True})
        await entity.async_set_swing_mode(mode)
        coord._client.send_command.assert_awaited_once_with(AC_CMD_SWING, bytes([code]))
        assert coord._post_command_fast_polls == 6
        coord.async_request_refresh.assert_called_once()

    async def test_invalid_mode_sends_nothing(self):
        entity, coord = self._entity(options={CONF_SWING_ENABLED: True})
        await entity.async_set_swing_mode("both")
        coord._client.send_command.assert_not_awaited()

    async def test_no_reply_raises(self):
        from homeassistant.exceptions import HomeAssistantError

        entity, coord = self._entity(options={CONF_SWING_ENABLED: True})
        coord._client.send_command = AsyncMock(return_value=None)
        with pytest.raises(HomeAssistantError):
            await entity.async_set_swing_mode("on")
        coord.async_request_refresh.assert_not_called()
