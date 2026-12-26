import unittest

from protocol import (Client, COMPLETE, EMPTY, HEADER, INFO, LOADED, OK, PING,
                      ProtocolError, READ, RESET, RUN, STATUS, SUMMARY, WRITE,
                      decode, frame, request)


def response(command, batch=0, *, phase=EMPTY, loaded=0, cycles=0, count=0, data=b""):
    body = SUMMARY.pack(OK, phase, loaded, cycles, count) + data
    return frame(HEADER.pack(1, command | 0x80, batch, len(body)) + body)


class ProtocolTests(unittest.TestCase):
    def test_wire_bytes(self):
        self.assertEqual(request(PING, 0).hex(), "7e010100000000e1e17f")
        packet = request(WRITE, 0x7d, b"\x7e\x7f")
        self.assertIn(b"\x7d\x5d", packet)
        self.assertIn(b"\x7d\x5e\x7d\x5f", packet)
        self.assertEqual(decode(response(INFO, data=b"PEI8"), INFO, 0).data, b"PEI8")

    def test_invalid_responses(self):
        bad_crc = bytearray(response(PING))
        bad_crc[7] ^= 1
        for packet in (bad_crc, response(PING, 3), response(RESET),
                       response(PING, count=257), response(PING, data=b"x"),
                       frame(HEADER.pack(1, 0x81, 0, 12) + bytes(8))):
            with self.subTest(packet=packet), self.assertRaises(ProtocolError):
                decode(packet, PING, 0)
        with self.assertRaises(TimeoutError):
            decode(response(PING)[:-1], PING, 0)

    def test_timeout_queries_status_without_reexecution(self):
        commands = []

        def exchange(packet):
            cmd = packet[2]
            commands.append(cmd)
            if cmd in (WRITE, RUN):
                return b""
            if cmd == STATUS and commands[-2] == WRITE:
                return response(STATUS, phase=LOADED, loaded=1)
            return response(cmd, phase=COMPLETE, cycles=5)

        self.assertEqual(Client(exchange).replay(0, [0]), [])
        self.assertEqual(commands, [WRITE, STATUS, RUN, STATUS, READ])
        with self.assertRaises(ProtocolError):
            Client(lambda p: response(STATUS) if p[2] == STATUS else b"").call(RUN)

    def test_bad_timestamps(self):
        def exchange(packet):
            cmd = packet[2]
            if cmd == WRITE:
                return response(WRITE, phase=LOADED, loaded=1)
            data = b"\x01" + bytes(8) if cmd == READ else b""
            return response(cmd, phase=COMPLETE, cycles=5, count=1, data=data)

        with self.assertRaisesRegex(ProtocolError, "timestamp"):
            Client(exchange).replay(0, [0])
