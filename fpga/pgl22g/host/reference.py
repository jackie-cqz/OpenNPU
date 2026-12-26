"""Independent signed dot products for the role-0 INT8 PE slice."""

from dataclasses import dataclass
from itertools import product
from random import Random


LATENCY = 4  # From the last accepted input edge to post-edge output sampling.


@dataclass(frozen=True)
class Beat:
    a: int = 0
    w0: int = 0
    w1: int = 0
    valid: bool = False
    first: bool = False
    last: bool = False
    reset: bool = False

    def word(self):
        if not all(-128 <= x <= 127 for x in (self.a, self.w0, self.w1)):
            raise ValueError("expected signed INT8 inputs")
        flags = self.valid | self.first << 1 | self.last << 2 | self.reset << 3
        return (flags << 24 | (self.w1 & 255) << 16 |
                (self.w0 & 255) << 8 | (self.a & 255))


def reference(beats):
    """Yield (cycle, acc0, acc1) only on valid output cycles.

    Keep the arithmetic separate from the packed multiplier. Groups are at
    most 256 products long, well inside the signed 29-bit accumulator range.
    """
    pending = {}
    acc0 = acc1 = 0
    for cycle, beat in enumerate(beats):
        if beat.reset:
            pending.clear()
            acc0 = acc1 = 0
            continue
        if beat.valid:
            if beat.first:
                acc0 = acc1 = 0
            acc0 += beat.a * beat.w0
            acc1 += beat.a * beat.w1
            if beat.last:
                pending[cycle + LATENCY] = (acc0, acc1)
        if cycle in pending:
            yield cycle, *pending.pop(cycle)
    if pending:
        raise ValueError("stimulus ended before all expected results drained")


def vectors(seed):
    """One deterministic stream, including idle clocks and synchronous resets."""
    reset = Beat(reset=True)
    # Poison data and both boundary flags must be ignored on an invalid cycle.
    bubble = Beat(-128, 127, -128, first=True, last=True)
    yield reset
    yield reset
    for gap in (False, True):
        yield Beat(3, 4, -2, valid=True, first=True)
        if gap:
            yield bubble
        yield Beat(-2, 5, 7, valid=True)
        yield Beat(1, -1, 6, valid=True, last=True)
    yield Beat(-128, -128, 127, valid=True, first=True)
    yield Beat(127, -128, -128, valid=True)
    yield Beat(0, 127, -128, valid=True, last=True)

    # Back-to-back one-beat groups, including products at both signed limits.
    for triple in product((-128, -1, 0, 1, 127), repeat=3):
        yield Beat(*triple, valid=True, first=True, last=True)
    # Force both sums far outside INT16, with opposite signs.
    for i in range(256):
        yield Beat(-128, -128, 127, valid=True, first=i == 0, last=i == 255)
    yield from [Beat()] * LATENCY

    for delay in range(1, LATENCY + 1):
        yield Beat(31, -5, 11, valid=True, first=True, last=True)
        yield from [Beat()] * (delay - 1)
        yield reset  # Cancel an in-flight result, including on its due edge.
        # Exercise the slice's reset seed without relying on k_first to clear it.
        yield Beat(-7, 3, -1, valid=True, last=True)
        yield from [Beat()] * LATENCY

    for i in range(8):
        yield Beat(-128, 12, -3, valid=True, first=i == 0)
    yield reset  # Abort a partially accumulated group.
    rng = Random(seed)
    for length in (1, 2, 32, 256) * 64:
        for i in range(length):
            if rng.randrange(5) == 0:
                yield bubble
            yield Beat(*(rng.randrange(-128, 128) for _ in range(3)),
                       valid=True, first=i == 0, last=i == length - 1)
    yield from [Beat()] * (LATENCY + 4)
