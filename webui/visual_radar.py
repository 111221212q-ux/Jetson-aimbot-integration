"""Expose the most recent inference direction cue to the USB console."""

import socket
from threading import Thread
import time


GAMES = {'delta-force', 'apex', 'cs2', 'valorant'}
MAX_MASK = (1 << 9) - 1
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
        Thread(target=self.receive, daemon=True).start()

    def receive(self):
        while True:
            packet = self.socket.recv(33)
            if len(packet) >= 33:
                continue
            try:
                version, game, mask = packet.decode('ascii').split()
                mask = int(mask)
            except ValueError:
                continue
            if version == '1' and game in GAMES and 0 <= mask <= MAX_MASK:
                self.latest = time.monotonic(), game, mask

    def state(self):
        latest = self.latest
        if latest is None or time.monotonic() - latest[0] >= FRESH_SECONDS:
            return {'game': None, 'mask': 0}
        return {'game': latest[1], 'mask': latest[2]}
