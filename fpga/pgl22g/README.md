# PGL22G preparation: INT8 PE and buffered replay simulation

[Windows and PDS handoff (中文)](WINDOWS_HANDOFF.md)

This board-free regression exercises one unmodified `opennpu_pe_dsp_slice`
from each of `rtl/` and `rtl_160m/`. The same vectors also run through
a synthesizable single-clock controller with input and output RAMs.
A Python host drives the UART pins in Verilator or opens a physical
serial port. Pin constraints, PDS resource/timing reports and physical
board validation are still pending.

## Run from the repository root

Use Python 3.10+ (standard library only), GNU Make, a C++20 compiler and
Verilator 5 with timing support. No model weights, FPGA or PDS are needed.

```sh
make -C fpga/pgl22g uart-lint uart  # full Python / UART / RAM / PE replay
make -C fpga/pgl22g unit        # Python model and fault checks only
make -C fpga/pgl22g lint test   # build and replay both variants
make -C fpga/pgl22g test SEED=42
make -C fpga/pgl22g board       # direct PE and buffered replay, both variants
make -C fpga/pgl22g board BATCH=1 SEED=42
make -C fpga/pgl22g board BATCH=all  # sweep every batch length from 1 to 256
make -C fpga/pgl22g exhaustive  # optional, all 2^24 single-beat triples
```

Set `VERILATOR` to an absolute executable path if needed. Use a fresh
`BUILD` directory when changing toolchains. Both source trees define the
same module name, so each binary gets a separate build directory. The
160 MHz variant has an extra unused BFP output. Variant names identify
the RTL revision only. Simulation time gives no device frequency estimate.

## What is checked

The instance uses role 0 with INT8 enabled and folding disabled. The Python
model computes independent signed integer sums of `A * W0` and `A * W1`.
It does not reproduce the packed multiplier or the sign correction.
The stimulus limits groups to 256 valid beats, so even the largest sum
fits the internal signed 29-bit accumulators. This test makes no claim
about overflow behavior outside that range.

- Directed sequences include consecutive groups, ignored beats with
  nonzero data and asserted boundary flags, signed extremes and long sums.
- Reset cancels partial sums and all pending results, including a result
  due on the reset edge. A slice-only probe omits the first marker just
  after reset to check the zero seed in both implementations.
- Seeded groups exercise lengths 1, 2, 32 and 256 with random gaps.
- The optional exhaustive test streams every signed byte triple into the
  real RTL as back-to-back one-beat groups. A separate SystemVerilog
  checker uses two direct products and checks output timing. This covers
  single products only. Run the Python regression for accumulation and reset.

## Replay format

`build/seed-1201/vectors.hex` contains one eight-digit hex word per rising
edge, starting at cycle 0. The board controller accepts one such word per load.
The file specifies logical cycles, not UART framing.

| Bits | Meaning |
| --- | --- |
| 7:0, 15:8, 23:16 | Signed bytes A, W0, W1. Sign-extend A and W0 to 16 bits. |
| 24 | k_valid |
| 25 | k_first (start a new sum on an accepted beat) |
| 26 | k_last (request a result on an accepted beat) |
| 27 | Reset asserted, drives rst_n low |
| 31:28 | Reserved, zero |

Compare `expected.txt` with `rtl.txt` and `rtl_160m.txt` in the same directory.
Each line is a decimal `cycle ACC0 ACC1` triple for a valid output. The
testbench samples stable values at the falling edge after the indexed
rising edge. A final input accepted at cycle t produces a result at t+4
unless reset intervenes. Adjacent valid cycles each count as a result.
The final `END cycles` record checks the length, including the idle tail.

A failure reports the seed, variant and first differing event. Inspect the
input word at line `cycle - 4 + 1` for the corresponding final beat and
walk back to the first marker or reset. For example, the first two valid
outputs are `8 1 -14` and `12 1 -14`. They compute the same dot products
with and without an intervening invalid cycle.

## Buffered replay

`make -C fpga/pgl22g board` runs both direct PE simulations and both
controller simulations against **one** generated vector file and the same
Python oracle. The board testbench reads results exclusively through the
controller's host port. It writes `rtl-board-256.txt` and
`rtl_160m-board-256.txt` alongside the direct traces by default. Set
`BATCH` to a shorter length to move the cuts, including inside dot products.
The testbench also checks empty launches, full buffers, rejected busy
accesses, reset during replay, reverse reads and out-of-range reads.

```text
host load → input RAM (256 × 32) → PE → four pending slots → output RAM (256 × 72) → host read
```

The two instances of `rtl/replay_bram.sv` use a synchronous single-port
inference template. The logical capacities are 1 KiB for stimuli and
2.25 KiB for timestamped results. RAM contents are never reset. Counts
and valid bits guard stale entries. Verify physical block RAM mapping
with the target PDS synthesis report.

### Host interface of rtl/pe_replay.sv

All transfers occur on rising edges of `clk`. Assert `rst_n=0` for at least
one edge before a new independent stream. This aborts any active batch.

1. Send words in order on `load_data`. Each `load_valid && load_ready`
   appends one word. `loaded` counts words including invalid and reset beats.
2. Pulse `start` after loading 1..256 words. `start && start_ready` launches
   and prefetches word zero. Start takes priority over a simultaneous load.
   The first input reaches the PE on the next edge. The host cannot access
   either RAM while `busy` is high.
3. Wait for `done`. For N loaded words, `cycles` reports N feed clocks
   plus four physical drain clocks. One further edge captures the last
   registered PE output and asserts `done`. Host transfer time is excluded.
4. Read slots 0 through `result_count - 1` by asserting `read_en` with
   `read_addr`. Sample `read_data` when `read_valid` is high after the edge.
   Reads can be consecutive. Out-of-range requests return no valid response.
   Completion and results remain available while loading the next batch,
   up to the next accepted start or external reset.

| Output bits | Meaning |
| --- | --- |
| 71:64 | Zero-based logical cycle within this batch |
| 63:32 | ACC1, signed INT32 |
| 31:0 | ACC0, signed INT32 |

Add the number of **input words** in all previous batches to each timestamp.
Do not add drain or host clocks. A dot product may continue across batches.
The PE accumulators retain their values while the host is idle. The controller
holds back results that would be due in the next four logical cycles. This
lets a reset word at the start of the next batch cancel in-flight results
without deleting earlier output records. For example, a final beat at tick
255 of a full batch produces its pair at tick 3 of the next batch.

End custom streams with at least four idle words after the last accepted
final beat. The supplied vectors already include this tail. Do not reset
the controller or insert extra logical words between batches.

## End-to-end UART validation

```text
Python Client  <-- 8N1 -->  uart_8n1  <-->  uart_replay
                                                |
                                   staging RAM + command FSM
                                                |
                                            pe_replay
                                      input RAM / PE / output RAM
```

Run from the repository root:

```sh
make -C fpga/pgl22g uart-lint uart
make -C fpga/pgl22g uart SEED=42 BATCH=17
make -C fpga/pgl22g uart UART_TICKS=434
```

The `uart` target runs `board` first, then uses its exact `vectors.hex`
and `expected.txt` files. Specify a single batch size from 1 to 256.
Both variants run in separate processes. `sim/uart_pins.cpp` exchanges
hex lines with Python over pipes, converting each byte to and from
individual UART bits. It drives only clock, reset and RX and observes
only TX. It has no knowledge of frame contents. Python validates the
identity, batch, cycle count, logical timestamps and both signed outputs.
For example, compare `build/seed-1201/rtl-uart-8-batch-256.txt` with
`expected.txt`. The default stream has 22,778 logical cycles and 389 pairs.

The simulation uses 8 clocks per bit by default to shorten the run. The
RTL default is 434 clocks per bit, approximately 115200 baud for a 50 MHz
clock. Set `CLKS_PER_BIT` to the rounded clock/baud ratio (minimum 8).
The simulator shares this divisor with the RTL. It does not model clock
drift, pin timing, a USB adapter or metastability.

The simulation-only tests in `host/check_uart.py` send corrupt and
incomplete requests, duplicate commands, invalid lengths and IDs.
They also exercise stuffing, a partial sum across a rejected write,
a full 256-record response and cancellation of pending outputs.

### Serial host

For a future board build, use top module `uart_replay` with the sources
listed in the Makefile's `UART` variable and one original PE file. Define
`OPENNPU_160M` only for the high-frequency PE. Supply a synchronous
active-low reset, idle-high UART RX and a matching system clock. Check
the board revision and constraints before programming.

On Windows, once this design is running, use the actual COM port:

```powershell
py -m pip install pyserial
py -B fpga/pgl22g/host/uart_host.py --port COM3 --baud 115200 --seed 1201
```

Run from the repository root or adjust the script path. By default
`--seed` generates inputs and reference values using the existing Python
model. Alternatively, pass `--fixture fpga/pgl22g/build/seed-1201` to read
an existing pair of files. The host writes a result trace in the fixture
directory, or in `build/seed-<seed>/` under the current directory for
generated inputs. A serial connection needs pySerial, simulation does not.

### Wire protocol v1

Use 8 data bits, no parity, one stop bit, least significant bit first.
Send one request at a time and wait for the full response. All multi-byte
values except the CRC use little-endian encoding.

```text
7E | version:u8 command:u8 batch:u16 payload_bytes:u16 payload CRC16:be | 7F
```

- Compute CRC-16/CCITT-FALSE over the unescaped header and payload,
  polynomial `0x1021`, initial `0xffff`, no reflection or final XOR.
  Append the high CRC byte first. Inside the delimiters, encode every
  `7D`, `7E` or `7F` (including CRC bytes) as `7D` then the byte XOR `20`.
  A new unescaped `7E` resynchronizes the receiver. A UART stop-bit error
  discards the partial frame. A PING for batch zero is `7e010100000000e1e17f`.
- The response echoes the batch and sets command bit 7. Its payload begins
  with `status:u8 phase:u8 loaded:u16 cycles:u16 result_count:u16`.
  Phase 0 is empty, 1 is loaded and 2 is complete. Cycle and result counts
  are zero outside phase 2. Status 0 means success. Errors 1, 2, 3 and 4
  mean bad CRC, malformed frame, unknown command and wrong batch/state.
- Each new stream starts with RESET. The first WRITE uses batch 0.
  Increment the ID modulo 65536 after each completed batch. Preserve it
  across WRITE, RUN and READ. Only WRITE carries a request payload.

| Command | Operation |
| --- | --- |
| 0x01 PING | Check connectivity. |
| 0x02 INFO | Append ASCII `PEI8` to the summary. |
| 0x03 RESET | Clear controller, pending results and sequence state. |
| 0x10 WRITE | Stage 1..256 little-endian words, then transfer them after validation. |
| 0x11 RUN | Launch exactly once for a loaded batch. Reply when done. |
| 0x12 READ | Append one `tick:u8 ACC0:i32 ACC1:i32` tuple per valid output. |
| 0x13 CYCLES | Return the completed batch summary, excluding UART and staging time. |
| 0x14 STATUS | Query the active batch without running it again. |

The staging RAM adds 256 × 32 logical bits to the two replay buffers.
A bad frame cannot commit a partial write. If a WRITE or RUN reply times
out, the host queries STATUS once and proceeds only if the expected phase
and counts are confirmed. It never automatically repeats either command.
A failure with uncertain state requires restarting the stream from RESET.
