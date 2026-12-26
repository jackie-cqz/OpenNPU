"""Protocol fault and capacity checks against the RX/TX pins, never a live board."""
from pathlib import Path
import sys

from protocol import (BAD_CMD, BAD_CRC, BAD_FRAME, BAD_SEQ, COMPLETE, CYCLES, EMPTY,
                      HEADER, PING, READ, RESET, RUN, STATUS, WRITE, Client, decode,
                      frame, request)
from uart_host import simulated


def check(exchange):
    client = Client(exchange)
    client.initialize()

    def reject(packet, cmd, status, seq=0):
        reply = decode(exchange(packet), cmd, seq)
        if reply.status != status:
            raise AssertionError(f"command {cmd}: wanted error {status}, got {reply}")

    reject(request(READ, 0), READ, BAD_SEQ)
    reject(request(RUN, 0), RUN, BAD_SEQ)
    reject(request(0x42, 0), 0x42, BAD_CMD)
    reject(frame(HEADER.pack(2, PING, 0, 0)), PING, BAD_FRAME)
    reject(frame(HEADER.pack(1, WRITE, 0, 8) + bytes(4)), WRITE, BAD_FRAME)
    for n in (0, 3, 1028):
        reject(request(WRITE, 0, bytes(n)), WRITE, BAD_FRAME)
    # A new start delimiter must discard the previous unfinished request.
    if exchange(request(WRITE, 0, bytes(8))[:-3]):
        raise AssertionError("truncated frame got a response")
    if client.call(STATUS).phase != EMPTY:
        raise AssertionError("malformed command changed replay state")

    # Keep an unfinished dot product across malformed traffic.
    if client.replay(0, [0x03020103]):
        raise AssertionError("premature result")
    corrupt = bytearray(request(WRITE, 1, bytes(1024)))
    corrupt[7] ^= 1
    reject(corrupt, WRITE, BAD_CRC, 1)
    reject(request(RUN, 0), RUN, BAD_SEQ)
    reject(request(WRITE, 2, bytes(4)), WRITE, BAD_SEQ, 2)
    client.call(WRITE, 1, bytes.fromhex("04030205") + bytes(16))
    reject(request(WRITE, 1, bytes(4)), WRITE, BAD_SEQ, 1)
    client.call(RUN, 1)
    record = client.call(READ, 1)
    if record.data != bytes.fromhex("04 0f000000 0e000000"):
        raise AssertionError(f"lost partial sum: {record}")
    if client.call(CYCLES, 1).cycles != 9 or client.call(STATUS, 1).phase != COMPLETE:
        raise AssertionError("incorrect completion summary")

    # Max payloads, escaped data and ID bytes, and 256 consecutive results.
    client.call(RESET)
    word = 0x077f7e7d
    client.replay(0, [word] * 4)
    got = client.replay(1, [word] * 256)
    if got != [(i, 125 * 126, 125 * 127) for i in range(256)]:
        raise AssertionError("full RAM readback mismatch")
    if client.call(PING, 0x7e7f).phase != COMPLETE:
        raise AssertionError("escaped batch ID mismatch")
    client.initialize()
    if client.replay(0, [0] * 4):
        raise AssertionError("pending results survived RESET")


if __name__ == "__main__":
    for name in sys.argv[1:]:
        with simulated(Path(name).resolve()) as channel:
            check(channel)
        print(f"PASS {name} UART framing, rejection, recovery and capacity")
