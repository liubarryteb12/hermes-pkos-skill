---
name: bsk-browser-skill
description: "Use when 需要操作已登录浏览器完成表单/抓取/验证等自动化任务，且需要人机接管（captcha/确认弹窗）。触发语：browser-skill、bsk、浏览器自动化、人机接管、验证码处理。"
version: 1.0.0
author: Tencent (Hermes 适配层)
license: MIT
platforms: [windows]
metadata:
  hermes:
    tags: [browser, automation, captcha, human-in-loop, form-fill]
    related_skills: [opencli-browser-bridge, fingerprint-browser-automation]
required_capability: none  # utility 单元，不消费上游产物
stage: utility

---

# BSK BrowserSkill（已登录浏览器自动化 + 人机接管）

> 适配自 Tencent/BrowserSkill v0.3.0（CLI + Edge/Chrome 扩展 + Rust daemon），Hermes 体系可插拔单元。

## 定位（与同类 skill 的边界）

| 场景 | 用哪个 |
|---|---|
| AI 对话驱动（Gemini/arena/ChatGPT） | `opencli-browser-bridge`（主力） |
| 反爬/风控/403 绕过（无登录态要求） | `fingerprint-browser-automation`（Camoufox） |
| 需要人机接管（captcha、确认弹窗） | **本 skill** |
| 复杂表单、PR 回归、部署页验证 | **本 skill** |
| 精确 tab 借还（不污染用户浏览器） | **本 skill** |

## 前置条件

1. **CLI 已装**：`<LOCAL_HOME>/.local/bin/bsk.exe`（v0.3.0，`bsk --version` 确认）
2. **扩展已装**：在 Edge 加载项商店装 [BrowserSkill](https://microsoftedge.microsoft.com/addons/detail/browserskill/emacgiaaaiojkkpkddmmdfhmokgmnikg)（或 Chrome Web Store）
3. **daemon 已启动**：首次 `bsk` 命令会自动拉起（`bsk doctor` 确认 `daemon running`）
4. **doctor 全绿**：`bsk doctor` 无 `FAIL`

> **09-18 验收记录**：doctor 全绿（daemon pid 11100 @ ws://127.0.0.1:52800，Edge 扩展 1 browser connected）。
> 官方 agent skill 已装：`bsk install-skill --harness hermes` → `skills/browser-skill/SKILL.md`（doctor 项 "agent skill up to date"）。
> 端到端冒烟通过：`session start --json` → `navigate example.com`（reached=load）→ `observe`（@e1 link 正常）→ `session stop`。
> 注意：本单元（34）是 PKOS 适配层；官方生成的 `browser-skill` 是 CLI 自带的通用用法文档，二者互补不冲突。

## 铁律

- **不驱动用户可见桌面浏览器**：走独立 Agent Window，用户浏览器窗口完全不受影响（BrowserSkill 原生设计已保证）
- **session 必须成对启停**：`bsk session start --json` → 拿到 `session_id` → 操作完毕后 `bsk session stop <id>`
- **借用标签须显式**：操作用户已打开的 tab 必须借用，用完归还，不静默清理
- **遇人机验证暂停**：captcha/确认弹窗 → 通过 Hermes 通知用户接管 → 等用户回复继续

## 标准工作流

```
# 1. 定义目标 + 启动会话
bsk session start --json
# => {"session_id":"...","browser_id":"..."}

# 2. 导航 + 观察（observe 拿到 @eN 引用）
bsk navigate https://example.com --session <id>
bsk observe --session <id>
# 输出：DOM 文本 + 可交互元素列表（每个带 @eN 引用号）

# 3. 交互（用前一步的新鲜引用，绝不复用旧 ref）
bsk click @e1 --session <id>
bsk fill @e2 "text" --session <id>

# 4. 遇人机验证 → 暂停通知用户
#    BrowserSkill 自动检测并暂停，agent 通过 Hermes 通知用户手动处理

# 5. 结束 → 归还 tab + 释放会话
bsk session stop <id>
```

## 人机接管流程（BSK 独有）

当任务遇到 captcha / 登录弹窗 / 确认对话框等必须人工处理的步骤：

1. BrowserSkill 自动暂停并通知 Hermes
2. Hermes 通知用户"浏览器任务等待手动操作"
3. 用户在自己的浏览器窗口完成操作
4. 回复 Hermes "继续"
5. Hermes 通过 `bsk session stop <id>` 检测恢复状态，继续任务

**与 OpenCLI 的关键区别**：OpenCLI 遇到 captcha 会死循环/硬报错，BSK 会优雅暂停并等人。

## 坑

1. **坑 1 已修（09-18 实测）**：`bsk.exe` 实际在 `<LOCAL_HOME>\.local\bin\bsk.exe`
2. **daemon 超时**：Hermes terminal 单次调用 60s 可能不够（doctor 实测 60s 超时），大任务用 `background=true`
3. **sandbox 环境变量**：某些 terminal sandbox 不持久化 env，所有命令显式带 `BSK_AUTO_START=0` 和 `BSK_HOME` 避免 daemon 重连问题
4. **扩展离线**：扩展掉线时 `bsk doctor` 报 `FAIL extension connected`，需要用户在浏览器里重新加载扩展（点一下扩展图标）
5. **cmd.exe 传参**：Windows cmd 吃 `&`；复杂 JS/URL 参数用 bash 单引号包参数，或走 `subprocess.run([...])` 列表调用
6. **observe 后 ref 失效**：导航或 DOM 大变化后，之前的 `@eN` 引用失效，必须重新 `observe` 拿新 ref
7. **sync_to_main 假绿双坑**（09-18 发现）：①从主库副本直接跑 `sync_to_main.py` 时 `LIVE=parents[1]`==MAIN，漂移恒报 0，必须带 `PKOS_SYNC_LIVE='<PKOS_SKILL_ROOT>'`；②live 文件硬编码真实网关 IP，不带 `PKOS_GATEWAY_IP='<LLM_GATEWAY_HOST>'` 时 sanitize 不替换，27 处 IP 差异全报成 [MOD] 假漂移。**正确调用 = 两个 env 都带**：
   `PKOS_SYNC_LIVE=<live路径> PKOS_GATEWAY_IP=<LLM_GATEWAY_HOST> python sync_to_main.py --check`
   09-18 验证：带齐后漂移 0（缺 0/异 0，净化豁免 37，main 独有 17 件按设计保留待人工）。

## 与 pkos 体系的关系

- **独立可插拔**：本 skill 不依赖 pkos 其他单元，需用时加载
- **与 gemini-video 互补**：gemini-video 驱动 AI 对话，BSK 驱动通用浏览器自动化；未来 Gemini 视频遇登录墙时可切 BSK
- **与 stickman 无直接关系**：stickman 是提示词引擎，不依赖浏览器
