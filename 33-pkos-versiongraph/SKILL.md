---
name: 33-pkos-versiongraph
description: 版本×代码图维护编排：套件小版本推进时重建 code-review-graph 代码图与架构 wiki，让 agent 用图导航代替全文读、省 token。触发语：「版本发布了重建图」「更新 codegraph」「跑版本图维护」「图过期了」「重建架构 wiki」。版本段语义 a.n.b：a=大版本(架构) · n=小版本(功能) · b=分支更新号(修补)，n 段变化强制重建。不改 SKILL.md 文本（归 23-skillopt）、不做 vault 体检（归 20-audit）。
version: 1.0.0
---

# Capability 身份 (v2 契约 C-1)

```yaml
capability_id: "pkos.versiongraph.maintain"
version: "1.0.0"
compatible_pkos_schema: ">=2.0.0"
stage: governance
semantic_goal: "套件版本推进时的代码智能产物重建：读 registry.pkos_semver 判定版本段变化（a/n/b），按触发门重建 code-review-graph 代码图与架构 wiki，写版本谱系账本；让 agent 后续用图导航（architecture/communities/flows/query）代替全文读，节约 token。"
required_capability: "none"   # 纯代码编排，无 LLM 需求
NOT_actions: ["write_vault", "modify_skill_text", "bump_version", "delete_graph"]
replaces: []
depends_on_providers: ["filesystem"]
depends_on_contracts:
  - "contracts/structure-audit.md"
```

# 职责

- `scripts/versiongraph.py`：唯一入口，三子命令
  - `check`（默认只读）：读 `pipeline/registry.json` 的 `pkos_semver` → 解析 a.n.b → 对比谱系末条 + 源码/图/wiki 三方差 → 输出判定与理由
  - `apply`：五步编排 —— ①版本门判定 ②重建代码图（`crg build`/`update`）③重建社区 wiki（`crg wiki --force`）④生成架构快照（`crg architecture`）⑤追加版本谱系
  - `history`：读版本谱系账本
- **产物分层（自动 vs 手工，勿混淆）**：

| 产物 | 谁生成 | 位置 |
|---|---|---|
| `graph.db` 代码图 | 自动（apply ②） | `.code-review-graph/` |
| 社区 wiki（49 页 + index） | 自动（apply ③） | `.code-review-graph/wiki/*.md` |
| 架构快照（机器可读概览） | 自动（apply ④） | `_ops/versiongraph/architecture-<semver>.md` |
| 版本谱系账本 | 自动（apply ⑤） | `_ops/versiongraph/ledger.jsonl` |
| **`00-ARCHITECTURE-REPORT.md` 手工解读版** | **人工**（社区→目录映射 + 结论） | `.code-review-graph/wiki/` |

- `apply` 会比对手工解读版 mtime 与 `graph.db`，落后则打印 ⚠ 提醒人工更新其「图谱版本」字段——**不自动改写**（该文件含人工映射内容，`crg wiki` 也不会重建它）。

# 版本段语义与触发门（2026-09-17 用户定义）

`a.n.b` 三段含义：

| 段 | 含义 | 触发动作 |
|---|---|---|
| a | 大版本（架构级） | **强制全量重建**（`build` 全解析） |
| n | 小版本（功能级） | **强制重建**（图 + wiki） |
| b | 分支更新号（修补级） | 仅在产物过期时重建（源码 mtime > 图/wiki mtime） |

版本未变但源码比产物新 → 判 `stale`，同样需要维护。谱系为空 → 判 `first`。

# 分工边界（2026-09-17 准入扫描，防职责糅杂）

| 相邻单元 | 边界 |
|---|---|
| `scripts/doctor.py` 第 6 节 | doctor 在**体检时顺手 build 图**（只图、**从不生成 wiki**、随时可跑）；本单元在**版本推进时做完整重建**（图 + wiki + 谱系）。doctor 是诊断，本单元是编排。 |
| `23-pkos-skillopt` | skillopt 改 **SKILL.md 文本语义**（rollout→改写→验证门）；本单元只重建图/wiki，**绝不改文本**。 |
| `scripts/version_sync.py` | **上下位复用**：本单元 `apply` 时调用它做版本投影一致性检查，不重实现投影逻辑。 |
| `20-pkos-audit` / `17-pkos-audit-lint` | 审计 **vault 内容**；本单元管**套件代码面**产物新鲜度。对象不同。 |
| `19-pkos-timeline` | timeline 是**知识库**演化时间线（vault 条目）；本单元的谱系是**套件代码**版本演化。 |
| `21-pkos-meta` | meta 管心跳/遥测/门禁（数据面巡检）；本单元管版本产物重建（发布面编排）。 |

# 用法

```bash
cd "<PKOS_SKILL_ROOT>"

# 只读诊断：现在需不需要重建
python 33-pkos-versiongraph/scripts/versiongraph.py check

# 执行维护（版本门不通过会 SKIP，--force 强制）
python 33-pkos-versiongraph/scripts/versiongraph.py apply
python 33-pkos-versiongraph/scripts/versiongraph.py apply --force --full

# 看谱系
python 33-pkos-versiongraph/scripts/versiongraph.py history
```

前置：`pipx install code-review-graph`（CLI 不在 PATH 时脚本自动回退 `~/.local/bin`）。

# 维护纪律

- **改套件 → 提版本 → 跑本单元**：版本号（`pipeline/registry.json` 的 `pkos_semver`）推进后必须跑一次 `apply`，否则 agent 读到的图/wiki 与代码不一致，导航会指向不存在的结构。
- **`registry.json` 的 `changelog` 是倒序（最新在前）**：新增条目必须 `changelog.insert(0, entry)`，**不是 `append`**（09-17 首建时踩坑：append 到末尾会被埋进历史）。`units` 数组则是正序追加。
- **改 registry 必须保行尾**：该文件是 CRLF、indent=2、无 BOM、末尾无换行。`json.dumps(indent=2)` 往返无损（已实测），但写回要 `.replace("\n", "\r\n")`，否则 sync_to_main 报内容漂移。
- **图数据不跨机同步**：主库回写 robocopy 须 `/XD .code-review-graph`（doctor.py 同款纪律）。
- **wiki 是省 token 的主载体**：`check` 只报图新鲜度不够——**wiki 长期不重建是本单元存在的首要理由**（2026-09-17 首诊：图落后 2 天、wiki 落后 13 天）。
- **首建实测基线（5.6.0）**：图 1938 节点 / 27190 边 / 306 文件，wiki 49 页，全量 build + wiki 共 15.1s（套件根非 git 仓库 → 恒走全量 `build`，`update` 依赖 git diff 不可用）。

> 详见 [unit-map](../references/unit-map.md)。
