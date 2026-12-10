---
name: "pkos.gzh.reconcile"
description: 公众号五源对账枢纽：把「成稿目录 / 00-文章索引 / 发表顺序总表 / 已发表账本 / 线上草稿箱实测」五方交叉，产出差异单并按类给出唯一修正动作，--apply 直接回写两本账（自动备份）。差异分六类：D1 已发表但账本未标 / D2 在草稿箱但账本未标 / D3 幽灵稿（账本标草稿箱·线上已无）/ D4 成稿未上线 / D5 孤品（线上有·本地无）/ D6 索引节标题篇数漂移 / D7 索引缺行。**是门不是报告**：对账未跑或有未解决差异时 15-pkos-gzhpublish 拒收。触发语：「对账」「账本漂移」「文案和草稿箱对不上」「reconcile」「盘点线上状态」。
required_capability: "none"
version: "1.0.1"
---

# Capability 身份 (v2 契约 C-1)

```yaml
capability_id: "pkos.gzh.reconcile"
version: "1.0.1"
compatible_pkos_schema: ">=4.5.0"
stage: verify                     # 验证层，但在 15 发表「之后」——post-publish 对账
semantic_goal: "五源交叉对账 → 差异单 + 逐类修正动作 → 账本与线上状态归零漂移"
NOT_actions: ["write_article", "render_html", "upload_draft", "publish", "delete_online_draft", "judge_quality"]
```

# 理论层定位

> **它是裁定者，不是执行者。** 15-pkos-gzhpublish 负责把成稿推上线（upload→回读→验证），本单元负责在事后核对「账本说的」与「线上真实」是否一致，并消除不一致。**两者分离的理由与 13/30 改评分离同源**：让执行者兼任审计者，等于自己验自己。
>
> **为什么必须是独立单元而不是 15 里的一段流程**：原先对账逻辑写成 15 SKILL.md 里的一段散文 + `_ops/gzh/_tools/` 下若干脚本，没有单一权威对账器——结果是 2026-09-20 实测漏出 25 处漂移（15 处已发表仍标草稿箱、5 处幽灵稿、3 处待上线、1 处索引缺行、1 处篇数漂移）。散落的规则无法机械执行，也就无法当门用。

# 五源

| 源 | 路径 | 角色 |
|---|---|---|
| ① 成稿目录 | `workspace/gzh/<母题>/<编号>-<短题>/文案.md` | 实然：本地到底写了哪些 |
| ② 00-文章索引.md | `workspace/gzh/00-文章索引.md` | 应然（人读）：按母题分节的清单 |
| ③ 发表顺序总表.md | `workspace/gzh/发表顺序总表.md` | 应然（权威）：发表顺序 + 状态 |
| ④ 已发表账本 | `_ops/gzh/_tools/published_state.json` | 实然（终点态）：线上已发表的编码/标题 |
| ⑤ 线上草稿箱 | 微信 API 实拉（`--fetch`）或快照 JSON（`--offline`） | 实然（线上）：草稿箱里真实有什么 |

> **口径**：③ 是状态权威（它错就全错），①②只作行存在性与格式校验；④⑤是线上真相。**线上真相 > 账本自述**。

# 政策指针（单一真相）

**差异分类 / 逐类修正动作 / 状态词汇表 / 门禁规则 / 幂等要求 SSOT = [contracts/gzh-reconcile-policy.md](../contracts/gzh-reconcile-policy.md)（gzh-reconcile-policy:1）。本 SKILL.md 不复制标准，只描述流程。** 权威实现 = 本单元 `scripts/gzh_reconcile.py`（与契约 §1/§2 常量同步，漂移以契约为准修代码）。

一句话版：**D1** 已发表但账本未标 ｜ **D2** 在草稿箱但账本未标 ｜ **D3** 幽灵稿（账本标草稿箱·线上已无）｜ **D4** 成稿未上线（正常态）｜ **D5** 孤品 ｜ **D6** 索引节篇数漂移 ｜ **D7** 索引缺行 ｜ **D8** 总表缺行 ｜ **DX** 状态词不可识别。

**D3 是用户痛点本体**：「文案写出来了、账本说在草稿箱、但草稿箱里其实没有」——这类幽灵稿会让人以为稿子安全躺着，实际早已丢失或未导入。

# 输入/输出契约

## 输入

| 项 | 说明 |
|---|---|
| 五源 | 见上表；`--offline <json>` 读草稿箱快照，`--fetch`（默认）走微信 API 实拉 |
| 草稿箱快照格式 | `{"titles": [...]}` ／ `{"drafts": [...]}` ／ `["标题", ...]` 皆可 |

## 输出

| 项 | 说明 |
|---|---|
| 差异单 | `--json <path>` 落 JSON（schema 见下）；stdout 出 Markdown 报告 |
| 回写 | `--apply` 回写两本账；写前自动备份为 `backup_<名>_<stamp>.md`（同目录） |
| 退出码 | `0` 无差异或仅有 info 类；`1` 存在 error/warn 未解决差异（**供 15 当门用**） |

## diff JSON schema

```json
{
  "schema": "pkos-gzh-reconcile:1",
  "generated_at": "<ISO8601>",
  "sources": {"articles": 106, "order": 106, "index": 106, "published": 67, "drafts": 32},
  "counts": {"D1": 15, "D2": 0, "D3": 5, "D4": 3, "D5": 0, "D6": 1, "D7": 1, "DX": 0},
  "auto_fixable": 22,
  "manual": 3,
  "diffs": [
    {"class": "D1", "code": "02-04-07", "title": "...", "rel": "...",
     "ledger": "draft", "order_line": 36, "index_line": 88,
     "sev": "error", "auto": true, "note": "...", "fix": "..."}
  ]
}
```

# CLI 用法

```bash
# 对账（实拉线上草稿箱）——只读，不改任何文件
python scripts/gzh_reconcile.py --check

# 对账（离线快照，避免重复打 API）
python scripts/gzh_reconcile.py --check --offline drafts_snapshot.json --json diff.json

# 解决差异（回写两本账，自动备份）
python scripts/gzh_reconcile.py --apply --offline drafts_snapshot.json

# 自测（夹具覆盖 D1–D7 + 回写结构守恒 + 幂等）
python scripts/gzh_reconcile.py --selftest
```

# 门禁（这是本单元存在的意义）

```yaml
gate: 15-pkos-gzhpublish 拒收条件
  - 本次导入前未跑过 --check（无新鲜差异单）
  - 差异单里存在 error 类（D1/D3）未解决
  - 导入完成后必须再跑一次 --apply，使差异归零
workflow: 导入前 --check → 有 error 先 --apply → 导入 → 导入后 --check 复验 → --apply 归零
```

**幂等性**：`--apply` 后再 `--check` 必须只剩 D4（成稿未上线是正常态）——这是本单元的验收硬指标（SC-4）。

# 失败三态

| 态 | 条件 | 处置 |
|---|---|---|
| not_found | 两本账或成稿目录不存在 | exit 2，提示先跑 00-pkos-init / 13-wenzhang |
| unavailable | 微信 token 取不到 / `list_drafts` 失败 | exit 3，**不落半成品差异单**；可改用 `--offline` 快照 |
| ambiguous | 账本状态词无法识别（DX） | 照常出差异单，标 `auto:false`，不擅自改 |

# 边界（与相邻单元分工）

| 单元 | 分工 |
|---|---|
| 15-pkos-gzhpublish | **执行者**：上传草稿箱、回读验证。不持有对账规则；导入前后调用本单元当门 |
| 13-pkos-wenzhang | **生产者**：出稿。本单元只读它的产物目录，不碰成稿内容 |
| 30-pkos-scorecard | 判「写得好不好」（质量门）；本单元判「账实符不符」（对账门）。同属验证层，对象正交 |
| `audit_drafts_snapshot.py` | 只做草稿箱单源巡检（本单元的源⑤读取器可复用它） |

# 验收

- SC-1: `--selftest` 全绿（D1–D7 各一算例 + 回写结构守恒 + 一致态零误报）
- SC-2: `--apply` 后两本账**除目标单元格/目标行外字节不变**（结构守恒，含多前导管行与粗体行）
- SC-3: 回写是**幂等**的——重复 `--apply` 不产生第二次改动
- SC-4: 对账后 `--check` 只剩 D4（可自动修正归零）
- SC-5: 索引补行保留总表原日期，且插行后节标题篇数自动重算
- SC-6: 线上两处皆无时不得误判为已发表（D3 优先于 D1 的判据：以已发表账本为准）

# 已知坑（写代码时踩过的）

- **索引行前导管数不定**：存在 `| code |`、`||| code |`、`|||| **code** |` 三种写法。改写单元格必须按**该行实际前导管数**动态算偏移，用固定偏移会把状态词写进标题列。
- **粗体标记在单元格中间**：`✅ **已写 (日期)**`——`strip("*")` 只剥两端，必须 `replace("**","")` 才能归一。
- **总表路径列分隔符不统一**：老行用 `\`，新行用 `\\`——补行前必须折叠成单个 `/`。
- **日期后缀会让状态词查表 miss**：`f"{ST}({date})"` 不等于 `ST`，用状态词反查差异类必 miss，必须按差异类直接取词。

# 变更记录

- **1.0.1（09-20 接线）**：新增机器接口 `--check --json -`（JSON 走 stdout、不混 Markdown），供导入门禁 `gzh_gate.py` 解析；自测新增该接口的回归断言（含「不得混入 Markdown」「必须有 diffs/total 键」「退出码须为 0/1」三条）。
- **1.0.0（09-20 用户裁定）**：从 15-pkos-gzhpublish 的「对账硬门」独立成单元——**改评分离**（15 是执行者，对账是裁定者，并进来就是自己验自己）。五源交叉（成稿目录/发表顺序总表/00-文章索引/已发表账本/线上草稿箱实测），九类差异 D1–D8 + DX 各配唯一修正动作；`--check` 是门、`--apply` 幂等回写（写前自动备份）。标准 SSOT = `contracts/gzh-reconcile-policy.md`。
