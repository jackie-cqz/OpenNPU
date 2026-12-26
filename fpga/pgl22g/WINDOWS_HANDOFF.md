# 正点原子 PGL22G · Windows 接手指南

**下一步是在 Windows 上用紫光同创 PDS 综合 `uart_replay`，记录资源映射和时序。**
当前可以在没有板卡时复现仿真。尚未核实板卡版本、器件完整料号、晶振、引脚或电平，也没有 PDS 实现报告或实板数据。

## 给接手的 Agent

> 先读本文件和同目录的 README.md，核对 Git 分支和工作区。先跑 Python 单测，能用 WSL2 时再跑 Verilator 回归。检查本机 PDS 版本、支持器件和正点原子例程，以现有 uart_replay 为顶层建立可重建的最小工程。优先使用 rtl/ 下的 PE，保留原始运算逻辑。将工程脚本、约束依据和脱敏后的报告摘要放在 fpga/pgl22g/ 下。没有板卡也可以做综合。遇到未确认的器件或引脚时，标明假设与缺少的证据，保留可复现步骤。最后汇报跑过的命令、结果、首个阻塞点和下一步。暂不烧录或向上游提交 PR。

## 1. 在 Windows 取代码

从一个空的工作目录打开 PowerShell。功能分支基于上游 `d4f2a5e`，验证代码的提交为 `ef571b4`。如果已经在该分支，直接从版本检查开始。后续命令均在仓库根目录运行。

```powershell
git clone -b feat/pgl22g-pe-validation https://github.com/jackie-cqz/OpenNPU.git
cd OpenNPU
git status -sb
git log -2 --oneline
py -3 --version
py -3 -B -m unittest discover -s fpga/pgl22g/host -v
py -3 -B fpga/pgl22g/host/uart_host.py --help
```

使用 Python 3.10 或以上版本。没有 `py` 启动器时，可用指向相同版本的 `python` 替代 `py -3`。预期 9 项单测通过，帮助中能看到 `--sim` 和 `--port`。这里仅需标准库，无需模型权重、PDS 或串口。

## 2. 复现无板基线

建议在 WSL2 的 Linux 文件系统里单独检出同一分支，用 GNU Make、支持 C++20 的编译器、Python 3.10+ 和支持 timing 的 Verilator 5。PDS 和实际 COM 口测试放在 Windows 原生环境。缺少 WSL2 时可先做第 3 节。

```sh
verilator --version
make -C fpga/pgl22g lint uart-lint uart
make -C fpga/pgl22g uart UART_TICKS=434
make -C fpga/pgl22g board BATCH=all
make -C fpga/pgl22g exhaustive
```

交接基线来自 macOS 上的 Verilator 5.054。第一条 make 命令覆盖 Python Golden Model、直连 PE、缓冲回放和 UART 引脚级仿真。后三条分别检查 434 拍分频、全部 1 到 256 的控制器批长、每版 PE 的 16,777,216 种单拍 INT8 输入组合。只有 `board` 支持 `BATCH=all`。

| 默认配置 | 两版 RTL 均应满足 |
| --- | --- |
| `SEED=1201 BATCH=256` | `batches=89 cycles=22778 pairs=389 mismatches=0` |
| `cycle ACC0 ACC1` 的前三行 | `8 1 -14`、`12 1 -14`、`15 128 -32512` |
| 最后一行 | `END 22778` |

向量和结果由脚本生成，位于 `fpga/pgl22g/build/seed-1201/`。对照 `vectors.hex`、`expected.txt` 和 `*-uart-*-batch-256.txt` 逐行排查。仿真只通过 RX/TX 传输串口数据，不能证明板上时钟精度、电气连接或时序收敛。

## 3. 建立最小 PDS 工程

本次只验证一个原始 `opennpu_pe_dsp_slice` 的 INT8 双路乘累加，参数为 `FOLD_ROLE=0`、`ENABLE_M1_FOLD=0`。范围不含整个 NPU、DDR、DMA 或模型推理。顶层为 `uart_replay`，以下是相对仓库根目录的完整 SystemVerilog 源文件清单。

```text
rtl/pe/opennpu_pe_dsp_slice.sv
fpga/pgl22g/rtl/replay_bram.sv
fpga/pgl22g/rtl/pe_replay.sv
fpga/pgl22g/rtl/uart_8n1.sv
fpga/pgl22g/rtl/uart_replay.sv
```

- 第一轮使用上述清单，不定义 `OPENNPU_160M`。检查综合环境是否定义 `SYNTHESIS`，以排除仿真专用检查。不要把 `sim/`、`host/` 或 ZCU102 工程加入综合。
- 第二轮可将首行**替换**为 `rtl_160m/pe/opennpu_pe_dsp_slice.sv`，同时定义 `OPENNPU_160M` 适配额外端口。两版模块同名，分别建工程或配置。`160m` 是源码版本名，不能据此填写目标板频率。
- 对照板卡丝印、原理图和同版本官方例程核实器件、封装、速度等级、晶振和串口。可从正点原子的 [PGL22G 一体板](https://www.openedv.com/docs/boards/fpga/zdyz-PGL22G.html) 和 [L22](https://www.openedv.com/docs/boards/fpga/L22.html) 资料入口辨认。若只能选候选器件进行试综合，在报告中注明所选料号和依据，暂缓物理引脚约束。
- `clk` 是唯一系统时钟。`rst_n` 同步低有效，至少覆盖一个上升沿。接按键时核实极性和同步处理。UART 为 8N1，空闲高，板载 USB 转串口的 TX 接 FPGA `rx`，RX 接 FPGA `tx`。核实对应 Bank 电压和 IO 标准。
- `CLKS_PER_BIT = round(时钟频率 / 波特率)`，最小值 8。仅在时钟为 50 MHz 时，周期为 20 ns，115200 baud 对应默认值 434。仿真默认的 `UART_TICKS=8` 用于加速。

### 本阶段应交付的文件

| 建议位置（相对本目录） | 内容 |
| --- | --- |
| `pds/` | 依据本机 PDS 示例或命令日志整理的重建脚本、版本、入口和执行命令。用相对路径，输出写入 `build/`。 |
| `constraints/` | 有来源的时钟约束。确认板型后补齐引脚、IO 标准和资料版本或页码。 |
| `reports/` | 可复查的 Markdown 摘要，列出 Git 提交、工具版本、完整器件名、顶层、宏、综合与布局布线各自的状态及关键警告。 |

先看 LUT、FF、APM 和 DRM 用量。重点核对 PE 的乘法映射和三个 RAM 的推断结果。暂存区和输入区各为 256×32 位，输出区为 256×72 位，合计 4.25 KiB 逻辑容量。物理块数以报告为准。布局布线后记录目标时钟、最差 setup/hold 裕量和未约束路径。仅做过综合时，把实现与实测列为待验证。

遇到 SystemVerilog 兼容问题，先记录 PDS 第一个错误、文件行号、编译模式和宏。优先在板级目录内修复，重跑第 2 节。不要提交许可证、机器路径、工程缓存、工具二进制或位流。

## 4. 找到开发板之后

确认约束并完成硬件加载后，关闭占用串口的终端，在 Windows PowerShell 列出端口，用实际端口替换示例中的 `COM3`。

```powershell
py -3 -m pip install pyserial
py -3 -m serial.tools.list_ports
py -3 -B fpga/pgl22g/host/uart_host.py --port COM3 --baud 115200 --seed 1201 --batch 256
```

上位机自动生成同一组向量并比对 Golden Model。验收时检查第 2 节的统计值，并保留 `build/seed-1201/hardware-uart-batch-256.txt`。如果已有仿真向量，可以用 `--fixture fpga/pgl22g/build/seed-1201` 替换 `--seed 1201`，此时结果写入该目录。

- 无应答时先查端口、时钟分频、复位、RX/TX 和 INFO 的 `PEI8` 标识。WRITE 或 RUN 超时后上位机会查询 STATUS。状态不确定时从 RESET 重新开始整个流。
- 数值或时间戳不匹配时记录首个错误的批号和逻辑拍。有效末拍 `t` 的结果应在 `t+4` 出现，期间复位可取消它。跨批时只累加输入字数，不加串口或排空时间，不要在批间复位。

协议、故障用例和缓存语义见 [README](README.md)。准备上游 PR 时再逐项核对 [CONTRIBUTING.md](../../CONTRIBUTING.md)，分开列出板级回归、仓库全量测试、PDS 报告和实板证据。
