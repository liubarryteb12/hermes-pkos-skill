---
name: 13-pkos-wenzhang-skill
description: 公众号文章出口（exit=article）：消费 RT-* 路由单 + POL-* 素材，先诊断作者手上有什么（念头/素材/半稿/大纲/不满意成稿），路由到六种写法之一，产出长文成稿+标题矩阵+机器质检报告。触发语：「写篇公众号文章」「按这条素材写长文」「出个文章版」「深度文」「这个主题怎么写」。设计来源：吸收 SpaceZephyr/creator-buddy（gzh-longform-writer/gzh-short-post/baokuan-title-generator/my-voice）方法论，按 PKOS 契约移植。不做起号定位、不做排版（交 gzh-design）、不碰 html/ppt/comic/novel 出口产物。
---

# Capability 身份 (v2 契约 C-1)

```yaml
capability_id: "pkos.exit.wenzhang.compose"
required_capability: "llm_chat{reasoning:high,context:large}"
version: "1.6.0"
compatible_pkos_schema: ">=4.5.0"
stage: exit
stage_subindex: 5e
semantic_goal: "消费 RT-* (exit=article + conversion_type=公众号文章) + 源 POL-* 条目，经诊断路由（六种写法）产出公众号文章成稿（article.md）+ 标题矩阵（titles.md）+ 机器质检报告（qc-report.json）+ manifest；风格规则与红线内置，可选个人文风档案叠加"
NOT_actions: ["click", "type", "scroll", "modify_source", "decide_exit", "decide_conversion_type", "polish", "render_html", "compose_ppt", "compose_comic", "compose_novel", "invent_facts", "swap_voice_profile_unauthorized", "layout_render"]
replaces: []
```

# 理论层定位

> **article 是 PKOS 出口层第五槽位，与 html/ppt/comic/novel 平级。**
> - 它读取已 polished 的条目（POL-*，truth owner 稳定状态），不改变源条目（A4 公理）
> - 输出 ExportArtifact，写入 `_PKOS/_Export/article/` 隔离白名单区
> - article 不与 html/ppt/comic/novel 混装（单次调用只出一种）
> - **与 polish 的分工**：polish 只做净化（不新增观点）；article 是**创作出口**——以 POL-* 为事实底座做扩展写作，新增的表达必须落在「素材支撑」框架内，**素材撑不住的内容不写**（不留待补、不编造事实；invent_facts 在 NOT_actions）
> - **与 gzh-design 的分工**（v2.25 边界不变）：article 产 Markdown 成稿；排版贴编辑器是外部辅助层，用户要 HTML 时走 gzh-design 或另出 exit=html 路由单
>
> 详见 [contracts/knowledge-object-model.md](../contracts/knowledge-object-model.md)。

# 设计来源（v1.0，2026-08-31）

吸收 [SpaceZephyr/creator-buddy](https://github.com/SpaceZephyr/creator-buddy) gzh-Skills 写作三件套（MIT 未声明，按方法论吸收不复制代码），按 PKOS 契约自适应移植：

| creator-buddy 设计 | 本单元落地 |
|---|---|
| gzh-longform-writer「先诊断，再选路」 | 核心工序第 3 步：writing_mode 六选一诊断路由（见下） |
| 六种写法（访谈/大纲/续写/素材整合/破题/重写） | [references/method-templates.md](references/method-templates.md) 全量移植+PKOS 适配 |
| 公众号五个特有约束 + 成稿质检 + AI 腔黑名单 | [references/style-rules.md](references/style-rules.md)（人读）+ `scripts/article_tools.py lint`（机器可校验子集） |
| baokuan-title-generator 16 法 + 评分 + Top5 角色 | [references/title-methods.md](references/title-methods.md)；产出 titles.md |
| my-voice.md 个人文风档案 | **已落地** `_PKOS/assets/my-voice.md`（5鹿7 矩阵文风，60 篇验收文案程序化提炼；voice-overrides 块=lint 机器阈值单一来源，档案即配置） |
| space-gzh-cover 头图安全区校验 | [references/cover-spec.md](references/cover-spec.md)（2.35:1 裁两次/中央 42.6% 安全区/策略 A-B-C）+ `scripts/check_cover.py`（三预览+机读 JSON；出图走 gptimage2use） |

**分工声明（2026-09-05，28-pkos-topic 准入）**：成稿前的选题方向与候选标题由 28-pkos-topic（pkos.topic.generate）负责；本单元标题矩阵（title-methods 16 法）定位为**成稿后收口**——输入是已成稿的 article.md，产物归 titles.md。两段时机不同，禁止互相越位（本单元不得在成稿前跑标题矩阵，topic 不得在成稿后截胡收口）。

**未吸收**：选题/爆款监控四件套（依赖外部数据 API，违反用户「禁外部 API」铁律）、space-wechat-layout 整篇排版（与 gzh-design 职责重叠）、space-chart-image/space-text-logic-diagram 正文配图（已有 10-pkos-html/漫画通道覆盖）。

# 输入契约 (v2 契约 C-2)

```yaml
inputs:
  - name: target
    type: TargetConstraint
    required: true
    examples:
      - { by_route_artifact: "_PKOS/routes/RT-20260831-001.yaml" }   # 推荐
  - name: options
    type: object
    required: false
    schema:
      writing_mode: "auto | interview | outline | continuation | material-merge | angle | rewrite"
        # auto=默认，按诊断表路由；interactive 确认强度下诊断结论需用户一步确认
      length_target: "long | short | matrix | <int>"
        # long=1500-4000；short=≤1000；matrix=600-1100（矩阵教学文，voice-overrides 定义）；int=自定义上限
      draft_path: "<path|null>"                 # continuation/rewrite 模式的用户半稿/成稿
      voice_profile: "generic | _PKOS/assets/my-voice.md"   # null 时自动探测 assets 下档案，缺省 generic
      title_count: "<int>"                      # 标题候选数，默认 10（≥6 种方法）
      auto_mode: bool                           # 自主轮次：诊断结果写 decision_note 留痕，不阻塞
      provider: "hy3 | m21 | self-degrade"
      inherit_images: "auto | never | force"    # 09-09 裁定：原文配图继承策略，默认 auto
        # auto=AI 自判：素材含图时按「图能提升出稿质量（数据图/流程图/实拍凭证等佐证性内容）则继承，
        #   装饰性/低清/与论点无关则弃」，判定写 decision_note 留痕
        # never=沿用旧行为（成稿零图）；force=原文图全保留
```

# 输出契约 (v2 契约 C-3)

```yaml
outputs:
  primary:
    type: Artifact
    schema: "pkos-wenzhang-article:1"
    path: "<OUTPUT_ROOT>/pkos-exports/article/<route-id>-article/"  # 2026-09-06 用户裁定：产物终落 workspace，_Export 仅中转
    shape:
      files:
        - "<route-id>-article.md"    # 成稿（front matter 含 route_id/derived_from/writing_mode/voice_profile）
        - "<route-id>-titles.md"     # 标题矩阵：简报+候选表(方法/钩子/评分/风险)+Top5 角色+A/B 建议
        - "<route-id>-qc-report.json" # article_tools lint 机器质检报告
        - manifest.json
      manifest_shape:
        route_id: "RT-YYYYMMDD-NNN"
        schema_version: "pkos-wenzhang-article:1"
        writing_mode: "outline"
        length_target: "long"
        voice_profile: "generic"
        word_count: 1850
        longest_paragraph: 82
        qc: { fails: 0, warnings: 2 }
        titles_count: 10
        pending_fill_count: 0        # 【待补】必须为 0——素材撑不住的内容写作时即不写（09-06 裁定）
        inherited_images: 0          # 09-09：inherit_images=auto 判定继承的原文图数（0=判定全弃或素材无图；判定理由落 decision_note）
        generated_at: "<ISO8601>"
        degraded: false
  side_effects:
    - "writes 上述四件到 _Export/article/<route-id>-article/"
    - "emits telemetry 事件 (export.start / export.success / export.fallback)"
  integrity_policy: "contracts/artifact-integrity-policy.md"
  integrity_enforced:
    gate_1_no_retrograde: true    # 同 RT 重生成：新稿 qc.fails ≤ 旧稿 且 word_count 不缩水 >20%
    gate_2_integrity: true        # 四件齐全 + manifest 必填键 + qc-report schema 齐
  degraded_success_when:
    - "LLM 渠道不可用但大纲/骨架已交付 → manifest.degraded=true + 骨架就位可按单重放"
    - "voice_profile 指向的档案缺失 → 回退 generic 并在 manifest 标注"
```

# 失败三态契约 (v2 契约 C-4)

```yaml
failures:
  not_found:
    meaning: "前置契约拒绝"
    when:
      - "路由单 exit≠article（本单元只消费 exit=article）"
      - "conversion_type≠公众号文章（v0 锁死强绑定）"
      - "源条目 status 早于 polished"
      - "路由单引用的 POL-* 路径不可达"
      - "continuation/rewrite 模式但 draft_path 缺失或为空"
    caller_action: ["continue", "report"]
    evidence: "拒绝项清单"

  ambiguous:
    meaning: "语义阻断：诊断无法定路"
    when:
      - "writing_mode=auto 且 POL 素材与用户意图无法映射到六写法之一（如素材为纯数据表且无叙事诉求）"
      - "angle 模式但主题未定且 POL 无明确主题句"
      - "interactive 确认强度下诊断结论与用户原话冲突且未获确认"
    caller_action: ["add_constraint", "ask_user"]
    decision_card: "列出诊断证据 + 候选写法 + 各自适用条件"

  unavailable:
    meaning: "系统故障"
    when:
      - "LLM 渠道全部不可用且骨架未交付"
      - "源 FactCore SHA256 校验失败（断言源未变）"
      - "article_tools.py lint 崩溃（脚本自身故障，非文章不合格）"
    caller_action: ["retry_with_backoff", "abort"]
    retry_boundary: "≤2 轮（MAX_RETRY 硬锁，P-05）"
```

# 验证契约 (v2 契约 C-5)

```yaml
verification:
  success_predicate:
    - "_Export/article/<route-id>-article/ 四件齐全"
    - "qc-report.json fails == 0（warnings 允许，进汇报）"
    - "article.md 字数在 length_target 区间（long 1500-4000 / short ≤1000）"
    - "titles.md 候选 ≥6 种方法、Top5 角色齐（综合/稳健/传播/搜索/实验）"
    - "正文零【待补】（素材不足的内容不写，禁止成稿后找补）"
    - "上一篇/下一篇钩子只指向同母题子题；EP01 无上一篇；跨母题引用零出现"
    - "不混入 html/ppt/comic/novel 产物"
    - "转载内容：出处标注完整（作者+平台+链接+日期）+ 口吻为策展者视角（无'我做了/我有'等原创暗示）+ 独立价值增补 ≥2 项"
  degraded_success_predicate:
    - "骨架完整可重放 + manifest.degraded==true + 缺项说明就位"
  regression_tests: "tests/article_tests.py"
  validation_script: "scripts/article_tools.py lint"
```

# 依赖 (v2 契约 C-6)

```yaml
depends_on_capabilities:
  - "pkos.router.decide"           # RT-*(exit=article, conversion_type=公众号文章)
  - "pkos.polish.refine"           # 源 POL-* status=polished
  - "pkos.weak_check.verify"       # 成稿 vs POL 事实一致性（防新增事实）
depends_on_providers:
  - "filesystem"
  - "markdown_writer"
depends_on_art_resources:
  - "references/method-templates.md"
  - "references/source-classification.md"
  - "references/style-rules.md"
  - "references/title-methods.md"
  - "references/my-voice-template.md"
  - "references/cover-spec.md"
replaces: []
```

# 核心工序（v1.0）

1. **读路由单** → 校验 exit=article + conversion_type=公众号文章 + 源 status=polished；
2. **读源 POL-*** → 提取 fact_core_hash（断言源未变）+ 正文 + front matter 信号（tags/conversion_type/受众）+ **素材来源分类**（按 [references/source-classification.md](references/source-classification.md) 判定：用户原创 / 转载 / 数据挖掘 / 官方整理；转载强制切 ⑦ resource-curate 模式）；**素材来自 GitHub / 网页且路径含中文时，URL 必须百分号编码**——裸 `curl` 打中文路径一律 404，看着像「文件不存在」，实为请求被拒；
3. **诊断定路**（writing_mode=auto 时）→ 按下表路由；interactive 强度先给一句话诊断结论请用户确认：

   | 作者手上有什么 | 走哪条 |
   |---|---|
   | 只有模糊念头/一段经历（POL 薄、意图含个人经验） | ① interview 访谈式 |
   | 想清楚了展不开（POL 有观点骨架） | ② outline 大纲式 |
   | 半篇草稿卡住（给了 draft_path） | ③ continuation 续写式 |
   | 一堆零散材料（多 POL/多来源） | ④ material-merge 素材整合式 |
   | 主题定了不知从哪切 | ⑤ angle 破题式 |
   | 完整成稿不满意（draft_path + 不满信号） | ⑥ rewrite 重写式 |
   | 素材为他人原创/剪藏（type=clipping 或 source 非自有） | ⑦ resource-curate 资源策展式（见 [references/source-classification.md](references/source-classification.md)） |

4. **按写法执行** → 流程细节全部从 [references/method-templates.md](references/method-templates.md) 取，不凭记忆；
5. **确认文风** → `options.voice_profile` 指向的档案存在则读取为**硬约束**（冲突时档案优先）；未指定时自动探测 `_PKOS/assets/my-voice.md`（**v3：提炼自知识库收藏好文**——`_X帖子收藏` 123 篇审美投票 +《活人感》定义书；活人感三律置顶、节奏随篇幅分档），命中则默认启用 `length_target=matrix`；档案内 ` ```json voice-overrides ` 块是 lint 的机器阈值源（para_cap/dash_max/length_ranges/cta_required + D 系列 5 键 + 分档键，档案即配置）；均无则按 [references/style-rules.md](references/style-rules.md) 通用规则；
6. **成稿写作** → 遵守 style-rules 五个公众号特有约束 + 三种骨架一篇只用一种 + 大纲式必须带字数配额；
7. **标题矩阵** → 按 [references/title-methods.md](references/title-methods.md)：内容简报 → ≥6 种方法候选 → 评分/风险 → Top5 角色 → A/B 建议；
8. **机器质检** → `python scripts/article_tools.py lint <article.md> --voice <档案路径> --json <qc-report.json>`（voice 阈值覆盖通用值）；含 D 系列（密度/节奏/长篇分块）与 **P 抽检**（动态读 06-pkos-polish rules-zh R1-R20 词表，命中→按对应条目改写）；fails>0 定点修改后重跑（≤2 轮，P-05）；
9. **弱审核** → 调 pkos.weak_check.verify（成稿 vs POL：实体/数字一致，事实未删未增）；
10. **写 Manifest** → 含 writing_mode/word_count/qc/pending_fill_count/degraded；
11. **归档** → `_PKOS/_Export/article/<route-id>-article/`；
12. **发 telemetry** → export.start / export.success / export.fallback（单写者 pkos_v31_lib.emit，P-15）；
13. **交付汇报** → 诊断结论、成稿路径、质检结果（字数/最长段/待补清单）、下一步建议（排版→gzh-design；头图→按 [references/cover-spec.md](references/cover-spec.md) 走 gptimage2use + check_cover.py 双道检查；发布→用户审核流程）。

# 红线（v0 锁死，吸收自 creator-buddy 并与 PKOS 公理对齐）

- **不编造案例、数据、引用、人名**（invent_facts 禁止；weak_check fact_no_add 维度机器兜底）。
- **素材边界写作法（09-06 用户裁定，替代旧「待补」机制）**：需要案例/数据但知识库素材撑不住 → **那段直接不写**，把结构收拢到素材覆盖得住的范围。**禁止在成稿里留【待补：xxx】、禁止排版时渲染占位框**——待补是"写超了边界后找补"，正解是写作时就不越界。正文出现任何【待补…】= lint FAIL（C2）。
- **承接关系只在母题内部（09-06 用户裁定）**：上一篇/下一篇钩子、系列上下文**只允许指向同一母题（同合集编号）内的子题**；子题之间可以纵向承接（07-01-01 → 07-01-02 → 07-02-01）。**跨母题引用一律禁止**——09 的文章不得预告 08 的内容，反之亦然。母题 EP01 没有"上一篇"，不得虚构前文；收尾用判断句收束，不硬造连载感。lint C1 检出 EP01 含"上一篇"、C3 检出钩子句含其它合集名。
- **不替作者表达他没表达过的立场**，尤其评价具体公司/产品时。
- 不把推测写成事实，不把相关写成因果。
- 选题立不住时**直说**（ambiguous 决策单），不硬写完浪费双方时间。
- rewrite 模式**禁止「整体润色」**——先出病灶清单，定点手术，其余一个字不动。
- 素材里观点超过 4 个且 length_target=short → 主动建议改 long 或拆篇，不硬塞。
- **素材来源分类铁律（09-11 用户裁定）**：写任何文章前必须按 [references/source-classification.md](references/source-classification.md) 判定素材来源类型。转载内容（type=clipping 或 source 非自有）**禁止以"我"为主体声称原创**（"我做了/我有/我买了"），必须切换到 ⑦ resource-curate 模式（策展者视角："我发现/我挖掘到了"）+ 标注出处 + 增补独立价值。违反 = lint FAIL + 交付时标记风险。

# 三层审核（09-20 用户裁定）

成稿不是「写完就交」，必须过三层门，各有其职、不重叠：

| 层 | 归属 | 管什么 | 门 |
|---|---|---|---|
| **初审** | 本单元（13） | 从库内素材产出初稿 | 初稿存在 + 素材来源分类合规（见上「素材来源分类铁律」） |
| **复审** | 本单元 `scripts/article_tools.py lint` | **字数 / 结构 / 承接 / 密度**（机械，不含质量判断） | FAIL 数 = 0 |
| **终审** | 30-pkos-scorecard（pkos.scorecard.judge v1.1.0） | **立意 / 吸引力 / 阅读成本** 三维 + 深度优化回环 | **总分 ≥75（良好档）** 才 PASS；55–74 REVISION；<55 REJECT |

**为什么分三层**：复审管「合不合规」（可机械判定），终审管「好不好」（需锚点评判）。把质量判断塞进 lint 会让机械规则承担语义判断，把合规检查塞进 scorecard 会让 LLM 重做机器已做的事——两者都是职责糅杂（用户 09-01 立规「禁止把一个领域的能力糅杂进另一个单元」）。

**终审三维 ↔ 六维锚点映射**（用户原话三方面）：
1. **立意** → A 维第一测量面（无独到立意 A ≤5，标题再好也不救）
2. **吸引力** → A + B（B 是命门；前三段必须显式给出「继续读的理由」，否则 B ≤4）
3. **表达成本 / 信息密度 / 节约阅读时间** → E2 阅读成本封顶因子（有效信息量÷字数、套话/复读段占比 >0.20 → E 封顶 6 → 因 E 是命门直接 REJECT）

**「优秀就不用了」**：优秀（≥85）不设额外门槛、不做区别对待——良好区间即放行。

## 复审/终审的接线口（09-20）

**复审调用口径（务必注意文风档案）**：`lint` 默认自动加载套件文风档案 `_PKOS/assets/my-voice.md` 的阈值（档案即配置）。

- 档案 `para_cap:130`，不加载就退回硬编码 **90** → 按档案写的正文会**全量假 L1 FAIL**。09-20 门禁一接上就 76/76 全拒，根因即此。
- **显式 `--length` 优先**于档案 `default_length`（旧逻辑拿 `length=="long"` 当"未指定"哨兵，导致显式 `--length long` 被 `default_length:matrix` 顶掉，长文被按 600-1100 区间判超长）。长文用 `--length long`（1200-4000）。
- `--no-voice` 可强制走通用规则（跨档案校验用）。

```bash
python scripts/article_tools.py lint "<文章目录>/文案.md" --length long   # 档案自动加载
```

**终审卡片路径约定**（导入门禁按此查找）：

```
<工作区>/article-quality-scoring/scorecards/<文章编码>-scorecard.json
```

先 `scorecard_calc.py --template <编码>` 起骨架，裁判填 `score` + `evidence`（evidence 必须引用正文具体位置或原句），再 `--judge` 定稿。**空骨架/缺 evidence 必被判 ambiguous 拒聚合**——空卡片混不过门禁。

# 与下游/外部 Skill 的配合

| 场景 | 转到 |
|---|---|
| 成稿要排版贴公众号编辑器 | 外部 gzh-design（体系外辅助，v2.25 边界不变） |
| 成稿前就要标题候选（还在选题阶段） | 上游 28-pkos-topic（pkos.topic.generate，pre-exit 前端）：6 条跨公式候选 / 4 方向选题；本单元标题矩阵只在成稿段收口（互补分工，structure-audit 2.5，2026-09-05） |
| 选题单带 style_hint（文案风格建议） | 消费本单元 `references/voice-styles.md` 风格模板注册库（voice-styles:1：保姆级教程/亲测复盘/横评选型/热点快评，七字段规范）；**my-voice 个人档案永远优先**——风格模板只补结构骨架，句式/节奏/词汇以 my-voice 为准，voice-overrides lint 阈值单一来源不变（v2.0 用户裁定：文案出口统一本单元，风格可不同） |
| 成稿要发布审核 | 用户 gzh 审核流程（audit_gzh.py v4，workspace 外部工具） |
| 成稿发表前质量判定（**终审**） | 下游 30-pkos-scorecard（pkos.scorecard.judge **v1.1.0**，2026-09-06 准入 / **09-20 升门槛**）：六维加权评分门，**总分 ≥75（良好档）才 verdict=PASS**，才可进 15-pkos-gzhpublish；**改评分离——本单元不持有评分标准（SSOT=contracts/scorecard-policy.md），30 不改正文**；REVISION 按 revision_hint 改稿，REJECT 重写 |
| 导入草稿箱前后账实对不上（幽灵稿/账本漂移） | 下游 36-pkos-gzhreconcile（pkos.gzh.reconcile，2026-09-20 准入）：五源对账枢纽，导入前 `--check` 当门、导入后 `--apply` 归零；**只对账不改稿** |
| 同一素材要网页版 | 另出 RT（exit=html，dual_exit） |
| 素材观点太多要漫画化/小说化 | 另出 RT（exit=comic / novel） |
| 给外部写作工具（Cursor/GPT/Claude 等）产「写文章的 prompt」或修旧 prompt | 35-pkos-promptmaster（pkos.prompt.engineer，2026-09-18 准入）：只产 prompt 文本，成稿仍回本单元 |

# 兜底（v0 锁死）

LLM 渠道不可用时：交付**大纲骨架**（分节+字数配额）+ manifest.degraded=true + 缺项说明（缺项写在 manifest 里，**不写进正文**）。**宁要无文的完整骨架，不要临场编造的半成品。**

# 变更记录

- **1.6.0（2026-09-29 五题材批实战回灌）**：把该批踩到的 8 个坑固化进规则，全部是工具链硬机制（文章本身没毛病也会挂）——① `references/style-rules.md` 新增「九、写作期机械坑」四条：正文禁 `- ` 列表改编号（lint 的 `\s` 会吃掉空行，段落与标题/列表黏连后被按合并长度判 L1/D2）、渲染器不支持 markdown 表格（`|` 渲染成裸竖线）、D2 段均是评分卡 E 维封顶因子（D2 WARN → E2 封顶 6 → 命门未过线 → 终审直接 REJECT；清单型选题天然段均低，需并段拉回 ≥55）、并段后残留半角空格须正则清理并计数。② `references/cover-spec.md` 新增第三道「机器视觉核验」（VLM 直连网关的通道做法 + 小字不得一律当幻觉）、「疑似印字/第三方商标直接换图」修正规则（含旧图留档 `_ops/*.superseded-*` 的摆放理由）、「已入箱草稿换封面」五步（只覆盖 `thumb_media_id`、正文原样回传、微信写回归一化故须重跑回读）。③ 核心工序第 2 步补：上游素材路径含中文时 URL 必须百分号编码（裸 curl 打中文路径一律 404，看着像文件不存在）。
- **1.5.0（09-20 接线修复）**：lint 口径两处真 bug——①未显式 `--voice` 时**自动加载**套件文风档案 `_PKOS/assets/my-voice.md` 的阈值（档案即配置）；不加载会让 `para_cap` 退回硬编码 90，而正文按档案 130 写 → **全量假 L1 FAIL**（09-20 导入门禁接上一跑 76/76 全拒，根因即此），新增 `--no-voice` 强制通用规则。②**显式 `--length` 优先**于档案 `default_length`（旧逻辑拿 `length=="long"` 当「未指定」哨兵，导致显式 `--length long` 被 `default_length:matrix` 顶掉，长文被按 600-1100 区间判超长）。lint 报告新增 `voice` 字段标明实际生效档案；SKILL.md 新增「复审/终审的接线口」节。
- **1.4.0（09-20 用户裁定）**：lint 新增 **W7 身份式收尾检测**（FAIL 级）。正则匹配结尾最后 3 段出现"我是XXX，一个..."类自我介绍结构。触发：结尾不得是作者身份/人设标签的自我介绍，必须是行动指令或判断收束。配套：style-rules 第5条约束新增禁止说明；method-templates 大纲模板第六节增加禁止项提示；rules-zh 新增 R41 规则（触发词表+before/after 示例+背后意图）。

- 2026-09-17 v2.2：my-voice **v3 重提炼**（样本=知识库收藏好文 123 篇+《活人感》，活人感三律置顶、节奏分档 mono_ratio_max_<mode>）；lint 新增 **D6 长篇意群分块**（>3500 字 ≥5 节、单节 ≤1500 字）与 **P 抽检**（动态读 06-polish rules-zh R1-R20 词表）；修 D5 失明（H2 分割须在 clean 前原文）；style-rules 新增长文规则节。D/E 两项落地。

- **1.3.0（09-11 用户裁定）**：新增素材来源分类机制——⑦ resource-curate 资源策展式写法（转载内容专用）；新增 references/source-classification.md（四类型判定 + 口吻转换 + 出处标注 + 独立价值要求 + 二创区分 + 写作方案映射）；核心工序第 2 步增加素材来源分类，第 3 步诊断定路表增加 resource-curate 路由；红线增加素材来源分类铁律。
- **1.2.0（09-09 用户裁定）**：输入契约新增 `inherit_images`（auto|never|force，默认 auto）——AI 自判原文配图是否提升出稿质量（佐证性内容继承/装饰性弃），判定留痕 decision_note；manifest 新增 `inherited_images` 字段。

- **1.1.0（2026-08-31）**：效益最大化轮。①**个人文风档案落地**：`_PKOS/assets/my-voice.md`（5鹿7 矩阵文风，程序化提炼自 60 篇验收文案：判断句起手零预热/段中位 49 字单句成段 44%/`## 01` 编号+「写在最后」固定节/「你」主轴/破折号主力工具/具体数字锚定/加粗克制/下一篇钩子收尾）；②**档案即配置**：voice-overrides JSON 块（para_cap=130/dash_max=10/matrix 区间 600-1100/cta_required=false）接入 `lint --voice`，length_target 增 `matrix` 模式；60 篇回测校准阈值（L1 误报 77→34 处，剩余为语料真实长段；W6 误报 58→0）；③**头图通道**：吸收 space-gzh-cover 平台事实（2.35:1 分享裁切/中央 42.6% 安全区/三策略 A-B-C）为 references/cover-spec.md + scripts/check_cover.py（PKOS 适配：无 Pillow 降级 + --json 机读报告），出图走 gptimage2use，fixture 回归并入 article_tests。
- **1.0.0（2026-08-31）**：首版。吸收 creator-buddy 写作三件套方法论（六写法/五约束/16 标题法/my-voice 档案），新增 PKOS exit=article 第五出口槽位；机器质检 lint 覆盖 style-rules 可确定性校验子集（段落长度/小节/AI 腔黑名单/引号/破折号/CTA 唯一性/半角标点/「母题」禁词）。

> **题词纪律（09-13 用户裁定，替代 09-08 旧规）**：本单元的**单图题词（封面图/配图/插图）由模型先理解成稿内容再自行提炼**，不强制经 `31-pkos-imageprompt`；若需要**成套图集/系列图**（如同一主题 N 张、连续叙事多图），则走 `31-pkos-imageprompt`（图集套图题词生产中心）。出图执行走 `27-pkos-gptimage2use` 或外部通道。
