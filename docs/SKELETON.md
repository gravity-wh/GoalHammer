# GoalHammer 骨架（v0.1）— 继承 Hammer，固定八个 activity

> 对应仓库：`https://github.com/gravity-wh/GoalHammer`
> 日期：2026-12-10　状态：骨架可跑、26 个测试全过，tool/PDK 尚未对接

---

## 0. 这一版做了什么

只做一件事：**把 Hammer 的 activity 词表固定下来，并让三层结构能独立验证。**

不做的：agent loop（等迁移表）、真实 tool 插件、真实 PDK 插件、SSH 平台。
理由写在 `goalhammer/agent/__init__.py` 与 `goalhammer/state/__init__.py` 的模块注释里，
不是遗漏。

```
GoalHammer/
├── pyproject.toml                 # hatchling；hammer 是可选依赖
├── goalhammer/
│   ├── activity/
│   │   ├── __init__.py            # 八 activity 的规格：选择键、nop 插件、IR 键、门控清单
│   │   └── invocation.py          # goal+project → hammer-vlsi argv（唯一知道 CLI 的地方）
│   ├── goal.py                    # goal.yaml 的 schema 与加载（硬/软目标、预算）
│   ├── ir/__init__.py             # 读 *-output.json，不 import hammer
│   ├── eval/__init__.py           # 17 个门控，三值判定
│   ├── state/__init__.py          # 状态记录 + 迁移表 + guard（表本身待用户提供）
│   ├── project/__init__.py        # run 根目录 + gh-config.yml 生成
│   ├── agent/__init__.py          # 占位：接口已定，实现等迁移表
│   ├── platform/__init__.py       # 一次性 subprocess + 头尾截断
│   └── cli/main.py                # gh activities|goal|plan|nop|eval|doctor
├── tests/test_skeleton.py         # 26 个测试，全部对应设计里的一条断言
└── examples/tpu-goal/goal.yaml    # tiny-tpu 的目标文件样例
```

---

## 1. 八个 activity 的固定方式

不是"写死八个字符串"，而是把 Hammer 自己的三样东西抄下来并互相对齐：

| activity | `vlsi.core.*` 选择键 | nop 插件 | 门控 |
|---|---|---|---|
| synthesis | `synthesis_tool` | `hammer.synthesis.nop` | `synthesis.release`, `syn.ppa_present` |
| par | `par_tool` | `hammer.par.nop` | `par.release`, `par.gds_present` |
| drc | `drc_tool` | `hammer.drc.nop` | `drc.release`, `drc.clean` |
| lvs | `lvs_tool` | `hammer.lvs.nop` | `lvs.release`, `lvs.clean` |
| sim | `sim_tool` | `hammer.sim.mocksim` | `sim.release`, `sim.pass` |
| power | `power_tool` | `hammer.power.nop` | `power.release`, `power.reported` |
| formal | `formal_tool` | `hammer.formal.nop` | `formal.release`, `formal.equivalent` |
| timing | `timing_tool` | `hammer.timing.nop` | `timing.release`, `timing.wns`, `timing.tns` |

`tests/test_skeleton.py::test_every_declared_gate_is_implemented` 会断言：
activity 里列出的每个门控名，`eval.GATES` 里必须有对应可调用对象。这条测试存在的意义是——
**不能给评审看一个评分器兑现不了的承诺。**

---

## 2. 三条已经落地的设计约束

### 2.1 `-p` 而不是 `-e`

Hammer 的 `-e`（environment config）**不会被写进 `*-output.json`**；只有 `-p` 会。
所以任何必须出现在 release 里的事实都得走 `-p`。`invocation.py` 里没有任何生成 `-e` 的路径，
这条靠 `test_invocation_uses_p_not_e` 锁住。

### 2.2 `--obj_dir` 永远显式传

它会回落到环境变量 `HAMMER_DRIVER_OBJ_DIR`。一个残留的环境变量把 release 写到别处，
是最难查的一类错误——程序不报错，只是 evaluator 永远读到"还没有结果"。

### 2.3 三值判定：`pass / fail / unknown`

`unknown` 与 `fail` 一样阻塞，但报告不同。这条沿用 `nano-ic-agent` 里约束账本的逻辑：
**"还没测"不能被当成"测了没问题"，也不能被当成"测了有问题"。**
`gh eval` 在没有任何 release 时输出 8 个 activity 全 `unknown`，退出码为 0——
因为没有东西失败，只是还没有东西。

---

## 3. 已验证的行为

```bash
$ python -m pytest tests -q
26 passed

$ gh activities
synthesis  vlsi.core.synthesis_tool  hammer.synthesis.nop  synthesis.release, syn.ppa_present
...（八行）

$ gh plan examples/tpu-goal/goal.yaml
[synthesis] hammer-vlsi synthesis -p '.../gh-config.yml' --obj_dir '.../obj' -o gh-synthesis-output.json
  expected: synthesis-output.json
[par] ...
[timing] ...

$ gh eval examples/tpu-goal/obj
BLK synthesis  synthesis.release=unknown, syn.ppa_present=unknown
      synthesis.release      unknown no synthesis-output.json yet
...（八个 activity 全 unknown）
```

`gh plan` 是这一版最重要的命令：它不花一分钟，却能证明
**goal → activities → argv** 三层是一致的。任何一层改动导致命令拼错，在这里就暴露。

---

## 4. 等迁移表时，表需要填哪些字段

`state/__init__.py` 里的 `Transition` 已经定义好了，YAML 形态是：

```yaml
- from: IDLE
  on: plan
  to: L0_SYNTAX
  require: []              # 门控名列表，空表示无条件
  note: 首轮直接进语法层，不给 probe 的机会
- from: L3_SYNTH
  on: pass
  to: L4_PHYS
  require: [synthesis.release, syn.ppa_present]
```

三个提醒，都是写表时容易出问题的地方：

1. **`require` 里必须是 `eval.GATES` 中存在的名字。** 写错名字会在 `Guard.check` 时返回
   `gate 'x' has no verdict`，而不会静默放过——但表写错时不报错，只在运行时拒绝，比编译期错误难查。
   建议骨架先加一条 `gh lint-table <path>` 做静态检查。
2. **没有匹配行就是拒绝**，没有默认行。`TransitionTable.next()` 找不到行会抛异常并打印该状态
   下的合法事件列表。这是故意的：一个"什么都能转"的默认行会让状态机变成装饰。
3. **`signoff` 类（drc/lvs/timing/power）不占独立 layer**，它们的 verdict 汇总进 `par` 的门控。
   如果表里给它们各开一个 layer，会出现"签核通过但 par 还没通过"这种自相矛盾的状态。

---

## 5. 尚未做、且是故意的

| 项 | 为什么现在不做 |
|---|---|
| agent loop | system prompt 要从 layer 生成，layer 词表未定 |
| 真实 tool 插件 | 等你说要接哪个（VCS / Genus / Yosys / OpenROAD） |
| 真实 PDK 插件 | 等 tool 定了再定，否则 tech.json 的库列表要写两遍 |
| SSH 平台 | `platform/run_local` 的接口已经是最终形状，换实现不改调用方 |
| `gh lint-table` | 迁移表到手后再写，否则是猜需求 |

---

## 6. 下一步

你说"之后我会对接好 tool 和 PDK"。对接时我建议的顺序是：

1. **先接一个 PDK 插件**（`goalhammer-tech-nangate45` 或直接复用 `hammer.technology.nangate45`）。
   只需让 `gh nop` 从 `NOT FOUND` 变成能列出 release，就证明继承链通了。
2. **再接一个 tool 插件**（synthesis 优先）。这时才会第一次看到非空的 `synthesis-output.json`，
   `syn.ppa_present` 门控才有真实数据。
3. **最后才是迁移表落进 `TransitionTable`**。因为表里的 `require` 要引用真实存在的门控输出。

如果顺序反过来（先写表再接工具），表里引用的门控会全是 `unknown`，状态机永远停在第一层。
