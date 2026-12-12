# VM102 上 sky130 + OpenROAD 安装记录

安装日期：2026-12-10
落点：`/opt/PDKs/sky130-openroad`（591G 独立盘，装后剩 305G）

## 1. 装了什么

Hammer 官方 `openroad-sky130` 教程的 5 个 conda 环境，全部就位：

| 环境 | 路径 | 用途 | 验证 |
|---|---|---|---|
| conda-yosys | `conda-yosys/` | RTL 综合 | `yosys -V` → 0.27+3 ✅ |
| conda-openroad | `conda-openroad/` | 综合 + 布局布线 | `openroad -version` → RC=0 ✅ |
| conda-klayout | `conda-klayout/bin/klayout` | DRC / GDS 查看 | 二进制可执行 ✅ |
| conda-signoff | `conda-signoff/bin/{magic,netgen}` | 开源 DRC/LVS signoff | 二进制可执行 ✅ |
| conda-sky130 | `conda-sky130/share/pdk/sky130A` | sky130A PDK 数据（8.7GB） | Liberty/tech 文件就位 ✅ |

PDK 数据：`conda-sky130/share/pdk/sky130A/`，8.7GB，`libs.ref` 下 9 个 stdcell 宏，
关键 Liberty `libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib` 已确认存在。

磁盘占用（`/opt/PDKs`，591G 盘用 47%）：

```
8.7G  conda-sky130      <- sky130A PDK
968M  conda-openroad
795M  conda-klayout
364M  conda-signoff
236M  conda-yosys
```

总计约 11GB（远小于文档标的 42GB，因为用了预编译 `open_pdks.sky130a` 包而非从源码编译）。

## 2. 环境激活（关键）

VM102 的系统 `LD_LIBRARY_PATH` 指向 Cadence INCISIVE152 的旧库，会遮蔽
OpenROAD 需要的新版 `libgomp.so.1`，导致直接调用 openroad 报
`version GOMP_4.0/4.5 not found`。已创建激活脚本：

```bash
source /opt/PDKs/sky130-openroad/activate.sh
# -> 设置 PATH / LD_LIBRARY_PATH / SKY130A，全部工具可正常运行
```

脚本会把 EDA 工具库前置、剔除 Cadence 的污染路径，并设置
`SKY130A=/opt/PDKs/sky130-openroad/conda-sky130/share/pdk/sky130A`。

激活后验证：`openroad -version` 正常，`yosys -V` 正常。

## 3. 踩坑记录（重要，别重复踩）

1. **anaconda.org 不支持 HTTP Range**：`curl -r` 和 `curl -C -`（断点续传）
   都返回 `200 OK` 而非 `206`，服务器忽略分段请求。8 段并行下载时每个
   curl 都在重下完整文件，累计 1.78GB > 目标 1.29GB 且永远拼不出正确包。
   **结论：这个源只能单连接完整下载，不能分段、不能续传。**
2. **VM102 直连 anaconda.org 只有 ~52KB/s**（micromamba 更慢）；本机直连
   约 2.4MB/s，快 4 倍。最终方案：本机下载 1.29GB → scp 进 VM102 的
   mamba 缓存 → micromamba `--offline create`。本机下载 6 分钟，scp 19 分钟。
3. **Cadence libgomp 污染**：系统 `LD_LIBRARY_PATH` 里的
   `/opt/cadence/INCISIVE152/tools/lib*/libgomp.so.1` 太旧，OpenROAD 报
   `GOMP_4.0/4.5 not found`。`activate.sh` 已覆盖为干净路径。
4. **Hammer 的 PDK 数据缺口已补上**：之前 `hammer-vlsi` 自带 sky130 插件
   代码但无 PDK 数据，现在 `sky130A` 就位，可以配 `technology.sky130.sky130A`。

## 4. 当前状态 / 后续

- 装好的工具（都在 `/opt/PDKs/sky130-openroad/`）：
  yosys 0.27、OpenROAD 2.0_7070、klayout 0.28.5、magic 8.3.427 + netgen 1.5.250、sky130A PDK 8.7GB
- 磁盘：591G 盘用 47%，305G 可用，无压力
- 下一步：配 Hammer YAML（`technology.sky130.sky130A`），跑官方
  `e2e/openroad-sky130` 的 `pass` 设计验证 RTL→GDS 全链路
- 本仓库的 `gh sim`/`gh wave` 仿真链路不受影响，可继续用

## 5. 复现命令

```bash
# 在 VM102 上
source /opt/PDKs/sky130-openroad/activate.sh
openroad -version && yosys -V
ls $SKY130A/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib
```

## 6. Hammer PDK Setup 配置（sram / io / NDA 全部）

按官方文档 `Technology/Sky130.html` 完成全部 PDK 键配置。配置文件在
`examples/sky130-hammer/`，已同步到 VM102 `/opt/PDKs/sky130-openroad/hammer-configs/`。

### 6.1 配置项清单与状态

| 官方键 | 值 | 状态 |
|---|---|---|
| `technology.sky130.sky130A` | `/opt/PDKs/sky130-openroad/conda-sky130/share/pdk/sky130A` | ✅ 8.7GB |
| `technology.sky130.sram22_sky130_macros` | `/opt/PDKs/sky130-openroad/sram22_sky130_macros` | ✅ 新装 326MB |
| `technology.sky130.openram_lib` | 未设（用 sram22） | 可选 |
| `technology.sky130.sky130_nda` | **未设** | 开源流程不需要 |
| `technology.sky130.sky130_cds` | 未设 | 仅 Pegasus 需要 |
| `technology.sky130.io_file` | 未设（用默认模板） | 有 ring.io 时再设 |

### 6.2 SRAM 宏（已装 + 已验证）

装的是 sram22 预编译宏（Hammer ≥1.0.2 只支持 sram22，不再支持 OpenRAM）：
- 来源：`github.com/rahulk29/sram22_sky130_macros`（本机下载 tarball → scp → 解压）
- 位置：`/opt/PDKs/sky130-openroad/sram22_sky130_macros`
- 内容：23 个宏目录、22 个 LEF、66 个 Liberty（ff_n40C_1v95 / ss_100C_1v60 /
  tt_025C_1v80 三角）、GDS.gz / SPICE / Verilog，326MB
- 配置：`vlsi.inputs.sram_parameters` 指向 Hammer 自带
  `extra/sram22/sram-cache.json`，meta `["prependlocal","transclude","json2list"]`

### 6.3 IO 库（已在 PDK 内，无需额外装）

`sky130_fd_io` 和 `sky130_ef_io` 都在 sky130A 的 `libs.ref/sky130_fd_io/`
（cdl/gds/lef/lib/mag/maglef/spice/verilog 齐全）。efabless MPW IO ring 模板
`efabless_template.io` 由 Hammer 插件自带。只有做 MPW/ChipIgnite 且已有 populate 好的
`ring.io` 时才需要设 `technology.sky130.io_file`。

### 6.4 NDA（明确不装）

官方原话：NDA PDK **只在用 Siemens Calibre 做 signoff DRC/LVS 时需要**，
"NOT REQUIRED for the remaining commercial flow, as well as the open-source tool flow"。
VM102 没有 `skywater-src-nda`，开源流程用 klayout DRC + netgen LVS，完全不需要。
`sky130_nda` 键故意留空。Hammer defaults 里 `pdk_home` 指向不存在的
`${sky130_nda}/s8/V2.0.1`，但不用 Calibre 时无害。

### 6.5 一个重要坑：Hammer YAML 不展开 shell 变量

用户直觉写法 `technology.sky130.sky130A: "$SKY130A"` 是**错的**——Hammer 读到的是
字面字符串 `$SKY130A`。必须写绝对路径。为此提供 `gen_config.py`：
在 VM102 上 source activate.sh 后，从 `$SKY130A` 自动生成绝对路径配置：

```bash
source /opt/PDKs/sky130-openroad/activate.sh
cd /opt/PDKs/sky130-openroad/hammer-configs
python3 gen_config.py -o sky130-generated.yml --check
# path check: 3/3 exist
```

### 6.6 验证结果（真跑 hammer-vlsi）

```
hammer-vlsi -p pdk.yml -p tool-openroad.yml -p sram.yml --obj_dir ... sram_generator
RC=0，无 error
output.json: 39 个 sram22 宏库全部加载（name + corner 信息）
```

日志里 "SKY130 sram22_xxx does not support corner tt_025C_1v80 with rcc/rc extraction"
是正常的：sram22 只提供 tt/ff/ss 三角 Liberty，没有 RC 提取数据，Hammer 逐个
corner 探测后选中可用的 lib。不是错误。

### 6.7 官方 e2e `pass` 设计 RTL→GDS 全链路（已完成）

配置就绪后，在 VM102 上把 Hammer 官方 `e2e/` 最小集部署到
`/opt/PDKs/sky130-openroad/e2e/`，并跑通 `make build/syn/par/drc/lvs`。
仓库副本：`examples/hammer-e2e-pass/`。

**部署文件**（官方原版 + `vm102-env.yml`）：

| 文件 | 来源 | 作用 |
|---|---|---|
| `Makefile` | hammer master `e2e/Makefile` | `redo-*` target 与 `args` 参数（`HAMMER_EXTRA_ARGS`） |
| `example-driver` | 官方 | `CLIDriver` 子类，可挂 par hook |
| `configs-env/vm102-env.yml` | **本地定制** | 把 bwrc-env.yml 的路径换成 `/opt/PDKs/sky130-openroad/conda-*`，含 `sky130A` 与 `sram22_sky130_macros` |
| `configs-pdk/sky130.yml` | 官方 | `vlsi.core.technology` + pin 约束 + sram compiler |
| `configs-tool/or.yml` | 官方 | yosys / openroad / klayout / netgen 工具选择 |
| `configs-design/pass/{common,sky130}.yml` | 官方 | top=pass、10ns clock、placement/delay 约束 |
| `src/pass.v` | 官方 | 单寄存器 passthrough（150 B） |

`pass` 是官方最简单的 pipecleaning 设计：一个 DFF（`out <= in` @posedge clock），
专门用来验证工具链通断。

**运行**（必须先 activate 并前置 hammer venv 的 PATH）：

```bash
source /opt/PDKs/sky130-openroad/activate.sh
export PATH=/root/eda-venvs/hammer/bin:$PATH   # example-driver 用 env python3
cd /opt/PDKs/sky130-openroad/e2e
make build env=vm102 tools=or pdk=sky130 design=pass   # 生成 hammer.d
make syn  env=vm102 tools=or pdk=sky130 design=pass
make par  env=vm102 tools=or pdk=sky130 design=pass
make drc  env=vm102 tools=or pdk=sky130 design=pass
make lvs  env=vm102 tools=or pdk=sky130 design=pass
```

**结果**：

| 步骤 | RC | 产物 / 结论 |
|---|---|---|
| build | 0 | `hammer.d` 29 KB，30 个 `redo-*` target，sram_generator 空输出（pass 无 SRAM） |
| syn | 0 | 1×`sky130_fd_sc_hd__dfxtp_1`，面积 20.0192 µm²，`pass.mapped.v` |
| par | 0 | `pass.gds` 116 KB、`pass.def`、`pass.par.spef`、`pass.par.sdf.gz`、`pass.lvs.v` |
| drc | 0 | klayout `sky130A.lydrc` 干净，report-database 0 violation |
| lvs | 0 | netgen 34 devices 数量匹配；`failed pin matching` 是 pin 顺序告警（out↔clock、VDD↔VSS），非拓扑错误 |

**Hammer 原生 flow control 实测**（这是 spec v2 §7.2 想映射的语义）：

```bash
make redo-drc env=vm102 tools=or pdk=sky130 design=pass \
  args="--only_step set_klayout_args"
# RC=0
# [drc] Running sub-step 'set_klayout_args'
# [drc] Sub-step 'create_view_drc_script' skipped due to pause hook
```

`hammer.d` 里每个 action 都有 `redo-<action>` target，`args=` 把 CLI flag 透传给
`hammer-vlsi`。Klayout DRC 插件的真实 step 名只有 `set_klayout_args` 和
`create_view_drc_script`——名字错了 Hammer 会明确报
`Target step ... does not exist` 而不是静默通过。

**与 GoalHammer 的关系**：这 30 个 `redo-*` + `--from_step`/`--only_step`
是 Hammer **action 内部**的 step 级裁剪；GoalHammer 的 `state` 层是 **activity 之间**
的编排，二者互补不重叠。spec v2 §7.2 规划的 `RedoFlowController`
（把 patch 键映射成 `redo-syn`/`redo-par` + step 范围）在代码里**尚未实现**——
`goalhammer/state/__init__.py` 目前只有 `State`/`Transition`/`Guard`/`fire`
骨架，迁移表为空。本仓库的 `gh synth` 直接调 `hammer-vlsi synthesis`，
没有透传任何 step flag。

**踩坑**：

1. `example-driver` 用 `#!/usr/bin/env python3`，不前置
   `/root/eda-venvs/hammer/bin` 会 `ModuleNotFoundError: No module named 'hammer'`。
   官方 bwrc-env.yml 假设 hammer 已在 PATH。
2. Tailscale DERP 中继下每个 scp 都重新握手；8 个小文件逐个传要 2 分钟以上，
   打包成 3 KB tgz 一次传只要几秒。
3. `make build` 会先跑 sram_generator 生成 `sram_generator-output.json`
   （pass 无 SRAM，输出空），否则 `hammer.d` 依赖的目标不存在。
4. Klayout DRC 报告是 XML，`grep '^<'` 数出的 3 行是 XML 标签不是 violation，
   真正的 violation 要看 `<categories>` 里的内容（本例为空）。
5. netgen LVS 的 `failed pin matching` 来自 OpenROAD `write_verilog` 与
   GDS 提取的 pin 顺序差异，设备数/类型匹配，rc=0，不是 signoff 失败。