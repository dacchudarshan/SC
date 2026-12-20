
# ============================================================
# SMART CAMPUS DELIVERY LOCKER SYSTEM
# Raspberry Pi Pico W - MicroPython
# Wokwi Sensor Simulation
# ============================================================

import machine
import network
import time
import gc

from machine import Pin
from sensor_api import send_reading

# ============================================================
# 1. LOCKER CONFIGURATION
# Change these values for each Wokwi project
# ============================================================

LOCKER_CODE = "003"
LOCKER_LOCATION = "Central Library Block"

SOURCE = "WOKWI_SIMULATION"

# ============================================================
# 2. PRIVATE WIFI AND API CONFIGURATION
# ============================================================

try:
    from secrets import (
        API_BASE_URL,
        IOT_TOKEN,
        LOCKER_CODE as CONFIGURED_LOCKER_CODE,
        WIFI_PASSWORD,
        WIFI_SSID,
    )
except ImportError:
    API_BASE_URL = ""
    IOT_TOKEN = ""
    CONFIGURED_LOCKER_CODE = LOCKER_CODE
    WIFI_SSID = "Wokwi-GUEST"
    WIFI_PASSWORD = ""

if str(CONFIGURED_LOCKER_CODE) != LOCKER_CODE:
    raise ValueError("secrets.py locker code does not match this project")

# ============================================================
# 3. DJANGO API CONFIGURATION
# ============================================================

# Keep disabled until the Django API and TiDB schema are verified.
API_ENABLED = False

SEND_INTERVAL = 2

# ============================================================
# 4. GPIO CONFIGURATION
# ============================================================

TRIG_PIN = 18
ECHO_PIN = 19
DOOR_PIN = 21

GREEN_LED_PIN = 14
RED_LED_PIN = 15
BUZZER_PIN = 27

# ============================================================
# 5. SENSOR CONFIGURATION
# ============================================================

OCCUPIED_DISTANCE_CM = 15.0
SENSOR_TIMEOUT_US = 30000

# ============================================================
# 6. INITIALIZE HARDWARE
# ============================================================

trigger = Pin(TRIG_PIN, Pin.OUT)
echo = Pin(ECHO_PIN, Pin.IN)

# Slide switch simulates magnetic reed door sensor.
# Switch ON (connected to GND) = door closed.
# Switch OFF = door open.
door_sensor = Pin(DOOR_PIN, Pin.IN, Pin.PULL_UP)

green_led = Pin(GREEN_LED_PIN, Pin.OUT)
red_led = Pin(RED_LED_PIN, Pin.OUT)
buzzer = Pin(BUZZER_PIN, Pin.OUT)

trigger.value(0)
green_led.value(0)
red_led.value(0)
buzzer.value(0)


# ============================================================
# 7. WIFI CONNECTION
# ============================================================

wlan = network.WLAN(network.STA_IF)

def connect_wifi():

    print("Connecting to Wokwi WiFi...")

    try:
        wlan.active(True)

        if wlan.isconnected():
            print("WiFi already connected")
            print("IP address:", wlan.ifconfig()[0])
            print("Gateway:", wlan.ifconfig()[3])
            return True

        wlan.connect(WIFI_SSID, WIFI_PASSWORD)

        timeout = 40

        while timeout > 0:

            if wlan.isconnected():
                print("WiFi connected successfully!")
                print("IP address:", wlan.ifconfig()[0])
                print("Gateway:", wlan.ifconfig()[3])
                return True

            print("Waiting for WiFi...", timeout)
            time.sleep(1)
            timeout -= 1

        print("WiFi connection failed")
        print("Interface status:", wlan.status())

        return False

    except Exception as error:
        print("WiFi connection error:", repr(error))
        return False



# ============================================================
# 8. ULTRASONIC DISTANCE MEASUREMENT
# ============================================================

def read_distance():

    try:

        trigger.value(0)
        time.sleep_us(2)

        trigger.value(1)
        time.sleep_us(10)

        trigger.value(0)

        duration = machine.time_pulse_us(
            echo,
            1,
            SENSOR_TIMEOUT_US
        )

        if duration < 0:
            return None

        distance = (duration * 0.0343) / 2

        if distance < 2 or distance > 400:
            return None

        return round(distance, 2)

    except Exception as error:

        print("Ultrasonic error:", error)

        return None


# ============================================================
# 9. DOOR SENSOR
# ============================================================

def read_door():
    try:
        return _door_open_from_raw(door_sensor.value())
    except Exception as error:
        print("Door sensor error:", error)
        return None


def _door_open_from_raw(raw):
    # Slide switch ON connects GP21 to GND: LOW is closed; HIGH is open.
    if raw == 0:
        return False
    if raw == 1:
        return True
    return None


# ============================================================
# 10. OCCUPANCY DETECTION
# ============================================================

def detect_occupancy(distance):

    if distance is None:
        return None

    if distance <= OCCUPIED_DISTANCE_CM:
        return True

    return False


# ============================================================
# 11. LOCKER STATUS
# ============================================================

def calculate_status(distance, door_open):
    occupied = detect_occupancy(distance)
    occupancy = "UNKNOWN" if occupied is None else ("OCCUPIED" if occupied else "EMPTY")

    if distance is None or door_open is None:
        availability = "SENSOR_FAULT"
        health = "UNHEALTHY"
    elif door_open:
        availability = "DOOR_OPEN"
        health = "HEALTHY"
    elif occupied:
        availability = "OCCUPIED"
        health = "HEALTHY"
    else:
        availability = "AVAILABLE"
        health = "HEALTHY"

    return {
        "occupancy": occupancy,
        "availability": availability,
        "health": health,
    }


# ============================================================
# 12. LED AND BUZZER CONTROL
# ============================================================

def update_indicators(status):

    green_led.value(0)
    red_led.value(0)
    buzzer.value(0)

    availability = status["availability"]

    if availability == "AVAILABLE":

        green_led.value(1)

    elif availability == "OCCUPIED":

        red_led.value(1)

    elif availability == "DOOR_OPEN":

        red_led.value(1)
        buzzer.value(1)

    elif availability == "SENSOR_FAULT":

        red_led.value(1)
        buzzer.value(1)


# ============================================================
# 13. COLLECT SENSOR READINGS
# ============================================================

def collect_readings():

    distance = read_distance()

    try:
        door_raw = door_sensor.value()
    except Exception as error:
        print("Door sensor error:", error)
        door_raw = None
    door_open = _door_open_from_raw(door_raw)

    if distance is None:
        parcel_detected = None
        parcel_status = "NO READING"
    elif distance <= OCCUPIED_DISTANCE_CM:
        parcel_detected = True
        parcel_status = "PARCEL DETECTED"
    else:
        parcel_detected = False
        parcel_status = "PARCEL NOT DETECTED"

    status = calculate_status(
        distance,
        door_open
    )

    update_indicators(status)

    data = {

        "locker_code": LOCKER_CODE,

        "locker_location": LOCKER_LOCATION,

        "distance_cm": distance,

        "parcel_detected": parcel_detected,

        "parcel_status": parcel_status,

        "door_sensor_raw": door_raw,

        "door_open": door_open,

        "door_status": "OPEN" if door_open is True else ("CLOSED" if door_open is False else "UNKNOWN"),

        "occupancy": status["occupancy"],

        "availability": status["availability"],

        "ultrasonic_health": status["health"],

        "green_led": bool(green_led.value()),

        "red_led": bool(red_led.value()),

        "buzzer": bool(buzzer.value()),

        "magnetic_health": "HEALTHY" if door_open is not None else "UNHEALTHY",

        "source": SOURCE,

        "timestamp_uptime_s": time.ticks_ms() // 1000

    }

    return data


# ============================================================
# 14. DISPLAY READINGS IN SERIAL MONITOR
# ============================================================

def print_readings(data):

    print("\n===================================")

    print("SMART CAMPUS DELIVERY LOCKER")

    print("Locker:", data["locker_code"])

    print("Location:", data["locker_location"])

    print("-----------------------------------")

    print("Distance:", data["distance_cm"], "cm")

    print("Parcel detection:", data["parcel_status"])

    print("Door:", "OPEN" if data["door_open"] else "CLOSED")

    print("Occupancy:", data["occupancy"])

    print("Availability:", data["availability"])

    print("Sensor health:", data["ultrasonic_health"])

    print("Green LED:", data["green_led"])

    print("Red LED:", data["red_led"])

    print("Buzzer:", data["buzzer"])

    print("Source:", data["source"])

    print("Uptime:", data["timestamp_uptime_s"], "seconds")

    print("===================================\n")


# ============================================================
# 15. OPTIONAL DJANGO HTTP TELEMETRY
# ============================================================

def send_to_django(data):
    try:
        return send_reading(
            API_ENABLED,
            API_BASE_URL,
            IOT_TOKEN,
            LOCKER_CODE,
            data,
            wlan,
        )
    except Exception as error:
        print("Telemetry error:", error)
        return False
    finally:
        gc.collect()


# ============================================================
# 16. MAIN PROGRAM
# ============================================================

def main():

    print("\n")
    print("SMART CAMPUS DELIVERY LOCKER SYSTEM")
    print("Raspberry Pi Pico W")
    print("Locker:", LOCKER_CODE)
    print("Location:", LOCKER_LOCATION)
    print("Starting simulation...")

    connect_wifi()

    last_send = time.ticks_ms()

    while True:

        try:

            if API_ENABLED and not wlan.isconnected():
                connect_wifi()

            data = collect_readings()

            print_readings(data)

            current_time = time.ticks_ms()

            elapsed = time.ticks_diff(
                current_time,
                last_send
            )

            if elapsed >= SEND_INTERVAL * 1000:

                send_to_django(data)

                last_send = current_time

            time.sleep(1)

        except KeyboardInterrupt:

            print("Simulation stopped")

            break

        except Exception as error:

            print("Main loop error:", error)

            red_led.value(1)
            green_led.value(0)
            buzzer.value(0)

            time.sleep(2)


try:

    main()

finally:

    green_led.value(0)
    red_led.value(0)
    buzzer.value(0)

    print("Locker simulation ended")
