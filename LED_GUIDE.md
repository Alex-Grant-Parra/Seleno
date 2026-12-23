# SELENO LED Guide

The front panel has five status LEDs (on the MCP23017). The Pi decides what they show, in `utils/LEDmanager.py`. The ESP32 only drives them, through `{"cmd":"led", ...}` (see `esp32-firmware/PROTOCOL.md`).

The ESP32's board LED (IO2) is kept for debugging. It answers `led: "board"`, but the LED manager never uses it.

- Red: error or unsafe condition
- Yellow: movement
- Green: tracking
- Blue: system alive, ESP32 link, command in progress
- White: short event flashes

## How the LEDs combine

LEDs don't strictly override each other by priority. They combine like this:

1. **Red takes over.** While an error is showing, yellow, green and blue are forced off and the movement, tracking and busy states are cleared.
2. **Yellow and green share one slot.** Movement wins over tracking: starting a move clears tracking, and starting tracking clears movement.
3. **Blue runs alongside** yellow or green.
4. **White flashes over everything** for a moment, then every LED goes back to its current state.

## What each LED means

### Red: error

| Pattern | Meaning |
|---|---|
| Fast blink (160 ms) | Critical: **emergency stop** active |
| Solid | Fault that needs attention |

Fast blink comes from:
- ESP32 `estop` event (the button or the protocol)

Solid comes from:
- TMC2209 `driver_fault` or `driver_lost`
- Slew refused by the motion planner or ESP32
- Tracking loop halted (e.g. the Sun watchdog)
- No site set (latitude/longitude) when tracking starts
- Invalid RA/Dec
- Capture failed

Red clears when the e-stop is released or the next goto starts. It doesn't show when the ESP32 link fails, because the ESP32 is what drives the LEDs.

### Yellow: movement

| Pattern | Meaning |
|---|---|
| Solid | Parking (moves started with `movement="homing"`) |
| Blink (700 ms) | Slewing: a goto, its refinement moves, and plate-solve calibration moves |

### Green: tracking

| Pattern | Meaning |
|---|---|
| Solid | Target centred and tracking |
| Slow blink (1.8 s) | Tracking heartbeat: `set_tracking(True, pulse=True)`. Supported, but not used yet |

### Blue: system and link

| Pattern | Meaning |
|---|---|
| Solid | Idle and ready, with the Pi connected to the ESP32. It comes back on when the link reconnects |
| Blink (1.4 s) | Command in progress (goto, capture) |
| Off | Pi client shut down, or an error is showing |

### White: event flashes

| Flashes | Event | In use |
|---|---|---|
| 2 × 160 ms | Capture started | yes |
| 1 × 120 ms | Tracking locked / capture finished OK | yes |
| 2 × 80 ms (quick) | Capture failed | yes |
| 1 × 180 ms | Parking complete | yes |
| 1 × 160 ms | Homing complete | not called yet |
| 2 × 140 ms (major) / 1 × 100 ms | Target acquired | not called yet |

## Front-panel settings

- **Panel LEDs** toggle: mutes all LEDs, including the board LED. It's saved in NVS as `ledmute`.
- **LED test** screen: steps through each LED one at a time and can turn them all on or off. While it's open, the ESP32 refuses `led` commands with "LED test running on the front panel". When you leave the screen, the LEDs go back as they were.

## Python API

```python
from utils.LEDmanager import get_led_manager
leds = get_led_manager()

# States (each call works out the whole panel and sends only what changed)
leds.set_ui_connected(True)            # blue solid/off
leds.set_movement("slewing")           # yellow blink; "homing" = solid; None = clear
leds.set_tracking(True, pulse=False)   # green solid (pulse=True: slow blink)
leds.set_command_busy(True)            # blue blink
with leds.command_scope(): ...         # busy for the duration of the block
leds.set_error(True, critical=True)    # red fast blink (critical=False: solid)
leds.clear_error()
leds.set_idle()                        # clear everything, blue solid
leds.apply()                           # re-send the current state
leds.shutdown()                        # blue off

# White flashes (each runs in a background thread)
leds.flash_capture_started()
leds.flash_command_complete(success=True)
leds.flash_tracking_locked()
leds.flash_parking_complete()
leds.flash_homing_complete()
leds.flash_target_acquired(major=True)
```
