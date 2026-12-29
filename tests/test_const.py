"""Pin command code constants to their protocol values.

Other tests assert with these same constants, so a wrong value in const.py would
pass them unnoticed. The literals here are the protocol function codes and must
only change if the protocol itself does.
"""

from __future__ import annotations

from custom_components.velit.const import (
    AC_CMD_FAN_SPEED,
    AC_CMD_FAULT,
    AC_CMD_INLET_AIR_TEMP,
    AC_CMD_ONOFF_STATE,
    AC_CMD_OPERATION_MODE,
    AC_CMD_SWING,
    AC_CMD_THERMOSTAT_TEMP,
    HEATER_CMD_GET_FIRMWARE_VERSION,
    HEATER_CMD_QUERY_STATE_1,
    HEATER_CMD_QUERY_STATE_2,
    HEATER_CMD_RESIDUAL_FUEL_CLEARANCE,
    HEATER_CMD_SET_MANUAL_LEVEL,
    HEATER_CMD_SET_MODE,
    HEATER_CMD_SET_THERMOSTAT_TEMP,
    HEATER_CMD_SHUTDOWN,
    HEATER_CMD_START,
    HEATER_CMD_START_FUELPUMP,
    HEATER_CMD_STOP_FUELPUMP,
)


def test_heater_command_codes() -> None:
    assert HEATER_CMD_SET_MODE == 0x00
    assert HEATER_CMD_START == 0x01
    assert HEATER_CMD_SHUTDOWN == 0x02
    assert HEATER_CMD_START_FUELPUMP == 0x05
    assert HEATER_CMD_STOP_FUELPUMP == 0x06
    assert HEATER_CMD_SET_MANUAL_LEVEL == 0x07
    assert HEATER_CMD_SET_THERMOSTAT_TEMP == 0x08
    assert HEATER_CMD_RESIDUAL_FUEL_CLEARANCE == 0x09
    assert HEATER_CMD_QUERY_STATE_1 == 0x0A
    assert HEATER_CMD_QUERY_STATE_2 == 0x0B
    assert HEATER_CMD_GET_FIRMWARE_VERSION == 0x6A


def test_ac_command_codes() -> None:
    assert AC_CMD_ONOFF_STATE == 0x01
    assert AC_CMD_OPERATION_MODE == 0x02
    assert AC_CMD_THERMOSTAT_TEMP == 0x03
    assert AC_CMD_FAN_SPEED == 0x04
    assert AC_CMD_INLET_AIR_TEMP == 0x07
    assert AC_CMD_FAULT == 0x0B
    assert AC_CMD_SWING == 0x10
