# GoalHammer 模块功能代码设计文档（v2：含闭环记忆、离线蒸馏与条件注入规范）

《GoalHammer 项目说明文档》确立了系统的四维正交架构、硬性 Evaluator 框架与七状态编排逻辑。为了将顶层架构转化为可协作开发、可单元测试、可静态类型检查的工程代码，本文档依据软件工程模块化设计规范，对 GoalHammer 的 Python 代码包结构、全局数据契约、核心类与方法签名、插件抽象基类、**闭环记忆与离线技能蒸馏体系**、CLI 命令行入口以及测试验证矩阵进行完整定义。

本规范在设计上严格遵循**单向依赖原则**与**契约先行（Contract-First）**原则：上层控制平面（`core`）仅依赖强类型数据契约（`schemas`）、评估门控抽象（`evaluators`）与条件技能记忆（`memory`），严禁直接导入具体 EDA 工具或 PDK 实现；所有异构工具、工艺规则与芯片靶标均通过标准接口注入，从而在工程代码层面锁定 `mini-swe-agent` 极简内核的低耦合特性。

---

## 1. 工程包结构与模块依赖拓扑

GoalHammer 采用标准 Python `src/` 布局，将“运行时包代码”、“芯片靶标 Project Pack 资源”与“全局配置模板”物理分离。这一隔离不仅符合 Python 打包规范，也配合 `CVDP_RTL_Agent` 的路径白名单机制，防止 Agent 在受控沙箱内越权修改核心编排器、技能库或隐藏测试用例。

### 1.1 仓库与 Python 包布局

项目的标准目录布局与包职责划分如下表所示，其中 `src/goalhammer/` 为可安装的只读核心包，而 `packs/` 与运行期检出的工作树分别承担只读靶标定义与隔离演化的角色。

| 仓库路径 | 所属层级 | 核心文件与工程职责 |
| :--- | :--- | :--- |
| `pyproject.toml`、`containers/` | 构建与镜像 | Python 包依赖（Pydantic v2、PyYAML、`pyslang==12.0.0`）、CLI 入口及开源 EDA 容器定义（`Containerfile.oss`） |
| `src/goalhammer/cli.py`、`exceptions.py` | 入口与异常 | 统一 CLI 命令（`ghm run` / `eval` / `audit` / `pareto` / `distill`）与分层异常退出码映射 |
| `src/goalhammer/schemas/` | 全局契约层 | `state.py`、`diagnostic.py`、`goal.py`、`pack.py`、`pdk.py`、`config.py`、`memory.py`，无业务逻辑与外部依赖 |
| `src/goalhammer/core/` | 控制平面 | `kernel.py`、`orchestrator.py`、`worktree.py`、`prompt_builder.py`、`ledger.py`、`sandbox.py` |
| `src/goalhammer/evaluators/` | 裁判与评估层 | `pipeline.py`、`gates.py`、`compressor.py`、`pareto.py`（Depth 0–4 门控与帕累托注册表） |
| `src/goalhammer/memory/` | 记忆与蒸馏层 | `trajectory.py`、`distiller.py`、`skill_registry.py`（Git 轨迹导出、`S6` 离线蒸馏与 `S2` 条件注入） |
| `src/goalhammer/plugins/tools/` | 工具插件槽 | `base.py`、`verilator.py`、`symbiyosys.py`、`yosys.py`、`openroad.py`（继承 Hammer Action 分类） |
| `src/goalhammer/plugins/pdks/` | 工艺插件槽 | `base.py`、`nangate45.py`、`sky130hd.py`、`asap7.py`（继承 `HammerTechnology` 与 `TechJSON`） |
| `src/goalhammer/packs/` | 靶标加载层 | `loader.py`、`path_guard.py`（Project Pack 五元组加载与写白名单拦截） |
| `src/goalhammer/configs/` | 配置引擎层 | `resolver.py`、`patch_validator.py`、`flow_control.py`（4 级 IR 覆盖与局部重跑映射） |
| `packs/`、`configs/`、`skills/`、`tests/` | 资源与测试 | 内置 `tinytinytpu_co/` 与 `prizm_tpu/` 靶标包、全局 `defaults.yml`、持久化技能库及 `unit`/`integration`/`security` 测试 |

### 1.2 模块间单向依赖矩阵

为避免循环导入并支持独立单元测试，系统强制实施自顶向下的有向无环依赖约束。下表定义了各包允许导入的直接下级包以及严禁跨越的反向边界。

| 源码包名 | 允许直接依赖的内部包 | 严禁依赖的包（架构红线） | 核心解耦目标 |
| :--- | :--- | :--- | :--- |
| `goalhammer.schemas` | 无（仅标准库与 Pydantic） | 所有其他 `goalhammer.*` 包 | 保证纯数据契约零副作用，可独立序列化 |
| `goalhammer.configs` | `schemas`、`exceptions` | `core`、`evaluators`、`plugins`、`memory` | 配置解析与 IR 合并完全脱离执行态 |
| `goalhammer.plugins.pdks` | `schemas`、`exceptions` | `core`、`plugins.tools`、`packs`、`memory` | 工艺物理规则与具体 EDA 工具及芯片正交 |
| `goalhammer.plugins.tools` | `schemas`、`configs`、`exceptions` | `core`、`packs`、`plugins.pdks`（仅通过 `TechSpec` 接口读取） | 工具渲染与日志解析与特定芯片及工艺解耦 |
| `goalhammer.packs` | `schemas`、`configs`、`exceptions` | `core`、`plugins.tools`、`memory` | Project Pack 仅声明意图与边界，不绑定执行引擎 |
| `goalhammer.memory` | `schemas`、`exceptions` | `core`、`evaluators`、`plugins` | 轨迹记录与技能库保持纯数据与检索逻辑，不直接调用工具 |
| `goalhammer.evaluators` | `schemas`、`plugins`、`packs`、`configs` | `core`、`memory` | 硬性 Evaluator 作为独立裁判，不感知状态机或历史经验 |
| `goalhammer.core` | `schemas`、`evaluators`、`memory`、`packs`、`configs` | `plugins.tools.*` 具体实现类 | 主控仅通过抽象接口与 CLI 驱动，保持 `mini-swe-agent` 极简性 |

---

## 2. 全局数据契约与类型模型（`goalhammer/schemas/`）

所有跨模块通信均通过 `Pydantic v2` 不可变模型（`frozen=True`）与强类型 `Enum` 传递，彻底消除字典键拼写错误与隐式类型转换。

### 2.1 状态、评估深度与诊断契约

`schemas/state.py` 与 `schemas/diagnostic.py` 固化了状态机迁移与硬性 Evaluator 反馈之间的唯一通用语言。以下核心类型定义确保任何深度的工具输出都必须映射为枚举化的 `StatusCode` 与标准化的诊断负载。

```python
from enum import Enum
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class StateId(str, Enum):
    S0_INIT_BASELINE = "S0_INIT_BASELINE"
    S1_CORRECTNESS_REPAIR = "S1_CORRECTNESS_REPAIR"
    S2_BOTTLENECK_DIAGNOSE = "S2_BOTTLENECK_DIAGNOSE"
    S3_SHALLOW_RTL_EXPLORE = "S3_SHALLOW_RTL_EXPLORE"
    S4_DEEP_BACKEND_VALIDATE = "S4_DEEP_BACKEND_VALIDATE"
    S5_JUMP_OR_ESCALATE = "S5_JUMP_OR_ESCALATE"
    S6_CONVERGED_OR_HALT = "S6_CONVERGED_OR_HALT"


class EvalDepth(int, Enum):
    PRE_FLIGHT = -1
    DEPTH_0_LINT_IFACE = 0
    DEPTH_1_FUNC_SIM = 1
    DEPTH_2_FORMAL_EQ = 2
    DEPTH_3_SHALLOW_SYN = 3
    DEPTH_4_DEEP_PAR_STA = 4


class StatusCode(str, Enum):
    ERR_SYNTAX = "ERR_SYNTAX"
    ERR_PORT_MISMATCH = "ERR_PORT_MISMATCH"
    ERR_FUNC_FAIL = "ERR_FUNC_FAIL"
    ERR_EQUIV_VIOLATION = "ERR_EQUIV_VIOLATION"
    ERR_BACKEND_DRC = "ERR_BACKEND_DRC"
    ERR_TIMEOUT = "ERR_TIMEOUT"
    PASS_SHALLOW = "PASS_SHALLOW"
    PASS_DEEP = "PASS_DEEP"


class ParetoRelation(str, Enum):
    DOMINATES = "Dominates"
    NON_DOMINATED = "Non-dominated"
    DOMINATED = "Dominated"
    INELIGIBLE = "Ineligible"


class BottleneckItem(BaseModel, frozen=True):
    module: str
    signal_or_path: str
    line_range: Optional[tuple[int, int]] = None
    metric_name: str
    severity_value: float
    summary: str = Field(max_length=240)


class DeltaMetrics(BaseModel, frozen=True):
    area_um2: Optional[float] = None
    wns_ns: Optional[float] = None          # 统一归一化为 ns
    tns_ns: Optional[float] = None
    power_mw: Optional[float] = None
    hpwl_um: Optional[float] = None
    logic_depth: Optional[int] = None
    delta_area_pct: Optional[float] = None
    delta_wns_ns: Optional[float] = None
    delta_power_pct: Optional[float] = None
    fom: Optional[float] = None
    ppa_geomean: Optional[float] = None
    pareto_relation: ParetoRelation = ParetoRelation.INELIGIBLE


class DiagnosticPayload(BaseModel, frozen=True):
    status_code: StatusCode
    max_depth_reached: EvalDepth
    duration_sec: float
    delta_metrics: DeltaMetrics
    bottleneck_map: List[BottleneckItem] = Field(default_factory=list, max_length=5)
    suggested_transition: Optional[StateId] = None
    compressed_summary: str = Field(max_length=600)  # 严格限制 <150 tokens 文本体积
```

### 2.2 Goal、Project Pack 与 PDK 契约

`schemas/goal.py`、`schemas/pack.py` 与 `schemas/pdk.py` 分别对应四个正交插槽中除工具外的三类静态配置契约，使多目标偏好、芯片微架构边界与工艺物理规则均可静态校验。

```python
class ObjectiveAxis(BaseModel, frozen=True):
    metric: Literal["area_um2", "wns_ns", "tns_ns", "power_mw", "fom"]
    direction: Literal["minimize", "maximize"]
    target_threshold: Optional[float] = None
    priority_weight: float = Field(default=1.0, ge=0.0)


class InvariantSpec(BaseModel, frozen=True):
    preserve_ports: bool = True
    preserve_latency_cycles: bool = True
    require_formal_equiv: bool = True
    max_numerical_error: Optional[float] = None


class GoalConfig(BaseModel, frozen=True):
    goal_id: str
    invariants: InvariantSpec
    objectives: List[ObjectiveAxis]
    shallow_promote_min_gain_pct: float = 2.0   # S3 晋级 S4 的最小浅层收益阈值
    patience_threshold: int = 3                 # ARES 连续停滞触发升级阈值
    max_repair_retries: int = 3                 # S1 连续修复上限
    wall_clock_limit_sec: int = 480             # 对齐 CVDP_RTL_Agent 单题上限
    max_turns: int = 40
    budget_limit_usd: float = 5.0


class ProjectPackSpec(BaseModel, frozen=True):
    pack_id: str
    top_module: str
    rtl_files: List[str]
    writable_whitelist: List[str] = Field(
        default_factory=lambda: ["rtl/", "verif/", "docs/", "rundir/agent_tb/"]
    )
    hidden_test_entrypoint: str
    formal_config_path: Optional[str] = None
    vlsi_inputs: Dict[str, object]              # 兼容 Hammer vlsi.inputs 命名空间
    harness_md_path: str
    submodules: List[str] = Field(default_factory=list)


class TechSpec(BaseModel, frozen=True):
    pdk_name: Literal["nangate45", "sky130hd", "asap7"]
    time_unit_to_ns: float                      # sky130hd=1.0, asap7=0.001
    area_unit_to_um2: float
    power_unit_to_mw: float
    pdk_root_env: str = "MCP_OPENROAD_PDK_ROOT"
    dont_use_cells: List[str] = Field(default_factory=list)
    tunable_bounds: Dict[str, tuple[float, float]]  # 如 core_utilization: (0.2, 0.85)
```

### 2.3 轨迹、技能与避坑记忆契约（`schemas/memory.py`）

为支撑 `Git Worktree 轨迹落盘 + S6 离线蒸馏 + S2 条件注入` 的闭环自演进机制，`schemas/memory.py` 定义了标准的半马尔可夫轨迹记录模型与带适用条件、置信度分级及避坑标记的 `PatternStrategySkill` 模型。

```python
class SkillConfidence(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    AVOID = "AVOID"                             # 明确标记为高风险/无效的避坑策略


class TrajectoryStep(BaseModel, frozen=True):
    step_index: int
    parent_commit: str
    candidate_commit: Optional[str] = None      # 通过门控提交的哈希；负样本为 None
    state_before: StateId
    state_after: StateId
    action_diff_summary: str = Field(max_length=800)
    diagnostic: DiagnosticPayload
    outcome_label: Literal["POSITIVE_COMMIT", "NEGATIVE_ROLLBACK"]
    cost_usd: float
    applied_skill_ids: List[str] = Field(default_factory=list)


class ApplicabilityCondition(BaseModel, frozen=True):
    bottleneck_metrics: List[str]               # 如 ["wns_ns", "high_fanout", "ERR_EQUIV_VIOLATION"]
    pdk_names: List[str] = Field(default_factory=list)  # 空列表表示跨工艺通用
    min_severity: Optional[float] = None
    required_context_keywords: List[str] = Field(default_factory=list)


class PatternStrategySkill(BaseModel, frozen=True):
    skill_id: str
    pattern_name: str                           # 如 "high_fanout_control" / "deep_decode_logic"
    applicability: ApplicabilityCondition
    strategy_summary: str = Field(max_length=320)
    avoid_reason: Optional[str] = Field(default=None, max_length=240)
    confidence: SkillConfidence
    avoid_flag: bool = False
    empirical_fom_delta_pct: Optional[float] = None
    sec_pass_count: int = 0
    failure_count: int = 0
    origin_pack_id: str
```

---

## 3. Core 控制平面模块功能设计（`goalhammer/core/`）

Core 模块将 `mini-swe-agent` 的极简执行循环封装为可控的状态机引擎，并通过原生 Git Worktree 管理所有演化分支与轨迹落盘。

### 3.1 核心类职责与接口签名

下表梳理了 `core/` 目录下六个核心组件的职责边界与协作关系，确保主循环代码量维持在极简水平，而状态、缓存、记忆注入与安全控制各自内聚。

| 类名 | 所在文件 | 核心职责 | 关键依赖 |
| :--- | :--- | :--- | :--- |
| **`MiniSweKernel`** | `kernel.py` | 维持线性 `messages` 轨迹，调用 LLM 并通过单一 Bash 动作执行修改与评估 | `SandboxRunner`, `PromptAssembler` |
| **`StateMachineOrchestrator`** | `orchestrator.py` | 持有七状态迁移矩阵，驱动 `S2` 技能注入、`S6` 离线蒸馏触发及状态跳转 | `WorktreeManager`, `HardEvaluatorPipeline`, `SkillRegistry`, `OfflineSkillDistiller`, `BudgetLedger` |
| **`WorktreeManager`** | `worktree.py` | 管理隔离 Git Worktree 检出、门控提交、Git Notes 证据写入及负样本日志 | Git CLI（通过 `subprocess`） |
| **`PromptAssembler`** | `prompt_builder.py` | 拼接静态前缀（最大化命中 Prompt Cache）与包含条件技能/避坑提示的动态后缀 | `ProjectPackSpec`, `GoalConfig`, `TechSpec`, `PatternStrategySkill` |
| **`BudgetLedger`** | `ledger.py` | 维护 ARES 耐心计数器、Token 与美元成本账本，执行墙钟与预算熔断 | 无 |
| **`SandboxRunner`** | `sandbox.py` | 以 Rootless Podman 或隔离 Docker 运行命令，剥离凭据环境变量并以 `cvdptool` 执行 | `PathGuard` |

### 3.2 `StateMachineOrchestrator` 与 `WorktreeManager` 核心原型

编排器外层以确定性 Python 循环控制状态迁移，大模型仅在当前状态允许的自由度内生成动作，无法越权决定何时结束或跳过门控；每次 `gated_commit` 与 `record_negative_sample` 同步向 `TrajectoryRecorder` 写入完整状态跃迁记录，并在退出进入 `S6` 时触发离线蒸馏。

```python
class StateMachineOrchestrator:
    def __init__(
        self,
        kernel: "MiniSweKernel",
        evaluator: "HardEvaluatorPipeline",
        worktree: "WorktreeManager",
        pareto: "ParetoRegistry",
        trajectory: "TrajectoryRecorder",
        skill_registry: "SkillRegistry",
        distiller: "OfflineSkillDistiller",
        ledger: "BudgetLedger",
        goal: GoalConfig,
    ) -> None: ...

    def run(self, initial_pack: ProjectPackSpec, pdk: TechSpec) -> List["ParetoEntry"]:
        """主控编排入口：S0 基线建档 -> S1-S5 受控迁移（S2 条件注入）-> S6 落盘并触发离线蒸馏。"""
        ...

    def step_transition(
        self,
        current_state: StateId,
        diag: DiagnosticPayload,
    ) -> StateId:
        """确定性状态迁移函数：严格依据 status_code 与 ledger 计数器返回下一状态。"""
        ...

    def _guard_file_mutations(self, state: StateId, changed_files: List[str]) -> bool:
        """校验当前状态是否允许修改目标文件（例如 S1 禁止修改综合参数，S0 禁止写入）。"""
        ...


class WorktreeManager:
    def checkout_isolated_worktree(self, base_commit: str, branch_name: str) -> str:
        """基于指定帕累托前沿 Commit 检出隔离 Git Worktree，返回工作目录路径。"""
        ...

    def gated_commit(
        self,
        worktree_path: str,
        message: str,
        diag: DiagnosticPayload,
        cost_usd: float,
    ) -> str:
        """仅在通过 Depth 0-2 后执行提交，并将 JSON 诊断与开销写入 Git Notes。"""
        ...

    def record_negative_sample(
        self,
        worktree_path: str,
        reason: str,
        diag: DiagnosticPayload,
    ) -> str:
        """提取 git diff 摘要写入负样本日志，执行 git reset --hard 回滚脏状态并返回 diff 摘要。"""
        ...
```

### 3.3 `PromptAssembler` 与 `BudgetLedger` 关键行为

`PromptAssembler` 通过固定静态前缀（约 91% 输入 Token 可命中 Prompt Cache）维持低成本长程交互；仅在进入 `S2_BOTTLENECK_DIAGNOSE` 且 `SkillRegistry` 命中适用条件时，将精简的推荐策略与 `avoid` 避坑提示挂载至动态后缀，避免常规迭代的上下文污染。

```python
class PromptAssembler:
    def build_static_prefix(
        self, pack: ProjectPackSpec, goal: GoalConfig, pdk: TechSpec
    ) -> List[dict]:
        """构建跨轮次不变的静态消息前缀（Harness 规范、不变量、PDK 约束与基线 RTL）。"""
        ...

    def build_dynamic_suffix(
        self,
        state: StateId,
        git_diff: str,
        diag: DiagnosticPayload,
        pareto_frontier: List["ParetoEntry"],
        injected_skills: List[PatternStrategySkill] = (),
        avoid_warnings: List[PatternStrategySkill] = (),
    ) -> dict:
        """构建状态迁移后的增量后缀：注入最新 diff、<150 tokens 诊断，以及 S2 命中技能/避坑提示。"""
        ...


class BudgetLedger:
    def record_llm_call(self, model: str, input_tokens: int, output_tokens: int, cost_usd: float) -> None:
        """在每次模型调用后立即落盘账本并脱敏 trace.jsonl。"""
        ...

    def update_patience(self, improved: bool) -> Literal["medium", "high"]:
        """若连续未改进次数达到 goal.patience_threshold，升级推理强度为 high；改进则清零。"""
        ...

    def check_circuit_breaker(self) -> Optional[str]:
        """检查是否触及墙钟时间、最大轮次或美元预算上限，返回触发原因或 None。"""
        ...
```

---

## 4. Goal 与硬性 Evaluator 模块功能设计（`goalhammer/evaluators/`）

Evaluator 模块是整个系统的“确定性裁判”，它将原本柔性的 EDA 工具日志与 PDK 物理规则固化为由浅入深的五级门控，并管理帕累托前沿的支配关系判定。任何来自外部记忆库复用的方案均必须无条件重新经过该模块校验，绝不免检。

### 4.1 `HardEvaluatorPipeline` 与多深度门控接口

评估流水线采用严格短路（Short-Circuit）模式：调用方传入目标评估深度 `target_depth`（由状态机决定：`S1` 最高到 Depth 2，`S3` 最高到 Depth 3，`S4` 到 Depth 4），流水线从 Depth 0 顺序执行，任一前置门控失败立即中止后续高开销步骤并打包返回 `DiagnosticPayload`。

```python
from abc import ABC, abstractmethod


class BaseGate(ABC):
    depth: EvalDepth

    @abstractmethod
    def evaluate(
        self,
        worktree_path: str,
        pack: ProjectPackSpec,
        pdk: TechSpec,
        resolved_cfg: "ResolvedIR",
    ) -> "GateResult":
        """执行单级确定性门控校验，禁止抛出未捕获的原始工具日志异常。"""
        ...


class HardEvaluatorPipeline:
    def __init__(
        self,
        gates: Dict[EvalDepth, BaseGate],
        compressor: "LogCompressor",
        pareto: "ParetoRegistry",
    ) -> None: ...

    def run_preflight_mutation_audit(self, pack: ProjectPackSpec) -> float:
        """任务上线前执行 Yosys mutate 审计，返回变异捕获率（要求 >= 0.95）。"""
        ...

    def evaluate(
        self,
        worktree_path: str,
        target_depth: EvalDepth,
        pack: ProjectPackSpec,
        pdk: TechSpec,
        resolved_cfg: "ResolvedIR",
    ) -> DiagnosticPayload:
        """按 Depth 0 -> target_depth 顺序短路执行，统一输出高压缩比诊断载荷。"""
        ...
```

### 4.2 `ParetoRegistry` 与 `LogCompressor` 设计

`ParetoRegistry` 依据 `GoalConfig` 定义的多维向量判定新方案是否更新非支配前沿，并计算综合优值（FoM）与 GateTruth 相对几何均值（$\mathrm{PPA}_{\mathrm{geomean}}$）；`LogCompressor` 则承担将 OpenROAD 万行 C++ 日志压缩至 150 Token 以内的职责。

| 组件类名 | 核心方法签名 | 输入与输出契约 | 工程实现要点 |
| :--- | :--- | :--- | :--- |
| **`ParetoRegistry`** | `evaluate_candidate(metrics: DeltaMetrics) -> ParetoRelation` | 输入归一化后的 PPA 指标，返回 `Dominates` / `Non-dominated` / `Dominated` | 仅接收通过 Depth 0–2 的候选解；同步更新内存前沿与 Git Commit 指针池 |
| **`ParetoRegistry`** | `compute_hypervolume_delta() -> float` | 计算最近 $k$ 轮非支配前沿的超体积增量 | 当增量连续低于阈值时向 `BudgetLedger` 发送收敛信号 |
| **`LogCompressor`** | `compress_sta_and_rtl(raw_log: str, rtl_dir: str) -> List[BottleneckItem]` | 将原始综合/STA 报告转为最多 5 条 `BottleneckItem` | 提取关键路径起止寄存器、逻辑级数并回标至 SystemVerilog 模块与行号 |
| **`LogCompressor`** | `format_under_token_budget(items, max_tokens=150) -> str` | 输出紧凑诊断文本供 `PromptAssembler` 拼接 | 严格截断冗余路径，防止撑爆模型上下文 |

---

## 5. 闭环记忆、离线技能蒸馏与条件注入模块（`goalhammer/memory/`）

本模块解决“探索结束后如何有效沉淀经验，且避免通用自然语言记忆在等成本下零增益或污染上下文”的难题，形成 **“Git 轨迹落盘 → `S6` 组相对离线蒸馏 → `S2` 按适用条件注入与避坑”** 的完整闭环。

### 5.1 `TrajectoryRecorder`：Git Worktree 轨迹落盘

借鉴 HORIZON 将代码仓库历史作为原生经验缓冲区的做法，`TrajectoryRecorder` 在运行期与 `WorktreeManager` 协同，将每一步外层状态跃迁记录为标准化的半马尔可夫轨迹 $\tau_{0:D} = \{(s_t, a_t, r_t, s_{t+1}, y_t)\}_{t=0}^{D-1}$，同时涵盖通过门控的正样本提交与被回滚的负样本尝试，落盘为 `trajectory.jsonl`。

```python
class TrajectoryRecorder:
    def __init__(self, trace_path: str) -> None: ...

    def append_step(self, step: TrajectoryStep) -> None:
        """将单步正样本 Commit 或负样本回滚记录追加写入 trajectory.jsonl（落盘前执行脱敏）。"""
        ...

    def load_episode(self, parent_commit_filter: Optional[str] = None) -> List[TrajectoryStep]:
        """按时间顺序或指定父节点 Commit 分组加载探索轨迹，供 S6 离线蒸馏使用。"""
        ...
```

### 5.2 `OfflineSkillDistiller`：`S6` 退出的组相对技能蒸馏

当任务进入 `S6_CONVERGED_OR_HALT` 并完成最终归档后，`OfflineSkillDistiller` 在后台异步执行。借鉴 Dr. RTL 的**组相对技能学习（Group-Relative Skill Learning）**机制，蒸馏器不孤立看待单次修改，而是将从同一 `parent_commit` 衍生出的多个兄弟分支（包含成功更新前沿的 Commit 与被回滚的负样本）放在一起对比相对 PPA 变化与形式等价性（SEC）结果，提炼出带明确适用条件的技能条目：

* **正向技能晋升**：同一瓶颈模式下连续在多个分支取得正向 FoM 改进且通过 Depth 2 等价性校验的策略，按置信度写入 `HIGH` / `MEDIUM` / `LOW` 等级。
* **避坑清单沉淀（`avoid_flag=True`）**：对于反复触发 `ERR_EQUIV_VIOLATION`、`ERR_FUNC_FAIL` 或在相同约束下导致后端时序/面积显著恶化的变更模式，强制标记为 `AVOID` 并附带 `avoid_reason`，防止后续探索在同一死胡同重复烧钱。

```python
class OfflineSkillDistiller:
    def group_by_parent(self, steps: List[TrajectoryStep]) -> Dict[str, List[TrajectoryStep]]:
        """按 parent_commit 对探索轨迹分组，构建可横向比较的兄弟候选组。"""
        ...

    def distill_from_episode(
        self,
        steps: List[TrajectoryStep],
        pack: ProjectPackSpec,
        pdk: TechSpec,
    ) -> List[PatternStrategySkill]:
        """对比同组正负样本的 delta_metrics 与 SEC 结果，蒸馏正向策略与 avoid 避坑条目。"""
        ...

    def merge_into_registry(
        self,
        new_skills: List[PatternStrategySkill],
        registry: "SkillRegistry",
    ) -> None:
        """按 empirical_fom_delta_pct、sec_pass_count 与 failure_count 动态更新技能库置信度。"""
        ...
```

### 5.3 `SkillRegistry`：`S2` 条件注入与避坑检索

借鉴 ViTAD（基于因果与时序依赖检索）与 GROVE（适用条件 + 预算感知检索）原则，`SkillRegistry` 严禁在常规编码回合无脑灌入历史经验，而仅在 `S2_BOTTLENECK_DIAGNOSE` 阶段接收当前 `DiagnosticPayload.bottleneck_map` 与 `TechSpec` 进行结构化匹配。

```python
class SkillRegistry:
    def __init__(self, store_path: str) -> None: ...

    def query_for_s2(
        self,
        bottlenecks: List[BottleneckItem],
        pdk: TechSpec,
        top_k: int = 2,
        max_avoid: int = 2,
    ) -> tuple[List[PatternStrategySkill], List[PatternStrategySkill]]:
        """
        仅在 S2 阶段按适用条件检索：
        返回 (推荐的高置信度策略列表[:top_k], 命中的 avoid 避坑警告列表[:max_avoid])。
        """
        ...

    def record_runtime_outcome(self, skill_id: str, passed_gate: bool, improved: bool) -> None:
        """在复用后根据真实门控与 PPA 反馈回写命中率，防止过时技能长期滞留 HIGH 置信度。"""
        ...
```

---

## 6. 三正交插件接口与实现规范（`goalhammer/plugins/` 与 `goalhammer/packs/`）

三正交插件层负责将“工具命令差异”、“工艺物理差异”与“芯片靶标边界”完全封装在标准基类之后，使系统可以自由组合不同工具、PDK 与芯片。

### 6.1 EDA Tool Plugins（`plugins/tools/`）

参考 UCB Hammer 的标准 Action 划分与 AutoEDA 的 `{tool, params}` 声明式指令模式，所有工具插件必须继承 `BaseToolPlugin`。底层执行统一通过 `SecurityGuard` 校验，严禁使用 `shell=True`。

```python
class BaseToolPlugin(ABC):
    action_name: Literal["lint", "sim", "formal", "synthesis", "par", "timing", "drc", "lvs"]
    tool_name: str

    @abstractmethod
    def validate_params(self, params: Dict[str, object], pdk: TechSpec) -> None:
        """校验上层传入参数是否在 PDK 合法区间内，非法参数直接抛出 ConfigValidationError。"""
        ...

    @abstractmethod
    def render_script(self, params: Dict[str, object], pdk: TechSpec, work_dir: str) -> str:
        """将结构化参数渲染为确定的 Tcl / Shell / SBY 配置文件路径。"""
        ...

    @abstractmethod
    def execute(self, script_path: str, timeout_sec: int) -> "RawToolResult":
        """通过无特权沙箱运行可执行文件白名单内的命令，支持超时强杀。"""
        ...

    @abstractmethod
    def parse_metrics(self, raw_result: "RawToolResult", pdk: TechSpec) -> Dict[str, object]:
        """解析工具原生输出（如 METRICS2.1 或 Yosys stat）为结构化字典。"""
        ...
```

系统首期内置五个开源工具插件实现：`VerilatorPlugin`（覆盖 `lint` 与 `cocotb` `sim`）、`SymbiYosysPlugin`（覆盖 `sby`/`eqy` `formal`）、`YosysPlugin`（覆盖 `synthesis` 与 ABC 逻辑优化）、`OpenRoadPlugin`（覆盖 `par` 与 OpenSTA `timing`，支持无缝切换为 `McpOpenRoadAdapter`）以及 `KLayoutPlugin`（覆盖 `drc`/`lvs`）。同时，接口兼容接入类似 `hammer-synopsys-plugins` 的商业工具适配器（如 VCS/Verdi）。

### 6.2 PDK Slot（`plugins/pdks/`）

`BasePdkPlugin` 继承 UCB Hammer `HammerTechnology` 的 `TechJSON` 概念，向下管理 `.tech.json` 与 `defaults.yml` 路径，向上提供统一的量纲换算服务 `UnitNormalizer`。

```python
class BasePdkPlugin(ABC):
    @abstractmethod
    def get_tech_spec(self) -> TechSpec:
        """读取并校验 .tech.json 与 defaults.yml，返回强类型 TechSpec。"""
        ...

    @abstractmethod
    def get_library_files(self, corner: str = "typical") -> Dict[str, List[str]]:
        """返回指定工艺角下的 .lib / .lef / .gds 文件列表（过滤 dont_use 单元）。"""
        ...


class UnitNormalizer:
    @staticmethod
    def normalize_timing(value: float, pdk: TechSpec) -> float:
        """将工艺原生时间单位（如 sky130hd 的 ns 或 asap7 的 ps）统一换算为 ns。"""
        return value * pdk.time_unit_to_ns
```

### 6.3 Project Pack 与路径守卫（`packs/`）

`PackLoader` 负责解析芯片靶标的 `pack.yaml` 与 `harness.md`，并将其挂载至隔离工作区；`PathGuard` 则在文件写入工具及容器挂载层面执行硬性路径拦截，确保 Agent 永远无法触碰隐藏的 `cocotb` 验收脚本或修改评估器代码。

```python
class PackLoader:
    def load(self, pack_dir: str) -> ProjectPackSpec:
        """校验五元组完整性（含 harness.md、rtl 清单与隐藏测试入口）并构建 ProjectPackSpec。"""
        ...


class PathGuard:
    def __init__(self, worktree_root: str, writable_whitelist: List[str]) -> None: ...

    def assert_writable(self, target_path: str) -> str:
        """解析绝对路径并防止符号链接/.. 路径穿越；不在白名单内则抛出 SecurityViolationError。"""
        ...
```

---

## 7. Config 与 IR 解析模块功能设计（`goalhammer/configs/`）

Config 模块在底层继承 UCB Hammer `hammer-config` 的四级覆盖与 `_meta` 动作机制，在表层则为 Agent 维护一份受控的增量 `patch.yml` 白名单，实现“底层完备表达、上层极简修改”。

### 7.1 `ConfigResolver` 与四级优先级合并

`ConfigResolver` 按固定优先级从低到高合并 YAML/JSON 配置树，确保项目级与 Agent 补丁可以精准覆盖默认值，同时保留完整的键值变更历史以供审计。

```python
class ConfigResolver:
    PRECEDENCE_ORDER = ("global_defaults", "tool_defaults", "pdk_defaults", "pack_vlsi_inputs", "agent_patch")

    def resolve(
        self,
        global_yml: str,
        tool_yml: str,
        pdk_yml: str,
        pack_yml: str,
        patch_yml: Optional[str] = None,
    ) -> "ResolvedIR":
        """执行 4+1 级配置覆盖与 _meta 动作（append / lazysubst / crossref）解析。"""
        ...

    def dump_key_history(self, resolved: "ResolvedIR", key: str) -> List[dict]:
        """等价于 Hammer --dump-history，返回指定配置键被各层级覆写的完整溯源链。"""
        ...
```

### 7.2 `PatchValidator` 与 `RedoFlowController`

在 `S4_DEEP_BACKEND_VALIDATE` 状态中，Agent 生成的 `patch.yml` 必须先经过 `PatchValidator` 的白名单与 `TechSpec.tunable_bounds` 校验，禁止大模型通过补丁偷偷修改时钟周期目标或禁用验证步骤。通过校验后，`RedoFlowController` 将参数改动映射为类似 Hammer Buildfile 的局部重跑指令（如 `redo-syn`、`redo-par` 与 `--from_step` / `--to_step`），避免浪费时间重跑未受影响的前置流程。

```python
class PatchValidator:
    def validate_patch(
        self,
        patch_data: Dict[str, object],
        allowed_keys: List[str],
        pdk: TechSpec,
    ) -> "PatchConfig":
        """校验 patch.yml 仅修改允许的综合/物理参数且数值处于 TechSpec.tunable_bounds 内。"""
        ...


class RedoFlowController:
    def compute_redo_target(
        self, changed_keys: List[str], current_depth: EvalDepth
    ) -> tuple[str, Optional[str], Optional[str]]:
        """依据变更键计算 Hammer 风格的增量目标（如 redo-syn / redo-par）及 from_step/to_step 范围。"""
        ...
```

---

## 8. CLI 入口、异常体系与测试验证矩阵

### 8.1 统一 CLI 命令行入口（`goalhammer/cli.py`）

为了同时服务人类工程师调试与 `mini-swe-agent` 的单 Bash 调用，系统通过 `ghm` 提供五个正交子命令。所有子命令默认输出简洁 JSON 至标准输出，错误详情写入结构化日志。

| CLI 命令格式 | 目标用户 / 调用方 | 核心功能与底层调度路径 |
| :--- | :--- | :--- |
| **`ghm run --pack <id> --pdk <name> --goal <yml>`** | 工程师 / CI 流水线 | 启动完整的主控编排闭环（`S0`–`S6`），产出帕累托前沿分支、轨迹与账本 |
| **`ghm eval --worktree <dir> --depth <0..4>`** | `MiniSweKernel`（Bash 调用） | 触发 `HardEvaluatorPipeline` 短路评估，打印单行 `DiagnosticPayload` JSON |
| **`ghm audit --pack <id>`** | 基准维护者（Pre-Flight） | 运行 `Yosys mutate` 变异测试审计芯片测试集捕获率，低于 95% 返回非零退出码 |
| **`ghm pareto --worktree <dir> --export <fmt>`** | 工程师 / 复盘分析 | 读取 Git Notes 汇总当前所有非支配前沿 Commit 及其 FoM / PPA 对比表 |
| **`ghm distill --trace <jsonl> --skills <db>`** | 离线演化 / `S6` 后处理 | 触发 `OfflineSkillDistiller` 从 `trajectory.jsonl` 蒸馏更新技能与避坑库 |

### 8.2 分层异常与退出码规范（`goalhammer/exceptions.py`）

系统禁止底层 EDA 工具报错直接以未处理的 Python Traceback 崩毁主循环，所有预期内异常均被映射为确定性退出码与错误类型：

* **`GoalHammerError`（基类）**：所有受控异常的父类。
* **`SecurityViolationError`（退出码 10）**：路径穿越、写入白名单外目录、触发禁止 `shell=True` 或工具不在白名单。
* **`ConfigValidationError`（退出码 11）**：`patch.yml` 修改了受保护键、参数超出 `TechSpec.tunable_bounds` 或 `_meta` 解析失败。
* **`ToolUnavailableError`（退出码 12）**：目标容器或宿主缺少指定 EDA 工具，显式返回 `unavailable` 状态而不假装运行。
* **`BudgetExhaustedError`（退出码 13）**：触发墙钟时间、最大轮次或美元预算上限，通知主控安全转入 `S6_CONVERGED_OR_HALT`。

### 8.3 软件工程测试与验证矩阵

在将 GoalHammer 投入 `tinytinyTPU-co` 与 `prizm-tpu` 实战前，代码仓须通过以下五类自动化测试门控：

| 测试层级 | 测试目录与覆盖范围 | 核心验证断言 | 运行频率 |
| :--- | :--- | :--- | :--- |
| **契约与纯逻辑单测** | `tests/unit/`（`schemas`, `configs`, `pareto`, `orchestrator`） | Pydantic 校验、4 级 IR 覆盖优先级、7 状态迁移全分支覆盖、非支配前沿支配判定 | 每次 Git Commit（秒级） |
| **记忆蒸馏与注入单测** | `tests/unit/test_distiller.py`、`test_skill_registry.py` | 验证同父节点组相对蒸馏能正确区分正向技能与 `AVOID` 避坑条目；断言仅在 `S2` 注入且静态前缀零改动 | 每次 Git Commit |
| **安全与沙箱红线测试** | `tests/security/`（`path_guard`, `sandbox`, `ledger`） | 模拟恶意 RTL 测试脚本尝试读取环境变量 API Key 或写入 `evaluators/`/`skills/`，断言被剥离凭据并拦截 | 每次 Git Commit |
| **日志压缩与量纲单测** | `tests/unit/test_compressor.py`、`test_pdk.py` | 使用真实 OpenROAD/Yosys 样本日志测试 `<150 tokens` 压缩输出；验证 `sky130hd` 与 `asap7` 时间换算一致性 | 每次 Git Commit |
| **端到端闭环集成测试** | `tests/integration/test_tinytinytpu_e2e.py` | 在 Rootless Podman 容器内使用 `tinytinyTPU-co` 跑通 `S0 → S2 → S3 → S1 → S4 → S6 → distill` 全闭环及等成本基线对照 | 每日构建 / PR 合并前 |
