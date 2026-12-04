"""Expose the most recent inference direction cue to the USB console."""

import socket
from threading import Thread
import time


GAMES = {'delta-force', 'apex', 'cs2', 'valorant'}
MAX_MASK = (1 << 9) - 1
HIP_STATES = ('disabled', 'off', 'paused', 'waiting', 'tracking')
# Allow several 30 Hz inference updates before clearing the strip on source loss.
FRESH_SECONDS = 0.15


class VisualRadar:
    def __init__(self, port=18806):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.socket.bind(('127.0.0.1', port))
        except OSError:
            self.socket.close()
            raise
        self.latest = None
        self.latest_hip = None
        Thread(target=self.receive, daemon=True).start()

    def receive(self):
        while True:
            packet = self.socket.recv(33)
            if len(packet) >= 33:
                continue
            try:
                channel, game, value = packet.decode('ascii').split()
                value = int(value)
            except ValueError:
                continue
            if channel == '1' and game in GAMES and 0 <= value <= MAX_MASK:
                self.latest = time.monotonic(), game, value
            elif channel == '2' and game == 'delta-force' and 0 <= value < len(HIP_STATES):
                self.latest_hip = time.monotonic(), game, HIP_STATES[value]

    def state(self):
        now = time.monotonic()
        direction, hip = self.latest, self.latest_hip
        game, mask = (direction[1], direction[2]) if direction and now-direction[0] < FRESH_SECONDS else (None, 0)
        if hip and now-hip[0] < FRESH_SECONDS and game in (None, hip[1]):
            return {'game': hip[1], 'mask': mask, 'hip': hip[2]}
        # The panel is told that a game with hip tracking has no status yet, so it
        # never has to identify the game itself.
        if game == 'delta-force':
            return {'game': game, 'mask': mask, 'hip': 'unavailable'}
        return {'game': game, 'mask': mask}
