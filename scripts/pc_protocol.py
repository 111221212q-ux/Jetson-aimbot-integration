"""Negotiated square BGR frame protocol for the private USB link.

Each successful ACK commits the decoded base, including valid but expired frames.
Codec2 is zstd of XOR against the last ACKed frame; every reconstruction is CRC32
checked. All integers use network byte order; timestamps are integer microseconds.
"""
from dataclasses import dataclass
import struct

MAGIC = b'NPC1'
VERSION = 1
HEADER = struct.Struct('!4sHHIIQqqqqqIIIIIIII')
PING, PONG, HELLO, FRAME, ACK, STATUS = range(1, 7)
RAW, ZSTD, ZSTD_XOR = range(3)
ZSTD_FILTER = 3
ZSTD_FILTER4 = 4
RAW_NV12 = 5
DECODED, PUBLISHED = 1, 2
WIDTH = HEIGHT = 640
RAW_SIZE = WIDTH * HEIGHT * 3

@dataclass
class Header:
    kind: int
    payload_len: int = 0
    raw_len: int = 0
    sequence: int = 0
    capture_us: int = 0
    send_us: int = 0
    clock_offset_us: int = 0
    aux1: int = 0
    aux2: int = 0
    width: int = 0
    height: int = 0
    desktop_width: int = 0
    desktop_height: int = 0
    crc: int = 0
    codec: int = 0
    uncertainty_us: int = 0
    flags: int = 0
    version: int = 1

    def pack(self):
        return HEADER.pack(MAGIC, self.kind, self.version, self.payload_len, self.raw_len,
            self.sequence, self.capture_us, self.send_us, self.clock_offset_us,
            self.aux1, self.aux2, self.width, self.height, self.desktop_width,
            self.desktop_height, self.crc, self.codec, self.uncertainty_us, self.flags)

    @classmethod
    def unpack(cls, data):
        values = HEADER.unpack(data)
        if values[0] != MAGIC or values[2] not in (1,2) or not PING <= values[1] <= STATUS:
            raise ValueError('Invalid PC frame protocol')
        return cls(values[1], *values[3:],version=values[2])

def receive(sock):
    return Header.unpack(read_exact(sock, HEADER.size))

def read_exact(sock, size):
    data = bytearray(size)
    view = memoryview(data)
    position = 0
    while position < size:
        received = sock.recv_into(view[position:])
        if not received:
            raise EOFError('PC stream disconnected')
        position += received
    return data
