import asyncio
import os
import traceback
from enum import Enum, StrEnum

import lirc
import requests
from qlcplus import set_mode as qlc_set_mode

from logger import CompoundException, logger

HA_BASE_URL = os.environ.get("HA_BASE_URL", "http://localhost:8123")
HA_TOKEN = os.environ.get("HA_TOKEN", "")  # long-lived access token; set in .env (see .env.example)
HA_DISCO_ENTITY = os.environ.get("HA_DISCO_ENTITY", "switch.disco_ball")
HA_PAUSE_ENTITY = os.environ.get("HA_PAUSE_ENTITY", "media_player.living_room")
HA_TIMEOUT_SECONDS = 2
QLC_TIMEOUT_SECONDS = 1.5


class RemoteID(StrEnum):
    ONKYO = "onkyo"
    ROKU = "roku"


class OnkyoButton(StrEnum):
    KEY_POWER = "KEY_POWER"
    BTN_1 = "BTN_1"
    GOTO_TV_INPUT = "BTN_1"
    BTN_2 = "BTN_2"
    GOTO_DJ_INPUT = "BTN_2"
    BTN_3 = "BTN_3"
    BTN_4 = "BTN_4"
    BTN_5 = "BTN_5"
    BTN_6 = "BTN_6"
    BTN_7 = "BTN_7"
    BTN_8 = "BTN_8"
    BTN_9 = "BTN_9"
    KEY_VOLUMEDOWN = "KEY_VOLUMEDOWN"
    KEY_VOLUMEUP = "KEY_VOLUMEUP"
    STEREO = "STEREO"
    SURROUND = "SURROUND"
    BTN_LISTENINGMODE_LEFT = "BTN_LISTENINGMODE_LEFT"
    BTN_LISTENINGMODE_RIGHT = "BTN_LISTENINGMODE_RIGHT"
    BTN_CH_SEL = "BTN_CH_SEL"
    BTN_LEVEL_MINUS = "BTN_LEVEL_MINUS"
    BTN_LEVEL_PLUS = "BTN_LEVEL_PLUS"
    KEY_SETUP = "KEY_SETUP"
    KEY_TV_POWER = "KEY_TV_POWER"


class RokuButton(StrEnum):
    POWER = "POWER"
    HOME = "HOME"
    BACK = "BACK"
    UP = "UP"
    PLAY_PAUSE = "PLAY_PAUSE"
    LEFT = "LEFT"
    RIGHT = "RIGHT"
    DOWN = "DOWN"
    OK = "OK"
    BACK_A_LITTLE_BIT = "BACK_A_LITTLE_BIT"
    STAR = "STAR"
    REWIND = "REWIND"
    FAST_FORWARD = "FAST_FORWARD"
    BUTTON_1 = "BUTTON_1"
    BUTTON_2 = "BUTTON_2"
    NETFLIX = "NETFLIX"
    DISNEY_PLUS = "DISNEY_PLUS"
    APPLE_TV = "APPLE_TV"
    PARAMOUNT_PLUS = "PARAMOUNT_PLUS"
    VOLUME_UP = "VOLUME_UP"
    VOLUME_DOWN = "VOLUME_DOWN"
    MUTE = "MUTE"


class HoldTime(Enum):
    KITCHEN_SPEAKERS = 3.5


# singleton pattern
class Remote:
    def __init__(self, client: lirc.Client):
        self.client = client
        self.direct_mode = True
        self._spotlight_wanted: str | None = None
        self._spotlight_worker: asyncio.Task | None = None

    def send_spotlight_mode(self, mode: str) -> None:
        """
        Ask for a spotlight mode and return at once; must be called on the loop.

        The QLC+ call blocks for up to QLC_TIMEOUT_SECONDS when the lighting
        host is down, so it never runs on the event loop: one worker task
        applies requests in a thread, one at a time. Latest wins: a request
        made while another is in flight replaces any request still waiting.
        """
        self._spotlight_wanted = mode
        if self._spotlight_worker is None or self._spotlight_worker.done():
            self._spotlight_worker = asyncio.create_task(self._apply_spotlight_modes())

    async def _apply_spotlight_modes(self):
        while self._spotlight_wanted is not None:
            mode, self._spotlight_wanted = self._spotlight_wanted, None
            await asyncio.to_thread(self._set_spotlight_mode, mode)

    @staticmethod
    def _set_spotlight_mode(mode: str) -> None:
        """Blocking QLC+ call (worker thread). Logs every failure, raises none:
        a dead lighting server must never reach the keypad loop."""
        try:
            known = qlc_set_mode(mode, timeout=QLC_TIMEOUT_SECONDS)
        except Exception as error:
            logger.error(f"QLC+ call failed, spotlight '{mode}' ignored: {error}")
            return
        if known:
            logger.info(f"spotlight: {mode}")
        else:
            logger.error(f"Unknown spotlight mode: {mode}")

    # UTILS
    def send_to_remote(self, remote_id, msg):
        try:
            self.client.send_once(remote_id, msg)
        except CompoundException:
            logger.error(traceback.format_exc())

    async def send_to_remote_then_sleep(self, remote_id, msg, times):
        try:
            for _ in range(times):
                self.send_to_remote(remote_id, msg)
                await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            logger.info("send_to_remote_then_sleep was cancelled")

    async def send_to_onkyo_then_sleep(self, msg, times=1):
        await self.send_to_remote_then_sleep(RemoteID.ONKYO, msg, times)

    async def send_to_roku_then_sleep(self, msg, times=1):
        await self.send_to_remote_then_sleep(RemoteID.ROKU, msg, times)

    async def press_and_hold_to_onkyo(self, msg, seconds=0):
        try:
            self.client.send_start(RemoteID.ONKYO, msg)
            await asyncio.sleep(seconds)
            self.client.send_stop(RemoteID.ONKYO, msg)
            await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            self.client.send_stop(RemoteID.ONKYO, msg)
            logger.info("press_and_hold_to_onkyo was cancelled")

    # VOLUME CONTROLS
    # These run inside the key handler and let lirc failures (TimeoutError,
    # lirc.exceptions.LircError) propagate: the coordinator resets its hold
    # state and the device supervisor replaces the lirc client.
    def start_holding_volume_down(self):
        logger.info("volume down")
        self.client.send_start(RemoteID.ONKYO, OnkyoButton.KEY_VOLUMEDOWN)

    def start_holding_volume_up(self):
        logger.info("volume up")
        self.client.send_start(RemoteID.ONKYO, OnkyoButton.KEY_VOLUMEUP)

    def stop_holding_volume_button(self):
        logger.info("done with volume buttons")
        self.client.send_stop()

    # RECEIVER INPUT
    async def switch_to_dj_mode(self):
        logger.info("switching to dj mode")
        await self.send_to_onkyo_then_sleep(OnkyoButton.GOTO_DJ_INPUT)
        logger.info("done switching to dj mode")

    async def switch_to_tv_mode(self):
        logger.info("switching to tv mode")
        await self.send_to_onkyo_then_sleep(OnkyoButton.GOTO_TV_INPUT)
        logger.info("done switching to tv mode")

    # KITCHEN SPEAKERS
    async def turn_kitchen_speakers_off(self):
        logger.info("turning kitchen speakers off")

        try:
            await self.clear_menu_state()
            await self.send_to_onkyo_then_sleep(OnkyoButton.BTN_CH_SEL, 5)
            await self.press_and_hold_to_onkyo(
                OnkyoButton.BTN_LEVEL_MINUS, HoldTime.KITCHEN_SPEAKERS.value
            )
            await self.send_to_onkyo_then_sleep(OnkyoButton.BTN_CH_SEL, 1)
            await self.press_and_hold_to_onkyo(
                OnkyoButton.BTN_LEVEL_MINUS, HoldTime.KITCHEN_SPEAKERS.value
            )
            await self.send_to_onkyo_then_sleep(OnkyoButton.BTN_LEVEL_MINUS, 4)

        except asyncio.CancelledError:
            logger.info("turn_kitchen_speakers_off was cancelled")

        logger.info("done turning kitchen speakers off")

    async def turn_kitchen_speakers_on(self):
        logger.info("turning kitchen speakers on")

        try:
            await self.clear_menu_state()
            await self.send_to_onkyo_then_sleep(OnkyoButton.BTN_CH_SEL, 5)
            await self.press_and_hold_to_onkyo(
                OnkyoButton.BTN_LEVEL_PLUS, HoldTime.KITCHEN_SPEAKERS.value
            )
            await self.send_to_onkyo_then_sleep(OnkyoButton.BTN_LEVEL_MINUS, 4)
            await self.send_to_onkyo_then_sleep(OnkyoButton.BTN_CH_SEL, 1)
            await self.press_and_hold_to_onkyo(
                OnkyoButton.BTN_LEVEL_PLUS, HoldTime.KITCHEN_SPEAKERS.value
            )
            await self.send_to_onkyo_then_sleep(OnkyoButton.BTN_LEVEL_MINUS, 4)

        except asyncio.CancelledError:
            logger.info("turn_kitchen_speakers_on was cancelled")

        logger.info("done turning kitchen speakers on")

    async def clear_menu_state(self):
        logger.info("clearing menu state async")
        await self.send_to_onkyo_then_sleep(OnkyoButton.KEY_SETUP, 2)

    # SURROUND SOUND MODE
    async def switch_to_all_channel_stereo(self):
        logger.info("switching to all channel stereo")
        await self.send_to_onkyo_then_sleep(OnkyoButton.STEREO)
        await self.send_to_onkyo_then_sleep(OnkyoButton.BTN_LISTENINGMODE_LEFT, 4)
        logger.info("done switching to all channel stereo")

    async def switch_to_direct(self):
        logger.info("switching to direct")
        await self.send_to_onkyo_then_sleep(OnkyoButton.STEREO)
        await self.send_to_onkyo_then_sleep(OnkyoButton.BTN_LISTENINGMODE_LEFT)
        logger.info("done switching to direct")

    async def toggle_surround_mode(self):
        logger.info("toggling surround mode between all channel stereo and direct")

        await self.clear_menu_state()

        if not self.direct_mode:
            await self.switch_to_direct()
            self.direct_mode = True

        else:
            await self.switch_to_all_channel_stereo()
            self.direct_mode = False

    # DISCO LIGHT CONTROLS (via QLC+ WebSocket)
    async def turn_disco_light_white(self):
        self.send_spotlight_mode("white")

    async def turn_disco_light_yellow(self):
        self.send_spotlight_mode("yellow_pretty")

    async def turn_disco_light_red(self):
        self.send_spotlight_mode("red")

    async def turn_disco_light_off(self):
        self.send_spotlight_mode("off")

    async def toggle_disco_ball_motor(self):
        logger.info("toggling disco ball motor")
        await self.call_ha_service("switch", "toggle", HA_DISCO_ENTITY)

    async def toggle_disco_light_fade(self):
        self.send_spotlight_mode("fade")

    async def enable_reactive_mode(self):
        self.send_spotlight_mode("reactive")

    async def toggle_spotify_dark_mode(self):
        logger.info("toggling spotify dark mode")
        await self.send_to_roku_then_sleep(RokuButton.LEFT)
        await asyncio.sleep(3)
        await self.send_to_roku_then_sleep(RokuButton.DOWN)
        await self.send_to_roku_then_sleep(RokuButton.LEFT, 2)
        await self.send_to_roku_then_sleep(RokuButton.OK)
        await self.send_to_roku_then_sleep(RokuButton.BACK)

    async def toggle_tv_power(self):
        logger.info("toggling TV power")
        await self.send_to_roku_then_sleep(RokuButton.POWER)

    async def call_ha_service(self, domain, service, entity_id):
        """Fire a Home Assistant service call without ever blocking or killing
        the keypad loop: runs in a thread, hard 2s timeout, errors logged."""

        def _post():
            requests.post(
                f"{HA_BASE_URL}/api/services/{domain}/{service}",
                headers={
                    "Authorization": f"Bearer {HA_TOKEN}",
                    "Content-Type": "application/json",
                },
                json={"entity_id": entity_id},
                timeout=HA_TIMEOUT_SECONDS,
            )

        try:
            await asyncio.to_thread(_post)
        except Exception as error:
            logger.error(f"HA call {domain}.{service} failed: {error}")

    async def pause_apple_tv(self):
        await self.call_ha_service("media_player", "media_play_pause", HA_PAUSE_ENTITY)

    async def pause(self):
        logger.info("pausing tv + apple tv")
        await asyncio.gather(
            self.send_to_roku_then_sleep(RokuButton.PLAY_PAUSE),
            self.pause_apple_tv(),
        )
