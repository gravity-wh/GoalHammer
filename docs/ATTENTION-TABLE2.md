# 表 2 复现：实现结果与综合效率对比（ref / A / B）

> 运行时间：2026-12-11 19:00–19:40 CST · EDA 主机：vm102（CentOS 7.9 / 8 核）
> 源码：`/mnt/nas/ICdesign/attention/hw`（WSL → NAS `//192.168.2.50/MyWork`）
> 驱动：`gh simflow examples/attn-baseline/plan.json` → `gh repoflow examples/attn-synth-sm40/plan.json`
> → `gh table2 examples/attn-table2/plan-sm40-full.json`

## 1. 这一版是怎么跑起来的

之前在 Windows Git-Bash 上跑；这次换到 WSL Ubuntu-24.04，两处只有路径与 ssh 别名不同：

| 环节 | 之前 | 现在（本次） |
|---|---|---|
| 源码根 | `I:/Nano-IC-agent/attention/hw` | `/mnt/nas/ICdesign/attention/hw` |
| ssh 别名 | `vm102-bridge` → `192.168.5.202`，`IdentityFile id_ed25519_vm102` | 同名别名，`IdentityFile ~/.ssh/id_rsa`（本机没有那把 vm102 专用密钥，改用它已有、且 VM 已授权的 key） |
| 链路 | Tailscale `pve-v100` → VM LAN | WSL 内已存在 `192.168.5.0/24 via 100.100.100.100` 路由，`192.168.5.202:22` 直连可达 |

两处改动都只落在计划文件里，`simflow`/`repoflow` 代码零改动——这正是「计划是数据，不是代码」想
换来的东西。

```bash
gh eda probe                                   # ok=True, VCS/Verdi V-2023.12-SP2, license 在
gh simflow examples/attn-baseline/plan.json --release-dir obj/attn-baseline
gh repoflow examples/attn-synth-sm40/plan.json --release-dir obj/attn-syn-sm40
gh table2   examples/attn-table2/plan-sm40-full.json --release-dir obj/attn-table2
gh eval obj/attn-baseline --activity sim        # sim.release=pass, sim.pass=pass
gh eval obj/attn-syn-sm40 --activity synthesis  # synthesis.release=pass, syn.ppa_present=pass
```

## 2. 实测（本次 GoalHammer 现跑，不是抄旧数）

### 2.1 仿真（VCS V-2023.12-SP2）

编译 1 次（rc=0），跑 6 类激励，随仓库发布的 `s20260101` 向量集共 **12 个任务**：

| 类别 | 任务 | status | lat_min（周期） | ld | RMSE | max\|e\| | mism |
|---|---:|---|---:|---:|---:|---:|---:|
| random | 2 | PASS | 9665 | 768 | 0.000127 | 0.000521 | 0 |
| zero | 2 | PASS | 9665 | 768 | 0.000078 | 0.000271 | 0 |
| extreme | 2 | PASS | 9665 | 768 | 0.000190 | 0.000610 | 0 |
| cancel | 2 | PASS | 9665 | 768 | 0.000117 | 0.000367 | 0 |
| cont | 2 | PASS | 9665 | 768 | 0.000119 | 0.000357 | 0 |
| reset | 2 | PASS | 9665 | 768 | 0.000138 | 0.000586 | 0 |

- 端到端周期 = `lat_max + ld` = 9665 + 768 = **10433**（tb 的 `ld` 是实测装载拍数，不是硬编码）
- 波形：FSDB 131 个信号，`verdi -ssf -batch` rc=0，`fsdb2vcd` 层次 `tb_attn` 命中
- 精度余量：最差 RMSE 0.000190 / 限 0.06（约 316 倍余量）；max|e| 0.000610 / 限 0.20（约 328 倍）

> 向量集只有 2 任务/类：`manifest_qb16qf13.txt` 里写着「任务总数: 12」。试过 `+N=8`，
> tb 直接 `[FATAL] 向量缺失: random_2_qkv.hex` —— 更大的回归集要先用
> `make vec SEED=20260101 MODE=full` 生成，不能用现有目录硬凑。

### 2.2 综合（Genus 15.20-p004_1，SC9MC tt）

`make syn VARIANT=ref TAG=ref-sm40-tt PDK=SC9MC CORNER=tt`，rc=0，log 末行 `[syn] DONE`：

| 项目 | 实测 |
|---|---|
| 面积 | **171 005 µm²**（标准单元，Net Area = 0） |
| 单元 / 寄存器 | 57 690 / 25 357 |
| 时序 | WNS 0 ps、TNS 0、违例路径 0（100 MHz，uncertainty 500 ps） |
| 功耗 | **40.5459 mW** = 动态 40.5312 + 漏电 0.01467 |

与 2026-12-10 那次逐位相同（171 005 / 57 690 / 40.5459 mW），流程是确定性的。

## 3. 表 2

> 共同条件：工艺库 SMIC 40LL `sc9mc_base_rvt_c40` r1p1（SC9MC）；工具 VCS/Verdi V-2023.12-SP2
> + Genus 15.20-p004_1；工艺角 `TT_25C_1V10`（tt / 1.10 V / 25 °C）；测试集 `s20260101`（seed 20260101）；
> 100 MHz（10 ns，uncertainty 5%），驱动 `BUFH_X4M_A9TR40`，负载 0.016 pF。
> 能耗口径 E = P × D，D = 端到端周期 / 频率（含 768 拍装载）。

| 项目 | 统一参考实现 ref | 方案 A | 方案 B |
|---|---|---|---|
| 主要结构与优化方法 | 单 MAC 串行点积（16 时隙）＋线性扫描 Softmax＋串行加权求和；Q/K/V/S/P 全展开寄存器阵列 | 4 lane 并行点积＋P·V 零组跳过＋Softmax 三级流水 | 行融合（不存 S/P 全矩阵）＋4 lane 并行（与 A 同 lane 数） |
| 内部运算及累加数值格式 | 输入 s16.13 → S/P s32.16 → 输出 s32.13（qb16qf13, LUT4） | 输入 s10.7 → S/P s32.16 → 输出 s32.13（qb10qf7, LUT4） | 同 A（qb10qf7, LUT4） |
| 功能与精度验证是否通过 | 通过 | 通过 | 通过 |
| 综合面积 A（μm²） | 171 005.0 | 149 528.0 | 73 296.9 |
| 运行频率（MHz） | 100 | 100 | 100 |
| 完整任务周期数 | 10 433 | 3 623 | 2 191 |
| 完整任务时延 D（μs） | 104.33 | 36.23 | 21.91 |
| 任务平均功率 P（mW） | 40.546 | 39.141 | 16.096 |
| 单任务能耗 E（nJ） | 4 230.154 | 1 418.060 | 352.663 |
| 相对面积 A₀/A | 1.00 | 1.14 | 2.33 |
| 相对时延 D₀/D | 1.00 | 2.88 | 4.76 |
| 相对能耗 E₀/E | 1.00 | 2.98 | 11.99 |
| 综合效率指标 J | 1.00 | 2.14 | 5.11 |
| WNS（ns） | 0.000 | 0.000 | 0.000 |
| 功率构成 动态/漏电（mW） | 40.531 / 0.015 | 39.127 / 0.013 | 16.089 / 0.007 |

`J` 取三项改善倍数的几何平均：`J = (A₀/A × D₀/D × E₀/E)^(1/3)`。
`—` 表示该项还没测；本表没有空格，也没有 0 顶替。

## 4. 数字的边界（写进报告必须一起写）

1. **功耗是综合静态估计，不是门级 VCD 反标**。Genus 在同一份映射后用默认活动率
   `report_power` 给出 40.546 mW，这是"时钟在跑、数据通路持续翻转"的稳态功率。
   同一设计用零延迟门级 VCD 反标到任务窗口后是 **14.02 mW / 1 462.7 nJ**（见
   `hw/results/p4-sm40-20261120/design-report.md` 表 2）。两者差 2.9 倍，**不可混用**：
   - 只做相对比较（A₀/A、D₀/D、E₀/E、J）→ 本表口径自洽，三个方案受同一假设影响；
   - 要报绝对值 → 必须换 VCD 反标口径，并说明"零延迟、无布线毛刺"。
2. **面积不含布线**。SC9MC 的 LEF 是 macro-only，`SYN_PHYS=0` 不读 physical，
   面积只来自 `.lib` 的 `area` 字段；P&R 之后面积会涨。
3. **WNS = 0 不等于只能跑 100 MHz**。Genus 满足约束就停手，`fmax_mhz=100` 是沿用目标频率的
   占位，不是扫频实测。
4. **A/B 两列不是 GoalHammer 今天跑的**：它们来自仓库 `hw/results/metrics.csv`
   （commit `a0e713a`，同 PDK、同角、同脚本）。`gh table2` 通过 `metrics_csv` + `tag`
   读入， provenance 写在 `table2.csv` 的 `tag` 列里。要三列全由 GoalHammer 现测，
   把 plan 里的 `metrics_csv` 换成对应 `sim`/`syn` 发布物即可，命令不变。
5. **测试集是 12 任务，不是 616**。仓库的全量回归（200 任务/类）由 `make vec MODE=full`
   生成向量后得到，本次跑的是随仓库发布的 `s20260101`。

## 5. `gh table2` 做了什么

`simflow` 给功能/精度/周期，`repoflow` 给面积/频率/功耗，两边都不足以填表 2。`table2`
只做连接与算术，规则写死三条：

| 规则 | 理由 |
|---|---|
| 缺发布物 → 空单元（`—`），不填 0 | 空格是"还没测"，0 是错的数 |
| 比值只在**同一 PVT** 内配对，不同角直接告警 | 跨角比值比没有比值更糟 |
| `J` = 三项几何平均，ref 列恒为 1 | 三项改善同时看，避免"面积换时延"被单一指标掩盖 |

产物：`obj/attn-table2/table2.md`（本页第 3 节）、`table2.csv`（含 `pvt`、`wns_ns`、
`dyn/leak` 分项与 `j`）。5 条单测在 `tests/test_table2.py`（端到端周期、E=P·D、比值与几何平均、
缺数据留空、PVT 失配告警）；全套 `pytest tests -q` → 70 passed。

## 6. 还没做的

| 目标 | 做法 | 代价 |
|---|---|---|
| 三列都由 GoalHammer 现测 | 给 varA/varB 各写一份 `sim` + `repoflow` 计划（只改 `VARIANT`） | 2 × (2 分钟仿真 + 21 分钟综合) |
| 绝对值功耗 | 门级仿真 + VCD 反标（仓库 `flow/power/` 已有） | 小时级 |
| 真实 f_max | 定频重综合扫点，或 P&R 后 STA | 20 分钟/点 |
| 616 任务全量回归 | `make vec SEED=20260101 MODE=full` 后再 `gh simflow --template` | 向量生成分钟级 |
