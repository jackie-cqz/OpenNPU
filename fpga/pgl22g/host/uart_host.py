"""Replay PE vectors over UART using physical hardware or Verilator RX/TX pins."""

import argparse
from contextlib import contextmanager
from pathlib import Path
import subprocess

from protocol import Client, EOF, MAX_FRAME
from reference import vectors
from run_validation import check_trace, expected_trace


@contextmanager
def simulated(executable):
    with subprocess.Popen([str(executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="ascii") as proc:
        def exchange(packet):
            print(packet.hex(), file=proc.stdin, flush=True)
            line = proc.stdout.readline()
            if not line:
                raise OSError(f"UART simulator exited: {executable}")
            return bytes.fromhex(line)

        yield exchange
    if proc.returncode:
        raise OSError(f"UART simulator failed with status {proc.returncode}")


@contextmanager
def physical(port, baud, timeout):
    try:
        import serial
    except ImportError as exc:
        raise SystemExit("Install pyserial for --port (simulation uses only Python stdlib)") from exc
    with serial.Serial(port, baudrate=baud, timeout=timeout, write_timeout=timeout) as link:
        link.reset_input_buffer()

        def exchange(packet):
            if link.write(packet) != len(packet):
                raise OSError("short UART write")
            return link.read_until(bytes([EOF]), size=MAX_FRAME)

        yield exchange


def validate(exchange, words, expected, batch_size, trace):
    client = Client(exchange)
    client.initialize()
    lines = []
    batches = 0
    for base in range(0, len(words), batch_size):
        chunk = words[base:base + batch_size]
        records = client.replay(batches & 0xffff, chunk)
        lines.extend(f"{base + t} {x} {y}" for t, x, y in records)
        batches += 1
    lines.append(f"END {len(words)}")
    trace.write_text("\n".join(lines) + "\n", encoding="ascii")
    check_trace(lines, expected)
    print(f"PASS {trace} batches={batches} cycles={len(words)} pairs={len(lines)-1} mismatches=0")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--sim", type=Path, nargs="+", metavar="UART_SIM")
    target.add_argument("--port", help="serial port, e.g. COM3")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--timeout", type=float, default=3.0)
    parser.add_argument("--batch", type=int, default=256)
    parser.add_argument("--build", type=Path, default=Path("build"))
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--fixture", type=Path, help="directory with vectors.hex and expected.txt")
    source.add_argument("--seed", type=int, default=1201)
    args = parser.parse_args()
    if not 1 <= args.batch <= 256 or args.timeout <= 0 or args.baud <= 0:
        parser.error("use --batch 1..256 and positive --baud and --timeout")
    if args.fixture:
        directory = args.fixture
        words = [int(line, 16) for line in (directory / "vectors.hex").read_text().splitlines()]
        expected = (directory / "expected.txt").read_text().splitlines()
    else:
        directory = args.build / f"seed-{args.seed}"
        beats = list(vectors(args.seed))
        words = [b.word() for b in beats]
        expected = expected_trace(beats)
    if not words or not all(0 <= w < 1 << 28 for w in words) or expected[-1:] != [f"END {len(words)}"]:
        parser.error("invalid stimulus or mismatched fixture length")
    directory.mkdir(parents=True, exist_ok=True)
    for executable in args.sim or [None]:
        if executable:
            label = f"{executable.parent.parent.name}-{executable.parent.name}"
            connection = simulated(executable.resolve())
        else:
            label = "hardware-uart"
            connection = physical(args.port, args.baud, args.timeout)
        trace = directory / f"{label}-batch-{args.batch}.txt"
        trace.unlink(missing_ok=True)
        with connection as exchange:
            try:
                validate(exchange, words, expected, args.batch, trace)
            except (OSError, ValueError) as exc:
                raise SystemExit(f"FAIL {label}: {exc}") from exc


if __name__ == "__main__":
    main()
