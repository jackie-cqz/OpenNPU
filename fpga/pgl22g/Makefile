PYTHON ?= python3
VERILATOR ?= verilator
BUILD ?= build
JOBS ?= 4
SEED ?= 1201
BATCH ?= 256
TOP := tb_pe_int8
SIM := sim/$(TOP).sv
BOARD := rtl/replay_bram.sv rtl/pe_replay.sv sim/tb_pe_replay.sv
PE := pe/opennpu_pe_dsp_slice.sv
FLAGS := --timing --top-module $(TOP)
RTL := ../../rtl/$(PE)
FAST := ../../rtl_160m/$(PE)

.PHONY: test unit lint exhaustive board
test board: unit $(BUILD)/rtl/pe_sim $(BUILD)/rtl_160m/pe_sim
	$(PYTHON) -B host/run_validation.py --build "$(BUILD)" --seed $(SEED) $(BOARD_ARGS)

board: $(BUILD)/rtl/board/board_sim $(BUILD)/rtl_160m/board/board_sim
board: BOARD_ARGS = --batch $(BATCH)

unit:
	$(PYTHON) -B -m unittest discover -s host -v

lint:
	$(VERILATOR) --lint-only $(FLAGS) $(SIM) $(RTL)
	$(VERILATOR) --lint-only $(FLAGS) -DOPENNPU_160M $(SIM) $(FAST)
	$(VERILATOR) --lint-only --timing --top-module tb_pe_replay $(BOARD) $(RTL)
	$(VERILATOR) --lint-only --timing --top-module tb_pe_replay -DOPENNPU_160M $(BOARD) $(FAST)

$(BUILD)/rtl/pe_sim: $(RTL) $(SIM) Makefile
$(BUILD)/rtl_160m/pe_sim: $(FAST) $(SIM) Makefile
$(BUILD)/rtl_160m/pe_sim: FLAGS += -DOPENNPU_160M
$(BUILD)/rtl/pe_sim $(BUILD)/rtl_160m/pe_sim:
	mkdir -p "$(@D)"
	$(VERILATOR) --binary -j $(JOBS) $(FLAGS) --Mdir "$(@D)" $(SIM) $< -o pe_sim

$(BUILD)/rtl/board/board_sim: $(RTL) $(BOARD) Makefile
$(BUILD)/rtl_160m/board/board_sim: $(FAST) $(BOARD) Makefile
$(BUILD)/rtl_160m/board/board_sim: BOARD_DEFS := -DOPENNPU_160M
$(BUILD)/rtl/board/board_sim $(BUILD)/rtl_160m/board/board_sim:
	mkdir -p "$(@D)"
	$(VERILATOR) --binary -j $(JOBS) --timing --top-module tb_pe_replay $(BOARD_DEFS) \
	    --Mdir "$(@D)" $(BOARD) $< -o board_sim

exhaustive: $(BUILD)/rtl/pe_sim $(BUILD)/rtl_160m/pe_sim
	"$(BUILD)/rtl/pe_sim" +exhaustive
	"$(BUILD)/rtl_160m/pe_sim" +exhaustive

# The UART simulator drives only the top-level RX and TX pins.
UART_TICKS ?= 8
UART := rtl/uart_8n1.sv rtl/uart_replay.sv rtl/replay_bram.sv rtl/pe_replay.sv
UART_DIR := uart-$(UART_TICKS)
UART_BASE := $(BUILD)/rtl/$(UART_DIR)/uart_sim
UART_FAST := $(BUILD)/rtl_160m/$(UART_DIR)/uart_sim

.PHONY: uart uart-lint
uart-lint:
	$(VERILATOR) --lint-only -Wall --top-module uart_replay $(UART) $(RTL)
	$(VERILATOR) --lint-only -Wall --top-module uart_replay -DOPENNPU_160M $(UART) $(FAST)

$(UART_BASE): $(RTL) $(UART) sim/uart_pins.cpp Makefile
$(UART_FAST): $(FAST) $(UART) sim/uart_pins.cpp Makefile
$(UART_FAST): UART_DEFS := -DOPENNPU_160M
$(UART_BASE) $(UART_FAST):
	mkdir -p "$(@D)"
	$(VERILATOR) --cc --exe --build -j $(JOBS) --top-module uart_replay $(UART_DEFS) \
	    -GCLKS_PER_BIT=$(UART_TICKS) -CFLAGS "-DUART_TICKS=$(UART_TICKS)" \
	    --Mdir "$(@D)" $(UART) $< $(abspath sim/uart_pins.cpp) -o uart_sim

uart: board $(UART_BASE) $(UART_FAST)
	$(PYTHON) -B host/check_uart.py "$(UART_BASE)" "$(UART_FAST)"
	$(PYTHON) -B host/uart_host.py --sim "$(UART_BASE)" "$(UART_FAST)" \
	    --fixture "$(BUILD)/seed-$(SEED)" --batch $(BATCH)
