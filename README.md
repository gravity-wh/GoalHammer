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
| `docs/SKY130-INSTALL.md` / `SKY130-SYNTH.md` | sky130 安装与综合 |

## 已知状态

- 骨架可跑，53 个测试对应设计里的 53 条断言；
- `agent/` 与迁移表是空的，且注释里写明了为什么（layer 词表未定，现在写出来要重写）；
- 真实 tool / PDK 插件尚未接入。

## 许可

BSD-3-Clause，与 Hammer 一致。
