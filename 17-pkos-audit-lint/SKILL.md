---
name: 17-pkos-audit-lint
description: 在 v0 audit 基础上加修正动作：从 MASTER_INDEX.json 读"应然 vs 实然"，自动修复 front matter 缺失/状态机错位/孤岛悬挂等常见 lint 问题；不可修复项入报告+回退到 v0 audit 只读模式。触发语：「lint 一下」「自动修复」「检查状态机一致性」「修一批条目」。
---

# Capability 身份 (v2 契约 C-1)

```yaml
capability_id: "pkos.audit.lint"
required_capability: "none"  # v4.2.1 U3 批B 铺开
version: "1.0.0"
compatible_pkos_schema: ">=2.1.0"
stage: maintenance
stage_subindex: 7b
semantic_goal: "在 v0 audit 基础上加修正动作：自动修 front matter 缺失/状态机错位/孤岛悬挂等常见 lint 问题；不可修项入报告"
NOT_actions: ["click", "type", "scroll", "modify_body", "decide_exit", "polish", "modify_knowledge"]
replaces: []
supersedes: ["20-pkos-audit"]   # v0 audit 仍可用，lint 是其上扩展
```

# 理论层定位

> **audit.lint 是 v2.1 c 线 4 单元之一——v0 audit 的扩展。**
> - v0 audit = 只测量报告（无修改）
> - v2.1 lint = 测量 + 可执行修正
>
> lint 必须基于 MASTER_INDEX.json（v2.1 c 线地基）做"应然 vs 实然"扫描：
> - **应然** = status 状态机 + domain 完整性 + tag 覆盖 + 双向链结构
> - **实然** = 当前 front matter 与实际双链
>
> lint 主动权：
> - 可自动修：front matter 缺失字段、tag 错误、状态机字段错位、status 默认值补全
> - 不可自动修：内容错误、跨域关联推荐、孤岛双向链补全——这些入报告+决策单

# 输入契约 (v2 契约 C-2)

```yaml
inputs:
  - name: target
    type: TargetConstraint
    required: true
    examples:
      - { by_path_pattern: "entries/**" }                  # 全库
      - { by_path_pattern: "entries/<domain>/**" }        # 单域
  - name: options
    type: object
    required: false
    schema:
      mode: "auto-fix | report-only"    # 默认 auto-fix
      rules: ["fm-missing-fields", "status-machine", "tag-coverage", "dangling-backlinks", "orphan-promotion"]
      dry_run: bool                      # 预览模式：不真改
      max_fix_per_run: 100               # 防止爆炸
```

# 输出契约 (v2 契约 C-3)

```yaml
outputs:
  primary:
    type: Artifact
    schema: "17-pkos-audit-lint:1"
    path: "_PKOS/reports/lint/<时间戳>.md"
    shape:
      sections:
        - "## 应然 vs 实然 总览"
        - "## 自动修正（applied/changed entries）"
        - "## 报告项（人工决策）"
        - "## 累计审计（since 上次 lint）"
  secondary:
    - kind: "machine_readable_artifact"
      path: "_PKOS/reports/lint/<时间戳>.json"
  side_effects:
    - "writes _PKOS/reports/lint/<时间戳>.md"
    - "writes _PKOS/reports/lint/<时间戳>.json"
    - "if mode=auto-fix: 修 front matter 字段（不修正文）"
  integrity_policy: "contracts/artifact-integrity-policy.md"
  integrity_enforced:
    gate_1_no_retrograde: true    # 不允许 status 倒退
    gate_2_integrity: true         # 修后 front matter hash 写入前后一致
```

# 失败三态契约 (v2 契约 C-4)

```yaml
failures:
  not_found:
    meaning: "MASTER_INDEX 缺失 / 库未初始化"
    when:
      - "_PKOS/MASTER_INDEX.json 不存在（先跑 maintenance.index）"
      - "_PKOS/config.json 不存在（库未初始化）"
    caller_action: ["continue", "report"]
    evidence: "缺失路径 + 推荐操作"

  ambiguous:
    meaning: "lint 范围不明确"
    when:
      - "rules 多解（哪些规则启用需要确认）"
      - "max_fix_per_run 触顶（需用户决定继续 or 中止）"
    caller_action: ["add_constraint", "ask_user"]
    decision_card: "列启停规则 + 触顶警告"

  unavailable:
    meaning: "lint 故障"
    when:
      - "lint 脚本崩溃（front matter 解析失败）"
      - "auto-fix 失败（无写权限 / 磁盘满）"
      - "MASTER_INDEX.json 格式错"
    caller_action: ["retry_with_backoff", "abort"]
    retry_boundary: "≤3 轮"
    evidence: "traceback + 受影响文件 + 已修/未修数"
```

# 验证契约 (v2 契约 C-5)

```yaml
verification:
  success_predicate:
    - "_PKOS/reports/lint/<时间戳>.md 落盘"
    - "_PKOS/reports/lint/<时间戳>.json 落盘"
    - "自动修正：max_fix_per_run 范围内全改完"
    - "未修正项入报告（人工决策）"
    - "无 status 倒退（除非 force）"
  regression_tests: "tests/capabilities/pkos.audit.lint.test.yaml"
```

# 依赖 (v2 契约 C-6)

```yaml
depends_on_capabilities:
  - "pkos.maintenance.index"            # 必读 MASTER_INDEX.json
  - "pkos.knowledge_service.commit"    # auto-fix 涉及 status 时经由 KS
depends_on_providers: ["filesystem", "front_matter_parser", "atomic_writer"]
replaces: []
supersedes: ["20-pkos-audit"]            # v0 audit 仍可用
```

# Lint 规则集（v0 收敛 + v2.1 新增）

| 规则 | 类型 | 修正动作 | 触发条件 |
|---|---|---|---|
| fm-missing-fields | auto-fix | 补 type/status/domain 缺失字段 | front matter 缺关键字段 |
| fm-default-status | auto-fix | 默认 status=triaged | 新条目无 status |
| status-machine-order | auto-fix | 状态机错位回退（仅在 force=true）| status 不在合法六值中 |
| tag-coverage | auto-fix | 强制至少 1 个 tag | entries 无 tag |
| title-recover | auto-fix | 标题占位/残缺 → 机械恢复（X 帖取正文档时加 `@作者｜` 前缀） | title 为空 / `Post by @xxx` 占位 / 短碎片（`报错`、`参考图：`） |
| domain-normalize | auto-fix | legacy/非法 domain slug → 权威 slug（+ 迁入 ai-usage 时补 `classification-sub-domain`） | domain 在 `contracts/vault-architecture.md §3` 迁移表内 |
| dangling-backlinks | report-only | 列出悬空双链 | wikilink 指向不存在的文件名 |
| orphan-promotion | report-only | 建议补双链候选 | 零入链条目 |
| cross-domain-recommend | report-only | 跨域关联推荐 | 同 tag 但不同 domain |
| status-retrograde-blocked | auto-fix | 拒绝 status 倒退 | 除非 force=true |

# title-recover / domain-normalize（2026-09-17 全库收口新增）

两条规则专治「标题占位/残缺」与「legacy domain slug」，服务同一个目标：让库内 FM 与
`contracts/vault-architecture.md §3` 权威表对齐。**它们与旧 4 类 auto-fix 有两点本质区别**：

1. **逐行外科式改写，不走 `render_fm`**：只替换目标 key 的行，其余字节逐字不动。
   旧通道 `render_fm` 会把块式 YAML 列表（`tags:` + `- a`）压成行内 repr、丢引号——
   批量改 domain/title 时这是静默破坏（09-13 实损 1483 处同源）。
2. **写前备份**：原件落 `_PKOS/_rollback/lint-<ts>/<relpath>`（只增不覆盖）。
   旧 4 类不备份（audit 范式容忍），这两条动的是 586 件 FM，必须有回滚点。

**同一文件多规则合并成一次写**：两条规则都基于同一份原文改写，各写各的会让后写者
用陈旧文本回滚前者的改动（自测已抓到 title 被 domain 覆盖）。因此 `lint()` 先收集本文件
所有 `set`，合并成一次 `patch_fm_keys` 写入。

**title-recover 回退链**（候选须过 `_usable_title`：≥6 字、非占位、非 YAML 键值行、不含链接、与原值不同）：

| 原 title 形态 | 回退顺序 |
|---|---|
| `Post by @xxx` 占位 | `description` 首句 → 正文 H1 → 正文首行（后两档加 `@作者｜` 前缀） |
| 空 / 短碎片 | 文件名（剥 `_hash`/编号前缀，须含中日韩字符且非管线生成名）→ `description` 首句 → 正文 H1 → 正文首行 |

**只报不修（needs-manual）**：四级回退全不可用、双层 front matter（body 又起一段 FM，属 §6 结构病）、空壳件。

**domain-normalize 取值**：迁移表在 `lint.py` 的 `DOMAIN_MIGRATE`，真相源是
`contracts/vault-architecture.md §3`——**改表必须同步改代码**，反之亦然。

**执行纪律（D-6 只读红线）**：`--mode auto-fix` 前必须先跑 `report-only` 出件数与样例给用户确认；
确认后带 `--rules title-recover,domain-normalize --max-fix <够用值>` 显式指定规则执行
（**不要跑全规则**：默认 `--rules` 含 `fm-missing-fields`，会对无 FM 的件补字段，副作用面变大）。

```bash
# 1) 报告（零写入）
python 17-pkos-audit-lint/scripts/lint.py --vault "<库根>" --mode report-only \
  --rules title-recover,domain-normalize --out _PKOS/reports/lint
# 2) 用户确认后执行
python 17-pkos-audit-lint/scripts/lint.py --vault "<库根>" --mode auto-fix \
  --rules title-recover,domain-normalize --max-fix 2000 --out _PKOS/reports/lint
```

回归桩：`17-pkos-audit-lint/tests/test_lint_rules.py`（26 用例：检出/零误伤/块式 tags 保留/
非目标行逐字节不变/备份=原件/双层 FM 只报不修/幂等/尾冒号标题幂等/未知规则 fail-loud）。

## 首跑落地记录（2026-09-17：586 处 / 541 件 / 10 件 needs-manual）

**幂等坑（必读）**：标题回退链「截断到 40 字」必须发生在去尾标点**之后**，且截断后要**再洗一次尾标点**。
首跑后复跑仍 applied=1，根因是 40 字截断点正好落在全角冒号 `：` 上，产出以 `：` 结尾的标题，而规则入口的
`ok` 判据又把「尾冒号」判为不合格 → 无限重触发。修法双保险：`_first_sentence` 截断后再 `strip` 尾标点 +
`_usable_title` 显式拒绝尾冒号候选。**截断与清洗的先后顺序本身就是幂等性的一部分**（回归用例第 26 条专测该形态）。

**改完必须跑七步验证桩**（非目标行逐字节不变 / 正文 md5 不变 / 被改 key ⊆ 白名单 / validate_entry 逐件对比
备份的 error·warning 计数 / 幂等复跑 applied=0 / 索引重建看 legacy slug 清零 / audit --prev 不恶化）。
桩是任务级产物，不在套件内，落调试目录 `cn_debug/<日期>_lint-title-domain-apply/verify_apply.py`。

**两条判定口径**：
1. 「改动处数」≠「件数」——45 件既改 title 又改 domain（586 处对 541 件），两个数必须分开报。
2. `validate_entry` 的 `rc=1` **不等于**本次改动引入 error（存量 error 会一直让 rc=1）。必须拿**备份件跑同一套校验做差**，
   要求 (error, warning) 计数不得增加，而不是只看 rc。

**豁免区会静默跳过**：`_PKOS/exempt-zones.json` 登记的目录（如 `04-工作流与Skills`）lint 根本不扫，
里面的 legacy slug 不会出现在报告里——收口前先读该文件，别把「没报」当成「没有」。

# 与 v0 audit 的关系

- v0 audit = 只读测量+基线对比报告
- v2.1 lint = v0 audit 扩展（auto-fix 层）
- 用户用 "体检" → v0 audit；用 "lint 修复" → v2.1 lint
- 两者报告同源（都用 MASTER_INDEX.json）

# 工序

1. 读 _PKOS/MASTER_INDEX.json → 应然集
2. 扫描目标范围 → 实然集
3. 逐规则跑 lint：
   - 可 auto-fix 规则：执行（受 max_fix_per_run 限）+ 写报告
   - 不可 auto-fix 规则：仅入报告
4. 写 _PKOS/reports/lint/<时间戳>.md + .json
5. 累计审计：since 上次 lint 的 diff（哪些修了、哪些新增）

# 与 v0 兼容性

- **v0 入口保留**：触发语 "体检一下" → v0 audit；触发语 "lint 修复" → v2.1 lint
- **mode=report-only 时行为等同 v0 audit**（不破坏 v0）
- **v0 audit 仍可独立调用**（不强制 lint 依赖它）

# 已知遗留

- 跨域关联推荐（cross-domain-recommend）需要 LLM 调用——按 provider-policy 走（hy3→m21→self-degrade）
- auto-fix 涉及 status 字段必须经由 knowledge_service.commit（B1 gate_1 不回退生效）
- 主线 B lint 规则 4 项（fm-missing / status-machine / tag-coverage / status-retrograde-blocked）首批上线；其余 4 项（dangling/orphan/cross-domain）v2.1.1 收口

# 与其他契约的关系

- 引用 `contracts/artifact-integrity-policy.md`：auto-fix 涉及 front matter 修改时门 1+门 2 生效
- 引用 `contracts/provider-policy.md`：跨域关联推荐走回退链
- 引用 `pkos.maintenance.index`：必读 MASTER_INDEX.json
- 引用 `pkos.knowledge_service.commit`：auto-fix 涉及 status 字段经由 KS（atomic write + rollback token）
