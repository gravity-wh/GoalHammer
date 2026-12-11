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

### 6.7 下一步

配置已 ready，可跑官方 e2e 的 `pass` 设计 RTL→GDS
（`make build && make syn && make par && make drc && make lvs`），
验证完整开源流程。本仓库 `gh sim`/`gh wave` 仿真链路不受影响。