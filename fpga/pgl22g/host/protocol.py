"""Stop-and-wait protocol for the single-slice UART replay design."""

from binascii import crc_hqx
from dataclasses import dataclass
from struct import Struct

SOF, EOF, ESC = 0x7E, 0x7F, 0x7D
PING, INFO, RESET = 1, 2, 3
WRITE, RUN, READ, CYCLES, STATUS = range(0x10, 0x15)
EMPTY, LOADED, COMPLETE = range(3)
OK, BAD_CRC, BAD_FRAME, BAD_CMD, BAD_SEQ = range(5)
HEADER = Struct("<BBHH")
SUMMARY = Struct("<BBHHH")
RESULT = Struct("<Bii")
MAX_FRAME = 2 + 2 * (HEADER.size + SUMMARY.size + RESULT.size * 256 + 2)


class ProtocolError(ValueError):
    pass


def frame(body):
    raw = body + crc_hqx(body, 0xffff).to_bytes(2, "big")
    data = bytearray([SOF])
    for b in raw:
        if b in (SOF, EOF, ESC):
            data.extend((ESC, b ^ 0x20))
        else:
            data.append(b)
    data.append(EOF)
    return bytes(data)


def request(command, batch, payload=b""):
    return frame(HEADER.pack(1, command, batch, len(payload)) + payload)


@dataclass(frozen=True)
class Reply:
    status: int
    phase: int
    loaded: int
    cycles: int
    count: int
    data: bytes


def decode(packet, command, batch):
    if not packet or packet[-1] != EOF:
        raise TimeoutError("incomplete UART response")
    if packet[0] != SOF or len(packet) > MAX_FRAME:
        raise ProtocolError("bad response envelope")
    raw = bytearray()
    escaped = False
    for b in packet[1:-1]:
        if escaped:
            b ^= 0x20
            if b not in (SOF, EOF, ESC):
                raise ProtocolError("bad escape")
            escaped = False
        elif b == ESC:
            escaped = True
            continue
        elif b in (SOF, EOF):
            raise ProtocolError("unexpected delimiter")
        raw.append(b)
    if escaped or len(raw) < HEADER.size + SUMMARY.size + 2:
        raise ProtocolError("short response")
    if crc_hqx(raw, 0xffff):
        raise ProtocolError("bad response CRC")
    version, op, seq, size = HEADER.unpack_from(raw)
    if (version, op, seq) != (1, command | 0x80, batch):
        raise ProtocolError("wrong response version, command or batch")
    if size != len(raw) - HEADER.size - 2:
        raise ProtocolError("bad response length")
    reply = Reply(*SUMMARY.unpack_from(raw, HEADER.size),
                  bytes(raw[HEADER.size + SUMMARY.size:-2]))
    if reply.phase not in (EMPTY, LOADED, COMPLETE) or reply.loaded > 256 or reply.count > 256:
        raise ProtocolError("invalid controller state")
    expected = {INFO: 4, READ: reply.count * RESULT.size}.get(command, 0)
    if len(reply.data) != (expected if reply.status == OK else 0):
        raise ProtocolError("unexpected response payload")
    return reply


class Client:
    def __init__(self, exchange):
        self.exchange = exchange

    def call(self, command, batch=0, payload=b""):
        try:
            reply = decode(self.exchange(request(command, batch, payload)), command, batch)
        except TimeoutError:
            # Never replay a potentially committed write or run.
            if command not in (WRITE, RUN):
                raise
            reply = self.call(STATUS, batch)
            if reply.phase != (LOADED if command == WRITE else COMPLETE):
                raise ProtocolError(f"uncertain command {command} for batch {batch}")
        if reply.status != OK:
            raise ProtocolError(f"batch {batch} command {command:#04x} status {reply.status}")
        return reply

    def initialize(self):
        self.call(PING)
        if self.call(INFO).data != b"PEI8":
            raise ProtocolError("unexpected device identity")
        if self.call(RESET) != Reply(OK, EMPTY, 0, 0, 0, b""):
            raise ProtocolError("reset failed")

    def replay(self, batch, words):
        if not 1 <= len(words) <= 256:
            raise ValueError("expected 1..256 input words")
        payload = b"".join(w.to_bytes(4, "little") for w in words)
        loaded = self.call(WRITE, batch, payload)
        if loaded.phase != LOADED or loaded.loaded != len(words):
            raise ProtocolError(f"batch {batch} failed to load")
        run = self.call(RUN, batch)
        if (run.phase != COMPLETE or run.cycles != len(words) + 4 or
                run.loaded or run.count > len(words)):
            raise ProtocolError(f"batch {batch} bad completion: {run}")
        result = self.call(READ, batch)
        if run != Reply(result.status, result.phase, result.loaded, result.cycles, result.count, b""):
            raise ProtocolError(f"batch {batch} changed during readback")
        records = list(RESULT.iter_unpack(result.data))
        prev = -1
        for tick, _, _ in records:
            if not prev < tick < len(words):
                raise ProtocolError(f"batch {batch} bad timestamp {tick}")
            prev = tick
        return records
