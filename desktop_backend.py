"""Windows and macOS screen capture and normal desktop controls."""
import sys
import threading
import time

import numpy as np

TITLE = 'Silly Linguine Cat Simulator Deluxe Online'


def find_game():
    import pywinctl
    windows = [window for window in pywinctl.getWindowsWithTitle(TITLE)
               if window.title == TITLE]
    if not windows:
        raise RuntimeError('Open the game first. On macOS, allow Accessibility access.')
    return windows[0]


class Inputs:
    def __init__(self, window, stopped, dry_run=False, log=print, portal=None, crop=None):
        from pynput import keyboard, mouse
        self.window, self.stopped, self.dry_run = window, stopped, dry_run
        self.portal, self.crop = portal, crop
        self.keyboard, self.mouse = keyboard.Controller(), mouse.Controller()
        self.keys, self.buttons = keyboard.Key, mouse.Button
        self.geometry = tuple(window.box)
        self.listener = keyboard.Listener(on_press=self.on_press)
        self.listener.start()
        if sys.platform == 'darwin' and not self.listener.IS_TRUSTED:
            self.listener.stop()
            raise RuntimeError('Allow Accessibility and Input Monitoring for the helper, then restart.')

    def on_press(self, key):
        if key == self.keys.f8:
            self.stopped.set()

    def check(self):
        if self.stopped.is_set():
            raise InterruptedError('Stopped.')
        if not self.window.isActive:
            raise InterruptedError('Paused because the game lost focus.')
        if tuple(self.window.box) != self.geometry:
            raise InterruptedError('The game moved or changed size. Select the game area again.')

    def focus(self):
        self.window.activate()
        time.sleep(.15)
        self.check()

    def key(self, key):
        self.check()
        if self.dry_run:
            return
        value = {'space':self.keys.space, 'Return':self.keys.enter,
                 'Escape':self.keys.esc}.get(key,key)
        self.keyboard.press(value)
        self.keyboard.release(value)

    def click(self, x, y):
        self.check()
        if not 0 <= x < 1280 or not 0 <= y < 720:
            raise RuntimeError('Click falls outside the game area.')
        if self.dry_run:
            return
        monitor = self.portal.monitor
        a,b,c,d = self.crop
        self.mouse.position = (
            round(monitor['left']+(a+x/1280*(c-a))*monitor['width']),
            round(monitor['top']+(b+y/720*(d-b))*monitor['height']))
        self.check()
        self.mouse.click(self.buttons.left)

    def text(self, value):
        self.check()
        if self.dry_run:
            return
        modifier = self.keys.cmd if sys.platform == 'darwin' else self.keys.ctrl
        with self.keyboard.pressed(modifier):
            self.keyboard.press('a')
            self.keyboard.release('a')
        for character in value:
            self.check()
            self.keyboard.type(character)

    def close(self):
        self.listener.stop()


class DesktopCapture:
    def __init__(self, status=print):
        self.status = status
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.stopped = threading.Event()
        self.image, self.at, self.error = None, 0., None
        self.monitor = None

    def start(self):
        threading.Thread(target=self._run,daemon=True).start()

    def _run(self):
        try:
            import mss
            with mss.mss() as capture:
                # A single primary display keeps capture and input coordinates
                # consistent across macOS Retina and Windows display scaling.
                self.monitor = dict(capture.monitors[1])
                if sys.platform == 'darwin':
                    import Quartz
                    if not Quartz.CGPreflightScreenCaptureAccess():
                        Quartz.CGRequestScreenCaptureAccess()
                        raise RuntimeError('Allow Screen Recording for the helper, then restart.')
                while not self.stopped.is_set():
                    stamp = time.monotonic()
                    image = np.asarray(capture.grab(self.monitor))[:,:,:3].copy()
                    if image.shape[1] != self.monitor['width'] or image.shape[0] != self.monitor['height']:
                        raise RuntimeError('Display capture scaling differs from input coordinates. Use standard display scaling.')
                    with self.lock:
                        self.image,self.at = image,stamp
                    if not self.ready.is_set():
                        self.ready.set()
                        self.status('Primary display connected. Select the game area on this display.')
                    self.stopped.wait(.006)
        except Exception as exc:
            self.error = str(exc)
            self.ready.set()
            self.status('Capture failed: '+self.error)

    def frame(self, crop=None, after=None):
        from capture import game_frame
        if self.error:
            raise RuntimeError(self.error)
        with self.lock:
            image,at = self.image,self.at
        if image is None or time.monotonic()-at>2:
            raise RuntimeError('Waiting for a fresh display frame.')
        if crop is None:
            return image.copy()
        if at == after:
            return None,at
        return game_frame(image,crop),at

    def close(self):
        self.stopped.set()
