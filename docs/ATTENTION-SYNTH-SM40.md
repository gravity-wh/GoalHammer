# attention 综合结果（ref 方案，仓库自带 Genus + SMIC40 流程）

> 运行时间：2026-12-10 22:06–22:29 CST（Genus 21 分钟；含复跑共两次，数字逐位相同）
> EDA 主机：vm102（CentOS 7.9 / 8 核 / 23.4 GB）
> 被测仓库：`I:\Nano-IC-agent\attention` → 远端 `hw/`，commit `98d6393`
> 驱动：`gh repoflow examples/attn-synth-sm40/plan.json`
> 入口：仓库自己的 `make syn VARIANT=ref TAG=ref-sm40-tt PDK=SC9MC CORNER=tt`

## 1. 结论

`ref` 方案（统一参考实现：单 MAC 串行点积 + 线性扫描 Softmax + 串行加权求和）
在 SMIC 40LL、`tt` 角、100 MHz 下**时序收敛、无违例**：

| 项目 | 结果 |
|---|---|
| 工艺 / 角 | SC9MC（`sc9mc_base_rvt_c40` r1p1），`tt_typical_max_1p10v_25c` |
| 目标频率 | 100 MHz（10 ns 周期，uncertainty 5% = 500 ps） |
| 面积 | **171 005 µm² = 0.1710 mm²**（标准单元，线网面积 0） |
| 单元 / 寄存器 | 57 690 leaf / 25 357 时序（组合 32 333，层级 25） |
| 时序 | **WNS 0 ps，TNS 0，违例路径 0**（clk 组） |
| 功耗 | **40.55 mW** = 动态 40.53 + 漏电 0.0147（nW 级漏电，见 §5） |
| 时钟门控 | 网表里 ICG = 0（三方案单变量对照的前提成立） |
| 运行 | 1 361 s，峰值内存 1 102 MB |
| 发布物 | `obj/attn-syn-sm40/synthesis-output.json`，`gh eval` → `syn.release=pass, syn.ppa_present=pass`，0 blocking |

## 2. 环境（现场核实，不是推断）

| 组件 | 实测 |
|---|---|
| 综合器 | Genus 15.20-p004_1（`/opt/cadence/GENUS152`），license 可用 |
| 时序库 | `.../lib/sc9mc_logic0040ll_base_rvt_c40_tt_typical_max_1p10v_25c.lib`（68 MB，单角） |
| LEF | `.../lef/sc9mc_logic0040ll_base_rvt_c40.lef`（4.9 MB，**macro-only**，综合不读） |
| 门级模型 | `.../verilog/sc9mc_logic0040ll_base_rvt_c40.v`（8.8 MB，后续门级仿真可用） |
| qrcTechFile | 每角一份，P&R 用 |
| 库总面积 | 8.8 GB |

`pdkcheck` 里 11 项文件核对全部 ✓（tt/ss/ff 三个 .lib、LEF、三个 qrc、verilog、techfile）。

## 3. 综合参数（全部来自 `config/pdk.mk`，脚本里没有第二份）

| 参数 | 值 | 为什么是这个值 |
|---|---|---|
| PDK / CORNER | SC9MC / tt | 默认真实可流片库；tt 用于签核 |
| PVT | `TT_25C_1V10` | **1.10 V**，不是 0.9 V —— 标错会让功耗整体错一大截 |
| 时钟不确定度 | 5% 周期 = 500 ps | 吸收 PLL jitter + 未布的偏斜 |
| I/O 延迟 | 各 25% 周期 = 2.5 ns | 粗略表示外面还有一级寄存器 |
| 驱动单元 | `BUFH_X4M_A9TR40` | 库专属名；用 ideal 驱动会把方案间差异抹平 |
| 输出负载 | 0.016 pF | ≈ 扇出 2 的门 + 一小段线，声明后固定不调 |
| 活动率假设 | toggle 0.1 / static 0.5 | 功耗数字的可比性前提，写进报告 |
| 并行映射 | 8 线程（23.4 GB 机器） | 7 GB 机器上 8 线程会被 OOM killer 杀掉 |

数值格式 `qb16qf13 lut4` 经 `+define+` 写进 `filelist.clean.f`——**与仿真同一组宏**，
所以综合出来的电路就是验证过的那一份，不是"另一份默认参数"。

## 4. 面积与功耗的构成

模块级（`area.rpt` / `power.rpt`，µm² 与 mW）：

| 模块 | 单元 | 面积 µm² | 功耗 mW |
|---|---|---|---|
| top_ref（合计） | 57 690 | 171 005 | 40.546 |
| u_exp（exp2 单元） | 2 270 | 3 394 | 1.574 |
| 其中 const_mul / mul | 658 / 529 | 1 234 / — | 0.622 / 0.396 |
| u_quant（量化） | 353 | 466 | 0.911 |
| u_f2h | 463 | — | 0.202 |
| u_rcp（倒数） | 409 | — | 0.145 |

单元构成（次数最多的 8 种）：`SDFFQA_X1M_A9TR40` ×25 104、`AOI22_X1M` ×8 278、
`NAND2_X1A` ×3 285、`NAND4_X1M` ×1 581、`AO21B_X1M` ×1 344、`NAND2_X1B` ×1 061、
`NOR2_X0P5B` ×867、`NOR2XB_X0P5M` ×781。

**寄存器占绝对主导**：25 357 个时序单元 = 57 690 单元的 44%，而 ref 把 Q/K/V 与
S/P 全矩阵都存成寄存器（768 元素 × 16 bit 级别的阵列）。这也是功耗的大头——
子模块表加起来只有约 5.5 mW，其余 ~35 mW 落在顶层的寄存器堆与顶层组合逻辑上。

## 5. 这些数字的边界（写进报告时必须一起写）

1. **WNS = 0 不等于「只能跑 100 MHz」**。Genus 优化到刚好满足就停手。真实
   f_max 要扫频或等 P&R；`metrics.csv` 里的 `fmax_mhz=100` 是沿用目标频率的
   占位，**不是实测**。关键路径本身是真的：`cj_reg[1]/CK → o_data_reg[13]/SI`，
   数据路径用满 9 352 ps（setup 148 ps + uncertainty 500 ps）。
   次差的是 `tsum_reg[20]/CK->D`。
2. **面积不含布线**。SMIC40 的 LEF 是 macro-only（无工艺层 RC），所以
   `SYN_PHYS=0` 跳过 `read_physical`，面积只来自 `.lib` 的 `area` 字段
   （与 LEF 的 SIZE 一致，可核对）；`Net Area = 0` 是这条路径的必然结果，
   P&R 之后面积会长。
3. **功耗是静态估计**，建立在 toggle 0.1 / static 0.5 的假设上，不是仿真功耗。
   换假设必须重跑，否则 mW 之间不可比。
4. **最大扇出 25 357 落在 `clk` 上**，是"尚未插时钟树"的正常现象（ICG 也为 0）；
   它不是复位网，不必当成 bug 去修。
5. **最差路径里的 `CK->SI` 是功能路径，不是扫描伪路径**（见 §5.1），别按"扫描端可以忽略"
   去打折；但也别指望这批 SI/SE 能直接拿去做 scan chain。

## 5.1 为什么最差路径在 `CK->SI` 上（以及一个要提前知道的 DFT 问题）

`report_timing` 的前 10 条路径里 9 条是 `CK->SI`、1 条是 `CK->D`，初看像"扫描伪路径"，
其实不是。三条证据都指向同一个解释：

| 证据 | 事实 |
|---|---|
| 库 | **这套库没有独立的使能触发器**（`DFFE` / `EDFF` 一个都没有，1108 个 cell 里只有 DFF/SDFF 家族） |
| 网表 | 25 161 个 SDFF 实例中 **8 039 个 `D` 与 `Q` 同网**（保持），`SI` 接功能数据、`SE` 接使能 |
| 逻辑 | `SE` 有 **1 306 个不同网络**（是真控制逻辑，不是 tie-off），`SI` 有 17 196 个 |

也就是说 `if (en) q <= d` 被映射成了 `q = SE ? SI : D`——liberty 里 SDFF 的语义正是
`SE ? SI : D`，所以**功能上是对的**，只是把扫描端当成了使能 mux 用（省掉一个 mux 单元）。
本例关键路径 `cj_reg[1]/CK → o_data_reg[13]/SI` 的 `SI` 恰好是 `y_fp[13]`（功能数据），
所以 WNS=0 是对功能路径收敛的结论，不是扫描路径在拖后腿。

**代价**：这 8 039 个触发器的 `SI/SE` 已经被功能逻辑占用，做 scan 插入时不能直接串链。
要么在综合时关掉这种映射（让工具用 mux+DFF），要么在 DFT 阶段为这些触发器重新分配引脚。
这件事现在不做，但 P&R/DFT 之前必须先确定，否则会返工。

## 6. 可追溯性

仓库自己的 `manifest` 目标写出 `runs/ref-sm40-tt/INFO.txt`：

```
variant  : ref          top      : top_ref        tag   : ref-sm40-tt
pvt      : TT_25C_1V10  pdk      : SC9MC          clock : 100 MHz
seed     : 20260101     vec_sha256: 8b84cf53…c39fe4
commit   : 98d6393      host     : wang           time  : 2026-12-10T22:54:58+0800
```

`commit` 走的是仓库自己的兜底机制（`.commit` 文件）：远端只推了 `hw/` 子树，
没有 `.git`，若强行放 `.git` 会让 `dirty` 变成几千个误报删除。本地树在该 commit
处 `dirty = 0`，且推送的 17 个文件事后逐个 sha1 校验一致。

两次运行（人工 `make syn` 一次、`gh repoflow` 一次）得到**完全相同的数字**
（171 005 µm² / 57 690 单元 / 40.5459 mW），流程是确定性的。

## 7. `gh repoflow` 做了什么（以及为什么需要它）

仓库的 flow 已经把该定的都定了（角标签与 .lib 的对应、`PHYS` 面积来源、
`+define+` 必须写在 filelist 里、`.svh` 不能被"顺手清理"掉）。这些若在
GoalHammer 里重写一遍，就是分叉真相。所以这个命令只补仓库自己做不了的三件事：

| 它做的 | 不做会怎样 |
|---|---|
| tar 推送 + 事后逐文件 sha1 校验 | 半成功的推送看起来就像"综合 bug"：本地有的函数，Genus 报 Unresolved subprogram |
| 用 flow 自己的话判定（`[syn] DONE` / `[syn] FATAL`） | Tcl 里的错误被 `catch` 掉后 `make` 仍返回 0，光看退出码会把失败当成功 |
| 把 `metrics.csv` 翻成 `synthesis.outputs.*` | 仓库写 `key,value`，Hammer 的评估器读 IR 键；两边都没错，只是方言不同 |

翻译是逐字段记录的（`goalhammer.repoflow.sources`），任何数字都能回到原始报告。

## 8. 复现

```bash
python -m goalhammer.cli.main repoflow examples/attn-synth-sm40/plan.json \
    --release-dir obj/attn-syn-sm40
python -m goalhammer.cli.main eval obj/attn-syn-sm40 --activity synthesis
```

产物（`obj/attn-syn-sm40/`）：`synthesis-output.json`、`metrics.csv`、`netlist.v`（6.3 MB）、
`netlist.sdc`、`area.rpt`、`timing.rpt`、`timing_10.rpt`、`power.rpt`、`qor.rpt`、
`syn.log`（55 KB）、`INFO.txt`、`pdk.mk`。

## 9. 下一步

| 目标 | 命令 | 代价 |
|---|---|---|
| 三角签核（ss 查 setup、ff 查短路功耗） | `make synall VARIANT=ref TAG=ref-sm40` | 3 × 22 分钟 |
| 三方案单变量对照（评估器的 A/D/E 表） | `make pairall` | 6 次综合 + 仿真 |
| 真实 f_max | 定频重综合或 P&R 后 STA | 每点约 20 分钟 |
| 面积/功耗对比的完整链路 | `make pnr`（qrc + techfile 已就位） | 小时级 |
