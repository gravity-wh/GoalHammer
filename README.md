# GoalHammer

在 UCB [Hammer](https://github.com/ucb-bar/hammer) 之上构建的 goal-driven 数字 IC 设计 agent。

**不重写 Hammer。** `HammerTool`、`HammerTechnology`、`HammerLibrary`、hook 机制与 Hammer IR
全部继承；GoalHammer 只加三样 Hammer 刻意不具备的东西：

1. **goal** —— 把"这次到底要做到什么"写成机器可读的文件（硬目标 / 软目标 / 预算）；
2. **分层 evaluator** —— 把柔性的优化愿望切成阶段性的硬门控，每一层只回答是/否，不给建议；
3. **确定性状态机** —— 包在一个极简 bash 主控外面，让"现在在第几层"由状态机决定，而不是由模型决定。

```text
                    goal.yaml
                        |
              +---------+---------+
              |                   |
        状态机（确定性）      evaluator（分层门控）
              |                   |
              +---------+---------+
                        |
          goalhammer/activity/*  <--- 继承 HammerTool
                        |
              hammer-vlsi（不改动）
```

## 为什么 activity 词表是固定的八个

Hammer 已经定义了这套动词，且 `vlsi.core.*` 是**唯一**的插件选择点。所以"activity"
是一个封闭词表，而不是开放集合。把它写死的好处很直接：写错一个不存在的 activity 会在
import 时失败，而不是在综合跑了 20 分钟之后。

| activity | 选择键 | 默认插件 |
|---|---|---|
| synthesis | `vlsi.core.synthesis_tool` | `hammer.synthesis.nop` |
| par | `vlsi.core.par_tool` | `hammer.par.nop` |
| drc | `vlsi.core.drc_tool` | `hammer.drc.nop` |
| lvs | `vlsi.core.lvs_tool` | `hammer.lvs.nop` |
| sim | `vlsi.core.sim_tool` | `hammer.sim.mocksim` |
| power | `vlsi.core.power_tool` | `hammer.power.nop` |
| formal | `vlsi.core.formal_tool` | `hammer.formal.nop` |
| timing | `vlsi.core.timing_tool` | `hammer.timing.nop` |

八个之外的任何东西都不是 activity：它要么是某个 activity 输出上的一个门控，要么不该在
GoalHammer 里。

## 分层边界

| 模块 | 知道什么 | 不知道什么 | 规模上限 |
|---|---|---|---|
| `activity/` | 八个 activity 的名字、输入输出 IR 键、产物契约 | 状态机、goal | -- |
| `eval/` | 每层一个门控、结构化观测 | 怎么修 | 800 行 |
| `state/` | 当前 layer、迁移条件、计数器 | 命令怎么拼 | 300 行 |
| `agent/` | 一条 bash 动作、线性 messages | 自己在第几层 | 200 行 |

规模上限是设计的一部分，不是愿景。主控一旦超过 200 行，它就不再是 mini-swe 那个内核了。

## 快速开始

```bash
# 骨架本身只需要 pydantic 与 PyYAML
pip install -e .
python -m pytest tests -q          # 53 passed

# 看八个 activity 及其门控
gh activities

# 校验一个 goal 文件
gh goal examples/tpu-goal/goal.yaml

# 零成本验证 goal -> activities -> argv 三层一致（最重要的一条命令）
gh plan examples/tpu-goal/goal.yaml

# 对 obj_dir 里已有的 release 跑门控
gh eval obj/

# sim + 综合两份 release 合成作业表 2（面积/周期/时延/功率/能耗/A₀A·D₀D·E₀E·J）
gh table2 examples/attn-table2/plan-sm40-full.json --release-dir obj/attn-table2

# 单变量对照 → 表 3 + 六道控制变量门控 + 下一步实验队列（退出码=门控判定）
gh table3 examples/attn-table3/plan.json --release-dir obj/attn-table3
```

`gh plan` 不花一分钟，却能证明三层没有走样。这是唯一能在没有 EDA 工具时验证架构的命令。

## 接入真实的 tool 与 PDK

Hammer 本身是可选依赖：

```bash
pip install -e '.[hammer]'         # 装上 hammer-vlsi 之后 gh nop 才会真的执行
```

推荐顺序（理由见 `docs/SKELETON.md` §6）：

1. 先接 PDK 插件 —— 让 `gh nop` 从 `NOT FOUND` 变成能看到 release，证明继承链通了；
2. 再接 synthesis tool 插件 —— 第一次看到非空的 `synthesis-output.json`；
3. 最后才落状态机迁移表 —— 因为表里的 `require` 要引用真实存在的门控输出。

顺序反过来写表，表里引用的门控会全是 `unknown`，状态机永远停在第一层。

## 文档

| 文件 | 内容 |
|---|---|
| `docs/SKELETON.md` | 骨架的设计理由、已验证行为、迁移表接口 |
| `docs/goalhammer-module-code-spec-v2.md` | 模块级代码规范 |
| `docs/EDA-BACKEND.md` | vm102 EDA 后端接入记录 |
| `docs/PDK-AUDIT.md` | PDK 可用性盘点 |
| `docs/ATTENTION-BASELINE.md` | attention 基线复现 |
| `docs/ATTENTION-TABLE2.md` | attention 表 2（实现结果与综合效率）复现：A/D/E/J 怎么来、边界在哪 |
| `docs/EVALUATOR-CONTROLLED.md` | 表 3 复现 + evaluator 设计：六道控制变量门控、诊断/弹性/队列三层引导 |
| `docs/SKY130-INSTALL.md` / `SKY130-SYNTH.md` | sky130 安装与综合 |

## 已知状态

- 骨架可跑，70 个测试覆盖骨架断言 + table2 的表算术；
- `agent/` 与迁移表是空的，且注释里写明了为什么（layer 词表未定，现在写出来要重写）；
- 真实 tool / PDK 插件尚未接入；
- **attention 的仿真基线与作业表 2 已在 vm102 上端到端复现**：`gh simflow` 6/6 类、
  12/12 任务 PASS（FSDB 131 信号，Verdi 可开），`gh repoflow` 综合 SC9MC tt
  171 005 µm² / 57 690 单元 / WNS 0 / 40.5459 mW，`gh table2` 出表 2。
  见 `docs/ATTENTION-BASELINE.md`、`docs/ATTENTION-TABLE2.md`；
- **单变量对照与 evaluator 引导已落地**：`gh table3` 出表 3（位宽 16/13→10/7：面积 −18.8%、
  能耗 −16.7%、时延 ±0、J=1.14，六道门控全 PASS），并把"下一步动哪个变量"排成带证据标签与
  前置条件的队列。见 `docs/EVALUATOR-CONTROLLED.md`；
- **但 vm102 上 sky130 + OpenROAD 的官方 e2e `pass` 设计已跑通完整 RTL→GDS**
  （syn/par/drc/lvs 全 rc=0，产出 GDS）。见 `docs/SKY130-INSTALL.md` §6.7 与
  `examples/hammer-e2e-pass/`。这条链路走的是 Hammer 原生 `make redo-* args=...`
  step 级控制，与 GoalHammer 自己的 activity 级状态机是两层——spec v2 §7.2 的
  `RedoFlowController` 尚未实现。

## 许可

BSD-3-Clause，与 Hammer 一致。
