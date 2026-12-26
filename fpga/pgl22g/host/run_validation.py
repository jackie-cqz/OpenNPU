"""Run the same input stream through each Verilated PE and check every valid edge."""

import argparse
from itertools import zip_longest
from pathlib import Path
import subprocess

from reference import LATENCY, reference, vectors


def expected_trace(beats):
    lines = [f"{t} {x} {y}" for t, x, y in reference(beats)]
    lines.append(f"END {len(beats)}")
    return lines


def check_trace(lines, expected):
    """A sparse trace plus an end marker detects extra, lost and shifted results."""
    for index, (ref, got) in enumerate(zip_longest(expected, lines)):
        if ref != got:
            raise ValueError(f"event {index} (cycle ACC0 ACC1): expected {ref!r}, got {got!r}")


def run(sim, stimulus, trace, expected, *options):
    trace.unlink(missing_ok=True)
    subprocess.run([str(sim), f"+vectors={stimulus}", f"+trace={trace}", *options],
                   check=True, timeout=30)
    try:
        check_trace(trace.read_text(encoding="ascii").splitlines(), expected)
    except ValueError as error:
        raise SystemExit(f"FAIL {trace}: {error}") from error
    print(f"PASS {trace.stem} {trace.parent.name} pairs={len(expected) - 1} "
          f"latency={LATENCY} mismatches=0", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=1201)
    parser.add_argument("--batch", help="also replay through board RAM (1..256 or all)")
    args = parser.parse_args()
    batches = ()
    if args.batch == "all":
        batches = range(1, 257)
    elif args.batch is not None:
        if not args.batch.isdecimal() or not 1 <= int(args.batch) <= 256:
            parser.error("--batch must be in 1..256 or all")
        batches = (int(args.batch),)
    beats = list(vectors(args.seed))
    expected = expected_trace(beats)
    directory = args.build / f"seed-{args.seed}"
    directory.mkdir(parents=True, exist_ok=True)
    stimulus = directory / "vectors.hex"
    stimulus.write_text("".join(f"{b.word():08x}\n" for b in beats), encoding="ascii")
    (directory / "expected.txt").write_text("\n".join(expected) + "\n", encoding="ascii")
    print(f"seed={args.seed} logical cycles={len(beats)}", flush=True)
    for variant in ("rtl", "rtl_160m"):
        build = args.build / variant
        run(build / "pe_sim", stimulus, directory / f"{variant}.txt", expected)
        for batch in batches:
            run(build / "board" / "board_sim", stimulus,
                directory / f"{variant}-board-{batch}.txt", expected, f"+batch={batch}")


if __name__ == "__main__":
    main()
