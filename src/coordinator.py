import asyncio

from remote import Remote

# evdev keycodes the two keypads emit (the full map, bound or not)
MUTE_CODE = 113
VOLUME_DOWN_CODE = 114
VOLUME_UP_CODE = 115
F1_CODE = 59
F2_CODE = 60
F3_CODE = 61
F4_CODE = 62
F5_CODE = 63
F6_CODE = 64
ESCAPE_CODE = 1
TAB_CODE = 15
EQUALS_CODE = 13
NUM_LOCK_CODE = 69
SLASH_CODE = 98
STAR_CODE = 55
BACKSPACE_CODE = 14
NUM_7_CODE = 71
NUM_8_CODE = 72
NUM_9_CODE = 73
MINUS_CODE = 74
NUM_4_CODE = 75
NUM_5_CODE = 76
NUM_6_CODE = 77
PLUS_CODE = 78
NUM_1_CODE = 79
NUM_2_CODE = 80
NUM_3_CODE = 81
NUM_0_CODE = 82
PERIOD_CODE = 83
ENTER_CODE = 96

# 6 key macropad triggers
MACROPAD_VOLUME_UP_TRIGGER = F1_CODE
MACROPAD_VOLUME_DOWN_TRIGGER = F4_CODE
MACROPAD_TOGGLE_SURROUND_MODE_TRIGGER = F2_CODE

# numpad triggers
NUMPAD_VOLUME_DOWN_TRIGGER = NUM_1_CODE
NUMPAD_VOLUME_UP_TRIGGER = NUM_2_CODE
NUMPAD_TV_MODE_TRIGGER = NUM_4_CODE
NUMPAD_DJ_MODE_TRIGGER = NUM_5_CODE
NUMPAD_KITCHEN_SPEAKERS_OFF_TRIGGER = NUM_7_CODE
NUMPAD_KITCHEN_SPEAKERS_ON_TRIGGER = NUM_8_CODE
NUMPAD_DISCO_LIGHT_WHITE_TRIGGER = BACKSPACE_CODE
NUMPAD_DISCO_LIGHT_YELLOW_TRIGGER = MINUS_CODE
NUMPAD_DISCO_LIGHT_RED_TRIGGER = PLUS_CODE
NUMPAD_DISCO_LIGHT_TOGGLE_TRIGGER = ENTER_CODE
NUMPAD_DISCO_LIGHT_TOGGLE_FADE_TRIGGER = STAR_CODE
NUMPAD_DISCO_LIGHT_OFF_TRIGGER = NUM_3_CODE
NUMPAD_SPOTIFY_DARK_MODE_TRIGGER = TAB_CODE
NUMPAD_TV_POWER_TRIGGER = EQUALS_CODE
NUMPAD_TOGGLE_SURROUND_MODE_TRIGGER = NUM_0_CODE
NUMPAD_PAUSE_TRIGGER = PERIOD_CODE
NUMPAD_REACTIVE_MODE_TRIGGER = NUM_9_CODE


class Coordinator:
    def __init__(self, remote: Remote):
        self.remote = remote
        self.current_task = None
        self.holding = False

    def start_task(self, promise):
        self.current_task = asyncio.create_task(promise)

    def start_hold(self, send_start):
        """Begin a volume hold. `holding` is True only while a send_start that
        succeeded is waiting for its key release."""
        if self.holding:
            return
        send_start()
        self.holding = True

    def stop_hold(self):
        """End a volume hold. `holding` is cleared even when the IR send fails,
        so one failed send_stop cannot leave the volume keys dead."""
        if not self.holding:
            return
        try:
            self.remote.stop_holding_volume_button()
        finally:
            self.holding = False

    def handle_keyboard_event(self, event):
        # key press
        if event.value == 1:
            # One IR transmitter: a key pressed while a macro task is still
            # sending is dropped (volume included) rather than interleaved.
            if self.current_task and not self.current_task.done():
                return

            if (
                event.code == MACROPAD_VOLUME_DOWN_TRIGGER
                or event.code == NUMPAD_VOLUME_DOWN_TRIGGER
            ):
                self.start_hold(self.remote.start_holding_volume_down)

            elif (
                event.code == MACROPAD_VOLUME_UP_TRIGGER
                or event.code == NUMPAD_VOLUME_UP_TRIGGER
            ):
                self.start_hold(self.remote.start_holding_volume_up)

            elif event.code == NUMPAD_KITCHEN_SPEAKERS_ON_TRIGGER:
                self.start_task(self.remote.turn_kitchen_speakers_on())

            elif event.code == NUMPAD_KITCHEN_SPEAKERS_OFF_TRIGGER:
                self.start_task(self.remote.turn_kitchen_speakers_off())

            elif (
                event.code == MACROPAD_TOGGLE_SURROUND_MODE_TRIGGER
                or event.code == NUMPAD_TOGGLE_SURROUND_MODE_TRIGGER
            ):
                self.start_task(self.remote.toggle_surround_mode())

            elif event.code == NUMPAD_DJ_MODE_TRIGGER:
                self.start_task(self.remote.switch_to_dj_mode())

            elif event.code == NUMPAD_TV_MODE_TRIGGER:
                self.start_task(self.remote.switch_to_tv_mode())

            elif event.code == NUMPAD_DISCO_LIGHT_WHITE_TRIGGER:
                self.start_task(self.remote.turn_disco_light_white())

            elif event.code == NUMPAD_DISCO_LIGHT_YELLOW_TRIGGER:
                self.start_task(self.remote.turn_disco_light_yellow())

            elif event.code == NUMPAD_DISCO_LIGHT_RED_TRIGGER:
                self.start_task(self.remote.turn_disco_light_red())

            elif event.code == NUMPAD_DISCO_LIGHT_TOGGLE_TRIGGER:
                self.start_task(self.remote.toggle_disco_ball_motor())

            elif event.code == NUMPAD_DISCO_LIGHT_TOGGLE_FADE_TRIGGER:
                self.start_task(self.remote.toggle_disco_light_fade())

            elif event.code == NUMPAD_DISCO_LIGHT_OFF_TRIGGER:
                self.start_task(self.remote.turn_disco_light_off())

            elif event.code == NUMPAD_SPOTIFY_DARK_MODE_TRIGGER:
                self.start_task(self.remote.toggle_spotify_dark_mode())

            elif event.code == NUMPAD_TV_POWER_TRIGGER:
                self.start_task(self.remote.toggle_tv_power())

            elif event.code == NUMPAD_PAUSE_TRIGGER:
                self.start_task(self.remote.pause())

            elif event.code == NUMPAD_REACTIVE_MODE_TRIGGER:
                self.start_task(self.remote.enable_reactive_mode())

        # key release
        elif event.value == 0:
            if event.code in (
                MACROPAD_VOLUME_DOWN_TRIGGER,
                NUMPAD_VOLUME_DOWN_TRIGGER,
                MACROPAD_VOLUME_UP_TRIGGER,
                NUMPAD_VOLUME_UP_TRIGGER,
            ):
                self.stop_hold()
