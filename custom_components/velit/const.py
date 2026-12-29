"""Constants for the Velit integration."""

DOMAIN = "velit"

# Options keys — stored in config entry options dict.
CONF_POLL_INTERVAL = "poll_interval"
CONF_UNAVAILABLE_ON_FAULT = "unavailable_on_fault"
# Swing control (AC only). Opt-in: every AC sampled answers the swing query, and
# nothing in the protocol reports the model or whether it has motorized vanes.
CONF_SWING_ENABLED = "swing_enabled"
# Error 16 self-heal (heater only) — see VelitHeaterCoordinator._maybe_self_heal.
CONF_SELF_HEAL_ENABLED = "self_heal_enabled"
CONF_SELF_HEAL_HOURS = "self_heal_hours"
CONF_SELF_HEAL_MIN_HOLD = "self_heal_min_hold"
CONF_SELF_HEAL_REF_ENTITY = "self_heal_ref_entity"
CONF_SELF_HEAL_ALTITUDE = "self_heal_altitude"
CONF_SELF_HEAL_REF_DELTA = "self_heal_ref_delta"
CONF_SELF_HEAL_ALT_DELTA = "self_heal_alt_delta"
SELF_HEAL_HOURS_DEFAULT = 3
# Minutes the inlet must hold still before the reference or altitude trigger
# counts. A 1-degree reading can sit still for minutes during a drive.
SELF_HEAL_MIN_HOLD_DEFAULT = 30
# Trigger thresholds are entered in the HA system unit: °F and ft when HA uses
# Fahrenheit, °C and m otherwise. Parked altitude jitter is about ±10 ft.
SELF_HEAL_REF_DELTA_F = 5
SELF_HEAL_REF_DELTA_C = 3
SELF_HEAL_ALT_DELTA_FT = 100
SELF_HEAL_ALT_DELTA_M = 30

# Device type identifiers stored in config entry data.
# Determined during config flow — cannot be inferred from BLE advertisement alone (open question).
DEVICE_TYPE_HEATER = "heater"
DEVICE_TYPE_AC = "ac"

# BLE characteristic UUIDs — shared across both heater and AC devices.
# Source: Velit communication protocol documents V1.01 / V1.02.
UUID_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
UUID_READ_NOTIFY = "0000ffe1-0000-1000-8000-00805f9b34fb"
UUID_WRITE = "0000ffe2-0000-1000-8000-00805f9b34fb"

# BLE advertisement local names observed for Velit devices.
# Note: "D30" is a generic name — may match non-Velit devices. Requires hardware verification.
BLE_LOCAL_NAMES = ["VELIT", "VLIT", "D30"]

# Heater protocol constants (V1.02)
HEATER_START_BYTE = 0x55
HEATER_RESPONSE_START = 0xAA
HEATER_MFG_CODE = bytes([0x53, 0x46])  # "SF" — validated in every heater response

#
# Heater commands
#
HEATER_CMD_START = 0x01
HEATER_CMD_SHUTDOWN = 0x02
HEATER_CMD_SET_MODE = 0x00
HEATER_CMD_START_FUELPUMP = 0x05
HEATER_CMD_STOP_FUELPUMP = 0x06
HEATER_CMD_SET_MANUAL_LEVEL = 0x07
HEATER_CMD_SET_THERMOSTAT_TEMP = 0x08
HEATER_CMD_RESIDUAL_FUEL_CLEARANCE = 0x09
HEATER_CMD_QUERY_STATE_1 = 0x0A
HEATER_CMD_QUERY_STATE_2 = 0x0B
# Only works on firmware capable of over-the-air (OTA) updates
HEATER_CMD_GET_FIRMWARE_VERSION = 0x6A

# Heater packet addressing — verified on hardware (2026-03-25, Velit 4000P).
# The slave address 0x0000002D is a fixed constant on all known Velit heaters — it is NOT
# derived from the BLE MAC address and does not uniquely identify a device at the protocol
# level. Device isolation is provided entirely by the BLE connection (we connect to a specific
# BLE address); the slave address in the packet is effectively a protocol constant.
# The master address is arbitrary — the device responds regardless of its value.
# Cross-device contamination (reported in campsite scenarios) is a Velit app issue caused by
# connecting to the wrong BLE device, not a protocol addressing issue.
HEATER_MASTER_ADDR = bytes([0x00, 0x00, 0x00, 0x01])
HEATER_SLAVE_ADDR = bytes([0x00, 0x00, 0x00, 0x2D])

# AC protocol constants (V1.01)
AC_START_BYTES = bytes([0x5A, 0x5A])
AC_END_BYTES = bytes([0x0D, 0x0A])
AC_COMMAND_INTERVAL_MS = 400  # minimum ms between commands per protocol spec
AC_RESPONSE_TIMEOUT_S = 3     # seconds before a command is considered failed
AC_MAX_RETRIES = 3            # attempts before marking device unavailable

#
# AC commands
#
AC_CMD_ONOFF_STATE = 0x01
AC_CMD_OPERATION_MODE = 0x02
AC_CMD_THERMOSTAT_TEMP = 0x03
AC_CMD_FAN_SPEED = 0x04
AC_CMD_INLET_AIR_TEMP = 0x07
AC_CMD_FAULT = 0x0B
AC_CMD_SWING = 0x10

# Temperature encoding — both devices transmit hex values, not raw degrees.
# C range: 4–37 displayed, 0x04–0x25 transmitted
# F range: 40–99 displayed, 0x28–0x63 transmitted
# Formula: F = 1.8 * C + 32
# Confirmed on firmware 3.26 (Andrew) and 3.8 (Jeremy), 2026-04-02.
HEATER_MIN_TEMP_C = 4
HEATER_MAX_TEMP_C = 37
AC_MIN_TEMP_C = 17
AC_MAX_TEMP_C = 30
