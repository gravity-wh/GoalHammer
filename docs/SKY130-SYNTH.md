# sky130 综合基线（Hammer 驱动首次真正跑通）

> 时间：2026-12-10 21:50–22:40 CST · 主机：vm102（CentOS 7.9）
> 驱动：`gh synth examples/sky130-synth/plan.json`
> 前置：sky130-openroad 工具链安装在 `/opt/PDKs/sky130-openroad`（21:45 完成）

## 1. 环境盘点（已核实，不是推断）

| 组件 | 路径 / 版本 | 备注 |
|---|---|---|
| sky130A PDK | `/opt/PDKs/sky130-openroad/conda-sky130/share/pdk/sky130A` | 8.7 GB；libs.ref/tech 齐；11 个 lib 角落 + 3 个 techlef |
| yosys | conda-yosys，**0.27+3** | Hammer `hammer.synthesis.yosys` 用它做映射 |
| OpenROAD / STA | conda-openroad | 已装，`hammer.par.openroad` 可指过去 |
| klayout / magic / netgen | conda-klayout / conda-signoff | DRC/LVS 插件依赖，尚未接 |
| sram22 宏 | `sram22_sky130_macros`（326 MB） | **缓存里没有 tt_025C_1v80**，见 §5 |
| Cadence Genus / Innovus | GENUS15.20 / Innovus 15.2 | 额外发现：也在这台机上，license 可用 |
| VCS / Verdi | V-2023.12-SP2 | 上一轮基线仿真用的就是它 |

`source /opt/PDKs/sky130-openroad/activate.sh` 会把 conda 各 env 的 `bin` 加进 PATH、
设 `SKY130A`，并**把 `LD_LIBRARY_PATH` 收敛成只剩这三套 conda lib**（原来 Cadence 的
旧 libgomp 会盖住新版，导致 openroad 启动即崩）。`gh synth` 每次运行都会先 source 它。

## 2. `gh synth` 做什么

`gh plan` 只负责拼 argv；这个命令才真正执行 hammer-vlsi。它解决五件事：

1. **YAML 里没有 `$VAR` 展开**。写 `sky130A: "$SKY130A"` 会原样传给 Hammer，
   tech 钩子随后报 `/path/to/skywater-src-nda does not exist`。所以路径在 Python 里
   解析成绝对路径再落盘。
2. **配置键是 `synthesis.inputs.*`，不是 `vlsi.inputs.*`**。用老键的结果是
   "Top module not specified for synthesis / No input files specified"，而不是报错。
3. **时钟要有单位、还要有 uncertainty**：`period: 10.0` 直接 `TypeError`
   （`TimeValue` 要字符串），缺 `uncertainty` 则 `AssertionError: clock must have an uncertainty`。
4. **MMMC 角落类型只认 `setup` / `hold` / `extra`**，写 `tt` 或 `typical` 都是
   `Invalid MMMC corner type`；角落的**名字**才是 `tt_025C_1v80`。
5. **Hammer 的输出 JSON 是扁平点号键**（`synthesis.outputs.sdc`），不是嵌套字典。
   按嵌套读会得到空 outputs，评估器随即误报 "netlist but no SDC"。

另外把 yosys 的释放物补全成 Hammer 形状：网表在 `runs/syn/<top>.mapped.v`，
SDC 在 `<top>.mapped.sdc`（插件写在 `outputs.sdc`，而 `hammer.par.*` 与
GoalHammer 评估器读 `outputs.output_sdc` —— 同一个文件两个名字）。

## 3. counter 基线结果

```
gh synth → hammer rc=0  corner=tt_025C_1v80  clock=10ns
area 92.5888 um^2   cells 22
gh eval   → OK synthesis  synthesis.release=pass, syn.ppa_present=pass  (0 blocking)
```

单元构成（`counter.mapped.v`）：

| 单元 | 数量 |
|---|---|
| sky130_fd_sc_hd__xnor2_1 | 3 |
| sky130_fd_sc_hd__xor2_1 | 2 |
| sky130_fd_sc_hd__nand2_1 | 2 |
| sky130_fd_sc_hd__a31oi_1 | 2 |
| inv_1 / and4_1 / nor2_1 / nand4_1 / lpflow_isobufsrc_1 | 各 1 |
| **`$_DFFE_PN0P_`（未映射）** | **8** |

**这就是结果里唯一的硬伤，必须写在数字旁边**：yosys 的 `dfflibmap` 没把 8 个
「带使能的异步复位触发器」映射到 sc_hd —— `sky130_fd_sc_hd` 里没有 enable-FF，
`$_DFFE_PN0P_` 需要先被拆成 触发器 + 使能 mux 才能落地。所以：

* 92.59 µm² 是**组合逻辑面积**，不含这 8 个触发器；
* `dfrtp_1` 单颗 25.024 µm²，粗算补上触发器后约 **290 µm²**（使能 mux 另计）；
* 修法明确：在 `synth` 与 `dfflibmap` 之间插一条 `opt_dff -nodffe`。Hammer 的
  yosys 插件 v1.2 没暴露这个钩子，得改插件 tcl 或加 post-syn hook。

## 4. attention RTL 综合：两条路都断在 SV 语法上

不是 PDK 的问题，是工具对 SystemVerilog 的支持面问题：

| 路径 | 结果 |
|---|---|
| yosys 0.27（Hammer yosys 插件） | `fp16_quant.sv:25: ERROR: syntax error, unexpected TOK_PACKAGESEP` —— 0.27 **完全不认 `package`/`import pkg::`**，端口列表里的 `attn_pkg::fp16_t` 直接炸 |
| Genus 15.20（手工 `read_hdl -sv -f`，含 `+incdir+`、`+define+`） | 解析通过，但余 **3 处 `Unresolved subprogram reference [VLOGPT-203]`**：`attn_exp2_lut` / `attn_rne_shift`（`attn_math.svh` 里 `function automatic` 被 `include` 进模块体） |

可选的三条路，按性价比排：

1. **修 Genus 的 include 处理**（推荐）。Hammer 自带 `hammer.synthesis.genus`，
   Cadence license 已在，sky130 的 liberty/lef 是工具无关的。要解决的是 3 个未解析
   函数：把 `attn_math.svh` 直接 `include` 进 package 或改成 package 内 function，
   或在 `read_hdl` 前 `set_db init_hdl_search_path` 用绝对路径再试。
2. **换新 yosys**（0.4x 起 `package`/`import` 支持好很多），但要能拿到新二进制
   —— vm102 连不上 github。
3. **做一个 synth view**：把 package 展平成 `localparam` + 头文件宏，去掉 `::`。
   机械变换可行，但从此「综合过的」和「仿真过的」不是同一份源码，必须显式标注。

现实结论：**attention 的设计本身走的是仓库自带的 Genus + SMIC40 流程**（`hw/flow/synth`），
sky130 综合只适合拿来当"工具链基线"，不适合替代那份报告。

## 5. 之前 21:46 那次失败的根因（已修）

日志尾全是：
`SKY130 sram22_512x32m4w8 SRAM cache does not support corner tt_025C_1v80` →
`Level.ERROR` → 综合根本没开始。根因是 `pdk.yml` 同时开了
`technology.sky130.sram22_sky130_macros` + `vlsi.inputs.sram_parameters`，Hammer 会
预编译**整个** sram22 缓存里的每一种宏，而缓存没有 tt_025C_1v80 条目。
一个不实例化 SRAM 的设计不需要这些键：`gh synth` 生成的 tech.yml 里刻意不写它们。

## 6. 复现

```bash
# 综合（counter，sky130，10 ns）
python -m goalhammer.cli.main synth examples/sky130-synth/plan.json \
    --release-dir obj/sky130-counter

# 用评估器读结果
python -m goalhammer.cli.main eval obj/sky130-counter --activity synthesis
```

产物：

```
obj/sky130-counter/
├── synthesis-output.json        # 补全后的 Hammer 发布物（gh eval 读它）
├── gh-synthesis-output.json     # hammer-vlsi 原始输出（扁平点号键）
├── counter.synth_stat.txt       # 面积/单元数的唯一来源
├── counter.mapped.v             # 映射后网表
└── hammer.log                   # 完整日志（复现凭据）
```
