# attention 基线仿真结果（ref 方案，VCS + Verdi）

> 运行时间：2026-12-10 20:14–20:25 CST · EDA 主机：vm102（CentOS 7.9）
> 被测仓库：`I:\Nano-IC-agent\attention`（`hw/rtl/ref` 统一参考实现）
> 驱动：`gh simflow examples/attn-baseline/plan.json`

## 1. 结论

`ref` 方案在 `qb16qf13` 数值格式、100 MHz 下的功能基线**全绿**：

| 项目 | 结果 |
|---|---|
| 类别 | 6 类（random / zero / extreme / cancel / cont / reset） |
| 任务 | 12/12 PASS，fail=0 |
| 逐位一致性 | 最大失配 0 个元素（与 C 定点模型 bit-exact） |
| 精度 | 最差 RMSE 0.000190（限值 0.06）、最差 max\|e\| 0.000610（限值 0.20） |
| 时延 | 9665 周期/任务（@100 MHz），另装载 768 拍 |
| 波形 | FSDB 198 KB，131 个信号，Verdi 可打开；层次 tb_attn→u_dut→u_quant/u_exp/u_rcp/u_f2h |
| 发布物 | `obj/attn-baseline/sim-output.json`，`gh eval` → `sim.release=pass, sim.pass=pass`，0 blocking |

各类别明细（`task count = 2`，seed 20260101）：

| 类别 | status | lat_min | ld | RMSE | max\|e\| | mism |
|---|---|---|---|---|---|---|
| random | PASS | 9665 | 768 | 0.000127 | 0.000521 | 0 |
| zero | PASS | 9665 | 768 | 0.000078 | 0.000271 | 0 |
| extreme | PASS | 9665 | 768 | 0.000190 | 0.000610 | 0 |
| cancel | PASS | 9665 | 768 | 0.000117 | 0.000367 | 0 |
| cont | PASS | 9665 | 768 | 0.000119 | 0.000357 | 0 |
| reset | PASS | 9665 | 768 | 0.000138 | 0.000586 | 0 |

ref 是单 MAC 串行实现，六类激励时延完全相同是**预期行为**：时延由结构决定
（每次迭代固定 16 个时隙），与数据内容无关；数据相关的差异只体现在精度列。

## 2. 编译与运行参数

```bash
vcs -full64 -sverilog -timescale=1ns/1ps -debug_access+all -kdb -line \
    -P <verdi_home>/share/PLI/VCS/linux64/verdi.tab +libext+.v+.sv \
    -pvalue+tb_attn.CLK_MHZ=100 \
    +define+DUT=top_ref '+define+DUT_NAME="top_ref"' \
    +define+ATTN_QB=16 +define+ATTN_QF=13 +define+ATTN_LUT=4 \
    -f rtl/ref/filelist.f tb/common/attn_tb_pkg.sv tb/sys/tb_attn.sv
./simv +VECDIR=tb/vectors/s20260101 +CFG=qb16qf13 +CAT=<cat> +N=2
```

编译 96 s（首次，含 elaborate + Verdi KDB），单类仿真 5–8 s。

## 3. 波形是怎么来的（不改测试平台）

`tb_attn.sv` 只实现了 VCD（`+DUMP=1` → `$dumpvars`），没有 `$fsdbDumpvars`。
基线要求「仓库代码原样」，所以波形不改 tb，走 **UCLI 运行时注入**：

```
# fsdb.do
fsdbDumpfile <run>/tb_attn.fsdb
fsdbDumpvars 0 tb_attn
run
```

`simv -ucli -do fsdb.do` —— FSDB 由 Verdi PLI 在运行时挂载，测试平台源码不动。
代价是必须在编译期带上 `-P verdi.tab`，否则 UCLI 里 `fsdbDumpvars` 命令不存在。

## 4. Verdi 侧证据

| 检查 | 结果 |
|---|---|
| `verdi -ssf tb_attn.fsdb -batch -script <tcl>` | RC=0，无 error / cannot load |
| `fsdb2vcd tb_attn.fsdb -o attn.vcd` | RC=0，5.36 MB VCD |
| VCD 信号数 | 131（`$var`） |
| 层次（`$scope module`） | tb_attn(41) / u_dut(36) / u_rcp(19) / u_exp(15) / u_f2h(11) / u_quant(9) |

131 个信号里有 90 个在 `u_dut` 及其子模块内部，说明 dump 穿透到了数据通路，
不是只有顶层端口——这就是「Verdi 能真的看波形」而不是「文件存在」。

本机可直接看的路径：`obj/attn-baseline/logs/tb_attn.fsdb`（197 KB）。
在 vm102 图形环境里：

```bash
verdi -ssf /root/gh-attn/runs/attn-ref-baseline/tb_attn.fsdb
```

## 5. 复现

```bash
# 计划文件在仓库里，绝对路径指向 attention 仓库的 hw/ 目录
python -m goalhammer.cli.main simflow examples/attn-baseline/plan.json \
    --release-dir obj/attn-baseline
```

产物：

```
obj/attn-baseline/
├── sim-output.json          # Hammer 形状的 sim 发布物（gh eval 可读）
├── summary.csv              # 6 行 × 12 列
└── logs/
    ├── build.log            # VCS 编译日志（复现凭据）
    ├── sim_<cat>.log        # 6 份仿真日志（含 [SUMMARY] 行）
    ├── sim_wave.log         # UCLI 波形那一次
    ├── fsdb.do              # 运行时注入脚本
    └── tb_attn.fsdb         # 波形本体
```

## 6. 踩过的坑（都已固化进 `simflow`）

1. **`verdi -batch -do <file>` 在这个版本是静默失效的**：do 文件根本不执行，
   Verdi 只打印 "no further commands to proceed" 并 RC=0 —— 看着成功，其实什么都没做。
   正确入口是 `-script` / `-play`（`verdi -h` 里只写了这两个）。
2. **`-play` 里 nWave 的 `project` / `find signal` 命令不可用**（invalid command name），
   批处理下没有 nWave 的 Tcl 上下文。信号普查改用 `fsdb2vcd` 反解，反而是更硬的证据。
3. **FSDB 路径相对 CWD**：`fsdbDumpfile` 写相对名时落在进程工作目录，
   不是 do 文件所在目录 —— 第一次就产到了 `hw/tb_attn.fsdb`，所以现在写绝对路径。
4. **`+define+DUT_NAME="top_ref"` 必须整体加引号**：不加引号 shell 会吃掉双引号，
   VCS 收到的宏值是空串，日志里的 DUT 名字就变成空白。`simflow` 对每个宏整体 `shlex.quote`。
5. **filelist 的路径相对 `hw/`**：编译必须在 `hw/` 下执行，`+incdir+rtl/common` 同理。
6. **判定不看退出码**：VCS `$finish` 后一律 RC=0，PASS/FAIL 只能解析
   `[SUMMARY] ... status=PASS` —— 这也是 `simflow` 的 `expect`/`reject` 字段的由来。
