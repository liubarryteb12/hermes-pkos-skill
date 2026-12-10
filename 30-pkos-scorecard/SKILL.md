---
name: "pkos.scorecard.judge"
description: 文章/文案质量加权评分门（Quality Gate）：接收出口层成稿（当前仅 13-wenzhang 文章），双通道判定——机械项脚本跑（字数/占位符/错别字）+ LLM 逐项锚点评分（六维 A–F，各带权重/及格线/红旗封顶）——权威聚合出总分与四级判定（及格/中等/良好/优秀），verdict=PASS 才放行去 15-publish。评分标准 SSOT 在 contracts/scorecard-policy.md，本单元只放指针。**v1.1.0（09-20 三层审核机制）**：放行门槛升为「良好」档（总分 ≥75 = `pass_total`），及格/中等一律 REVISION；新增 **E2 阅读成本** 封顶因子（信息密度/套话段占比，不达标 → E 封顶 6 → 因 E 是命门直接 REJECT）。触发语：「给这篇打分」「质量门跑一下」「这稿过不过关」「scorecard」「终审」。
required_capability: "llm_chat{reasoning:high,context:large}"
version: "1.1.1"
---

# Capability 身份 (v2 契约 C-1)

```yaml
capability_id: "pkos.scorecard.judge"
version: "1.1.1"
compatible_pkos_schema: ">=4.5.0"
stage: verify                     # 验证层，与 weak_check 同层（出口后、发表前）
semantic_goal: "出口成稿六维加权评分门：双通道判定 → 总分/等级/verdict → PASS 才可发表"
NOT_actions: ["write_article", "polish", "publish", "modify_score_policy", "decide_exit", "invent_evidence"]
```

# 政策指针（单一真相）

**评分标准（维度/权重/及格线/红旗/等级映射/判定顺序/校准纪律）SSOT = [contracts/scorecard-policy.md](../contracts/scorecard-policy.md)（scorecard-policy:2）。本 SKILL.md 不复制标准，只描述流程。** 权威计算 = 本单元 `scripts/scorecard_calc.py`（与契约 §4 常量同步，漂移以契约为准修代码）。

# 理论层定位

> scorecard 是**内容质量门**，对标 07-pkos-weak-check 的**事实弱审核门**——两者同属验证层但职责正交：weak_check 管「说得真不真」（DerivedDraft vs FactCore），scorecard 管「写得好不好」（六维锚点评分）。位置在出口层（13/12/14）之后、发表枢纽（15）之前。**改评分离**（2026-09-06 用户裁定）：生产者（13）不持有评分标准，判分者（本单元）不改正文。

> **三层审核定位（09-20 用户裁定）**：本单元是三层审核的**终审**层。全链：**初审**＝13-wenzhang 出初稿 → **复审**＝`article_tools.py lint`（字数/结构/承接/信息密度，机械门，FAIL=0）→ **终审**＝本单元（**立意** / **吸引力** / **阅读成本** 三维 + 深度优化回环，**≥良好**才成稿）。三层各有其门、职责不重叠：复审管「合不合规」，终审管「好不好」。

# 输入/输出契约

## 输入

| 项 | 说明 |
|---|---|
| 成稿路径 | `<OUTPUT_ROOT>/pkos-exports/article/<route-id>-article/<route-id>-article.md`（产物终落 workspace——2026-09-06 用户裁定，套件 _Export 仅中转；当前唯一消费方 13-wenzhang） |
| 可选：qc-report | `<route-id>-qc-report.json`（13 的 lint 报告，机械通道直接复用其占位符/错别字计数，缺省自测） |

## 输出

| 项 | 说明 |
|---|---|
| 评分卡 | `<route-id>-article/<route-id>-scorecard.json`（schema 见下） |
| 等级 | 及格 / 中等 / 良好 / 优秀 / 不及格 |
| verdict | PASS（放行发表）｜ REVISION（退回改稿，附 revision_hint）｜ REJECT（退回重写） |
| telemetry | `scorecard.pass / scorecard.revision / scorecard.reject` → `_PKOS/execution/telemetry.jsonl`（单写者） |

## scorecard.json schema

```json
{
  "route_id": "RT-YYYYMMDD-NNN",
  "schema": "pkos-scorecard:1",
  "item_scores": {
    "A": {"score": 7, "evidence": "verbatim 引用+位置", "pass_line": 6, "ok": true},
    "B": {"score": 8, "evidence": "...", "pass_line": 6, "ok": true},
    "C": {"score": 6, "evidence": "...", "pass_line": 5, "ok": true},
    "D": {"score": 6, "evidence": "...", "pass_line": 5, "ok": true},
    "E": {"score": 9, "evidence": "...", "pass_line": 8, "ok": true},
    "F": {"score": 5, "evidence": "...", "pass_line": 4, "ok": true}
  },
  "mechanical": {"words": 1850, "placeholders": 0, "typos": 1},
  "total": 79.5,
  "grade": "良好",
  "verdict": "PASS",
  "pass_total": 75,
  "keystone_fail": [],
  "capped_by": [],
  "revision_hint": "",
  "policy_version": "scorecard-policy:2",
  "generated_at": "<ISO8601>"
}
```

# 判定流程（顺序固定）

1. **机械通道**（`scorecard_calc.py --mechanical <article.md>`）：字数/段落节奏 → 喂 B/C；占位符（【待补】/TODO/占位框）>0 → E 强制 ≤4；错别字密度 → 喂 D。**v1.1.0 追加**：**E2 阅读成本**机械面——`filler_ratio`（套话/复读段占比）>0.20，或 `--qc` 传入的 lint 报告里 D2（段均密度）/D5（节内同构）未过 → E 封顶 6。
2. **LLM 逐项评分**（按契约 §2 锚点+红旗）：一次一项，每分必附 verbatim 引用+位置，无引用作废；写明「为何不是相邻档」（防趋中）。
3. **聚合判定**（`scorecard_calc.py --judge scorecard.json`，权威）：先命门（B/E 未过线→REJECT）→ 再单项封顶（任一维未过线→最高「及格」+REVISION）→ 最后总分档：**≥75（`pass_total`，良好档下沿）才 PASS**，55–74 → REVISION，<55 → REJECT。优秀（≥85）不设额外门槛，与良好同门放行。
4. **流转**：PASS → 15-pkos-gzhpublish；REVISION → 进优化回环（见下）；REJECT → 退 13 重写。

# 优化回环（打分→修改→再打分，2026-09-06 用户裁定）

REVISION 稿按 `contracts/scorecard-policy.md` §8 工序单执行（承接缝合 > 去AI味/去高深腔 > 价值补实 > 钩子重锻 > 收尾给出口 > 结构去重），最多 2 轮，每轮完成 → 本单元再打分（走完整判定流程，阈值不放宽）→ 新卡覆盖旧卡并记录 loop 历史 → PASS 放行 / 2 轮不过退 13 重写。**本单元只出工序单+复判，永不亲手改稿**（改评分离）；修改由 13 按 30 的工序单执行。

# CLI 用法

```bash
# 机械通道（占位符/字数/段落统计；QC 报告存在时复用）
python scripts/scorecard_calc.py --mechanical "<route-id>-article.md" [--qc "<route-id>-qc-report.json"]

# 终审卡片骨架（裁判填写 score+evidence 前先起骨架；空骨架必被 --judge 判 ambiguous）
python scripts/scorecard_calc.py --template <文章编码> [--out <路径>] [--force]

# 聚合判定（LLM 填好 item_scores 后）
python scripts/scorecard_calc.py --judge "<route-id>-scorecard.json"

# 自测
python scripts/scorecard_calc.py --selftest
```

## 终审卡片路径约定（导入门禁按此查找）

```
<工作区>/article-quality-scoring/scorecards/<文章编码>-scorecard.json   ← 首选
<文章目录>/scorecard.json                                              ← 备选
```

- 目录可用 env `PKOS_SCORECARD_DIR` 覆盖；默认走 `pkos_paths.get_output_root()/article-quality-scoring/scorecards`。
- **按文章编码命名**（如 `07-10-01-scorecard.json`）。历史卡片按主题名命名（`闲鱼卖服务-scorecard.json`），不含编码字段，门禁无法按编码归属——新稿一律用编码名。
- `--judge` 会**就地改写**卡片（写入聚合结果与 verdict），退出码 `0=PASS / 4=REVISION / 5=REJECT / 3=ambiguous（未填全，不聚合）`。

# 失败三态

| 态 | 条件 | 处置 |
|---|---|---|
| not_found | 成稿文件不存在 | exit 2，提示先跑 13-wenzhang |
| ambiguous | LLM 打分缺 evidence 引用 / 分数越界 [0,10] | 该项作废重评，不聚合 |
| unavailable | LLM 渠道不可用 | 只出机械通道结果 + manifest 标 degraded，不出等级不判 verdict |

# 边界（与相邻单元分工）

| 单元 | 分工 |
|---|---|
| 13-pkos-wenzhang | 生产成稿+自己的 lint（C1–C3 承接契约等）；**不持有评分标准**，产出后交本单元判定 |
| 07-pkos-weak-check | 事实弱审核（真不真），与质量门（好不好）正交互补，同在验证层 |
| 15-pkos-gzhpublish | 只收 verdict=PASS 的成稿；REVISION/REJECT 一律拒收退回 |
| 28-pkos-topic | 选题阶段五维评分（选什么题），与本单元成稿质量评分（写得如何）不同对象不同时机 |

# 验收

- SC-1: `--selftest` 全绿（§6 五算例 + schema 校验）
- SC-2: 命门未过线 → REJECT，与总分无关
- SC-3: 单维未过线 → 封顶「及格」+ REVISION
- SC-4: 评分卡缺 evidence → ambiguous，不聚合
- SC-5: 等级映射与契约 §4 bands 一致
- SC-6(v1.1.0): E2 不达标（套话占比 >0.20 或 lint D2/D5 未过）→ E 封顶 6 → 因 E 是命门 → REJECT
- SC-7(v1.1.0): 总分 55–74 一律 REVISION，仅 ≥75 PASS
- SC-8(v1.1.0): 卡片 `score` 必须是**生效分**（含机械封顶），原始分落 `raw_score`——禁出现 score 高但 ok=False 的自相矛盾卡
- SC-9(v1.1.1): `--template` 产出的骨架必须被 `--judge` 判 **ambiguous（exit 3）**——空卡片混不过导入门禁

# 变更记录

- **1.1.1（09-20 接线）**：新增 `--template <编码>` 生成终审卡片骨架（默认落 `<工作区>/article-quality-scoring/scorecards/<编码>-scorecard.json`；`PKOS_SCORECARD_DIR` / `--out` 可覆盖，`--force` 覆盖已存在卡片），把「终审卡片产出」从口头约定变成机械步骤；修 `aggregate` 对 `score: null` 直接抛 TypeError 的口子（改判 ambiguous 拒聚合）——空骨架卡片无法混过导入门禁。自测新增 template→judge 接线回归（SC-9）。
- **1.1.0（09-20 用户裁定）**：三层审核定位（初审 13 / 复审 lint / 终审本单元）；放行门槛 55→**75（良好档）**；新增 **E2 阅读成本封顶因子**（套话/复读段占比 >0.20 或 lint D2/D5 未过 → E 封顶 6 → 因 E 是命门直接 REJECT）；A 维第一测量面=**立意**（无独到立意 A ≤5）、B 维硬判据=**前三段必须显式给出「继续读的理由」**；卡片 `score` 输出生效分、原始分落 `raw_score`。契约升 `scorecard-policy:3`。
