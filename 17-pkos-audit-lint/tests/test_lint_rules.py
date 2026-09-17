#!/usr/bin/env python3
"""lint 新规则回归桩（09-17 收口）：title-recover / domain-normalize

为什么单独成桩：这两条规则要对库内 586 件做批量 front matter 改写，
必须机械证明三件事，不能靠"看着对"：
  1) 只改目标 key —— 其余行逐字节不变（不许 render_fm 重排/压块式 tags）
  2) 写前有备份，且备份是原件
  3) 幂等 —— 第二次跑 applied=0

用法：python tests/test_lint_rules.py   （全绿退出 0）
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
UNIT = HERE.parent              # 17-pkos-audit-lint/
ROOT = UNIT.parent              # 套件根
LINT = UNIT / "scripts" / "lint.py"

failures: list[str] = []
total = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global total
    total += 1
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  :: {detail}"))
    if not cond:
        failures.append(name)


def run_lint(vault: Path, *extra: str) -> dict:
    out = vault / "_PKOS" / "reports" / "lint"
    cmd = [sys.executable, str(LINT), "--vault", str(vault), "--out", str(out), *extra]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        check(f"lint 退出码 0（{' '.join(extra)}）", False, (proc.stdout + proc.stderr)[-300:])
        return {}
    jsons = sorted(out.glob("*_lint.json"))
    if not jsons:
        check("lint 报告落盘", False, str(out))
        return {}
    return json.loads(jsons[-1].read_text(encoding="utf-8-sig"))


# ---------------- 夹具库 ----------------
vault = HERE / ".tmp" / f"lintrules{time.time_ns()}"
(vault / "_PKOS").mkdir(parents=True)
sub = vault / "02-AI与Codex" / "使用相关" / "生图prompt"
sub.mkdir(parents=True)
pers = vault / "03-个人办事" / "03-高性价比人生指南"
pers.mkdir(parents=True)
books = vault / "07-生信分析" / "R临床预测模型"
books.mkdir(parents=True)

# a) X 帖占位 + description 可用 + 块式 tags（块式必须原样保留）
A = sub / "Post by @someone on X.md"
A.write_text('---\ntitle: "Post by @someone on X"\ndescription: "分享一套提示词工程体系，覆盖五段命名与安全消毒"\n'
             'tags:\n  - "[[@someone]]"\n  - AI\ndomain: ai-coding\nstatus: analyzed\ntype: clipping\n---\n\n正文第一行不该被用\n',
             encoding="utf-8")

# b) 碎片标题 + 文件名才是真标题 + 无 description
B = books / "15-变量选择之先单后多.md"
B.write_text('---\ntitle: "报错"\ntags: [\'15\']\ndomain: rcpm\nstatus: analyzed\ntype: clipping\n---\n\n> 来源：[R语言实战](https://example.com/x)\n',
             encoding="utf-8")

# c) X 帖占位 + 无 description → 正文首行 + @作者｜ 前缀
C = sub / "Post by @0xkyne on X.md"
C.write_text('---\ntitle: "Post by @0xkyne on X"\ntags: [\'x\']\ndomain: ai-art\nstatus: triaged\ntype: clipping\n---\n\n兄弟们，今天继续上点狠货🔥 银发+粉色+雾山\n第二行\n',
             encoding="utf-8")

# d) 非法中文 domain
D = pers / "高性价比人生指南-总纲.md"
D.write_text('---\ntitle: "高性价比人生指南总纲"\ntags: [\'人生\']\ndomain: 03-个人办事\nstatus: analyzed\ntype: note\n---\n\n正文\n',
             encoding="utf-8")

# e) 双层 front matter → 只报不修
E = vault / "02-AI与Codex" / "Post by @OpenAI on X.md"
E.write_text('---\ntitle: "title: \'Post by @OpenAI on X\'"\ntype: index\ndomain: ai-coding\n---\n\n---\ntitle: "Post by @OpenAI on X"\ndescription: "ChatGPT Images 2.5"\n---\n\n正文\n',
             encoding="utf-8")

# g) 超长 description 且 40 字截断正好落在「：」→ 标题不得以冒号收尾（幂等陷阱，09-17 实测）
G = sub / "Post by @coloncase on X.md"
G.write_text('---\ntitle: "Post by @coloncase on X"\n'
             'description: "GPT Image 2.5生成东方极简封面海报 提示词（欢迎返图）： 主题方向：留白与呼吸感"\n'
             'tags: [\'x\']\ndomain: ai-coding\nstatus: triaged\ntype: clipping\n---\n\n正文\n',
             encoding="utf-8")

# f) 正常件 → 必须零误伤
F = vault / "10-人文社科" / "被讨厌的勇气-论点.md"
(vault / "10-人文社科").mkdir(parents=True)
F.write_text('---\ntitle: "被讨厌的勇气：目的论与课题分离"\ntags: [\'心理学\']\ndomain: humanities\nstatus: analyzed\ntype: note\n---\n\n正文\n',
             encoding="utf-8")

before = {p: p.read_text(encoding="utf-8") for p in (A, B, C, D, E, F, G)}

# ---------------- 1. report-only 检出 ----------------
r = run_lint(vault, "--mode", "report-only", "--rules", "title-recover,domain-normalize")
got = {(Path(x["path"]).name, x["rule"]): x for x in r.get("reported", [])}
check("report-only 检出 a/b/c 三条 title-recover",
      all((n, "title-recover") in got for n in (A.name, B.name, C.name)),
      str(sorted(got))[:200])
check("report-only 检出 d/e 两条 domain-normalize",
      all((n, "domain-normalize") in got for n in (D.name, E.name)), str(sorted(got))[:200])
check("正常件 f 零误伤", (F.name, "title-recover") not in got and (F.name, "domain-normalize") not in got)
check("report-only 零写入", all(p.read_text(encoding="utf-8") == t for p, t in before.items()))

# ---------------- 2. auto-fix ----------------
r2 = run_lint(vault, "--mode", "auto-fix", "--rules", "title-recover,domain-normalize", "--max-fix", "100")
applied = r2.get("applied", [])
check("auto-fix applied 计数 = 9（a/b/c/g 各含 title+domain，d/e 各 1）", len(applied) == 9,
      str([Path(x.get("path", "")).name for x in applied]))


def fm_of(p: Path) -> dict:
    text = p.read_text(encoding="utf-8")
    block = text.split("---", 2)[1]
    out = {}
    for ln in block.splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            out[k.strip()] = v.strip()
    return out


fa, fb, fc, fd = fm_of(A), fm_of(B), fm_of(C), fm_of(D)
check("a) 占位标题 ← description 首句",
      fa.get("title", "").strip('"') == "分享一套提示词工程体系，覆盖五段命名与安全消毒", fa.get("title"))
check("b) 碎片标题 ← 文件名（去编号）", fb.get("title", "").strip('"') == "变量选择之先单后多", fb.get("title"))
check("c) 无 description → 正文首行 + @作者｜ 前缀",
      fc.get("title", "").strip('"').startswith("@0xkyne｜兄弟们，今天继续上点狠货"), fc.get("title"))
check("c) 未加前缀时不该有 @ 前缀（占位判定生效）", "Post by @" not in fc.get("title", ""))
check("d) 非法中文 domain → personal", fd.get("domain") == "personal", fd.get("domain"))

# 只改目标 key：剥掉被改的 key 行后，其余行必须逐字相同
def strip_keys(text: str, keys: set[str]) -> list[str]:
    block = text.split("---", 2)[1]
    return [ln for ln in block.splitlines() if ln.split(":", 1)[0].strip() not in keys]

check("a) 块式 tags 原样保留（未被压成行内 repr）",
      'tags:\n  - "[[@someone]]"\n  - AI' in A.read_text(encoding="utf-8"))
check("a) 迁入 ai-usage 且补了 classification-sub-domain",
      fm_of(A).get("classification-sub-domain") == "生图prompt")
for p, keys, label in ((A, {"title", "domain", "classification-sub-domain"}, "a"),
                       (B, {"title"}, "b"),
                       (C, {"title", "domain", "classification-sub-domain"}, "c"),
                       (D, {"domain"}, "d")):
    same = strip_keys(p.read_text(encoding="utf-8"), keys) == strip_keys(before[p], keys)
    check(f"{label}) 非目标行逐字节不变", same)

# 备份
backups = list((vault / "_PKOS" / "_rollback").glob("lint-*/**/*.md"))
check("写前备份存在（≥5 件）", len(backups) >= 5, f"{len(backups)}")
bak_a = [b for b in backups if b.name == A.name]
check("备份内容 = 原件", bool(bak_a) and bak_a[0].read_text(encoding="utf-8") == before[A])

# e) 双层 FM：title 不动（入 needs-manual），但外层 domain 照常迁移
e_now, e_before = E.read_text(encoding="utf-8"), before[E]
check("e) 双层 FM 的 title 未被动", 'title: "title: \'Post by @OpenAI on X\'"' in e_now)
check("e) 双层 FM 仅 domain 行变化",
      strip_keys(e_now, {"domain"}) == strip_keys(e_before, {"domain"}))
check("e) 外层 domain 已迁移 ai-coding → ai-usage", fm_of(E).get("domain") == "ai-usage")
check("e) 入 needs-manual 报告",
      any(x.get("manual") for x in r2.get("reported", []) if Path(x.get("path", "")).name == E.name))

fg = fm_of(G)
check("g) 截断落点修复：新标题不以标点收尾", not fg.get("title", "").strip('"').endswith(("：", ":", "，", "、")), fg.get("title"))

# ---------------- 3. 幂等 ----------------
r3 = run_lint(vault, "--mode", "auto-fix", "--rules", "title-recover,domain-normalize", "--max-fix", "100")
check("二次跑 applied=0（幂等）", r3.get("applied_count") == 0, str(r3.get("applied_count")))
check("二次跑无 title-recover 报告项", not [x for x in r3.get("reported", []) if x.get("rule") == "title-recover" and x.get("set")])

# ---------------- 4. 未知规则仍 fail-loud ----------------
proc = subprocess.run([sys.executable, str(LINT), "--vault", str(vault), "--rules", "nonexistent_rule"],
                      capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
check("未知规则 → exit 1（不静默忽略）", proc.returncode == 1, str(proc.returncode))

shutil.rmtree(vault, ignore_errors=True)

print()
print(f"共 {total} 项检查，失败 {len(failures)} 项")
if failures:
    print("失败清单: " + ", ".join(failures))
sys.exit(1 if failures else 0)
