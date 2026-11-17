"""Receive stereo level snapshots on the private USB network."""

from ipaddress import ip_address, ip_network
import socket
import threading
import time


PORT = 18805
USB_NET = ip_network('192.168.55.0/24')
SOURCE_TIMEOUT = 2.0  # Allow one missed 1 Hz idle heartbeat.
MAX_PACKET = 64
FLOOR_DB = -90.0
GAMES = {'delta-force', 'cs2', 'apex', 'valorant', 'manual'}


def parse_levels(packet):
    try:
        version, source, left, right = packet.decode('ascii').split()
        left, right = float(left), float(right)
    except ValueError:
        return None
    if version != '1' or source not in GAMES | {'idle', 'error'}:
        return None
    if not (FLOOR_DB <= left <= 0 and FLOOR_DB <= right <= 0):
        return None
    return source, left, right


class AudioRadar:
    def __init__(self, bind, port=PORT):
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._socket.bind((bind, port))
        except OSError:
            self._socket.close()
            raise
        self._peers = USB_NET if bind != '127.0.0.1' else ip_network('127.0.0.0/8')
        self._latest = None
        threading.Thread(target=self._receive, daemon=True).start()

    def _receive(self):
        while True:
            packet, (peer, _) = self._socket.recvfrom(MAX_PACKET + 1)
            if len(packet) <= MAX_PACKET and ip_address(peer) in self._peers:
                sample = parse_levels(packet)
                if sample is not None:
                    self._latest = (time.monotonic(), sample)

    def state(self):
        latest = self._latest
        if latest is None or time.monotonic() - latest[0] > SOURCE_TIMEOUT:
            return {'status': 'offline'}
        source, left, right = latest[1]
        if source not in GAMES:
            return {'status': source}
        return {'status': 'live', 'game': source, 'left_db': left, 'right_db': right}
