#!/usr/bin/env python3
"""35-promptmaster 机械自检钩子。
校验 prompt 交付文档：prompt 块结构 + Target 锚点 + 硬规则违禁项（隐藏 CoT 请求 / 凭据残留 / 越界）。
用法: python qa_check.py --prompt <file>
"""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path

# 隐藏 CoT 请求（硬规则：永不请求私有推理轨迹）
COT_PATTERNS = [
    r"chain\s+of\s+thought", r"\bCoT\b", r"show\s+(your|me)\s+(full\s+)?(reasoning|thinking)",
    r"reveal\s+(your|the)\s+(thinking|reasoning)", r"private\s+reasoning", r"thinking\s+trace",
]
# 凭据残留（安全三件套 ①：prompt 里不许嵌真凭据）
CRED_PATTERNS = [
    r"api[_-]?key\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}",
    r"sk-[A-Za-z0-9]{16,}", r"AKIA[0-9A-Z]{16}", r"ghp_[A-Za-z0-9]{20,}",
    r"Bearer\s+[A-Za-z0-9_\-\.]{24,}", r"password\s*[:=]\s*['\"][^'\"]{8,}",
]
# 高幻觉技术（除非用户点名——交付文档出现即需人工确认，先按违禁报）
RISKY_TECH = [r"Tree\s+of\s+Thought", r"Graph\s+of\s+Thought", r"Universal\s+Self-Consistency", r"Mixture\s+of\s+Experts"]


def check(text: str) -> tuple[list[str], list[str]]:
    errors, soft = [], []
    if not re.search(r"🎯\s*Target\s*[:：]", text):
        errors.append("缺「🎯 Target: [工具名]」锚点行（交付格式要求）")
    if not re.search(r"💡\s*\S", text):
        soft.append("缺「💡 一句话优化说明」（建议补，非强制）")
    for pat in COT_PATTERNS:
        if re.search(pat, text, re.I):
            errors.append(f"含隐藏 CoT 请求（硬规则违禁）: /{pat}/")
    for pat in CRED_PATTERNS:
        if re.search(pat, text, re.I):
            errors.append(f"含疑似凭据残留（安全三件套 ①）: /{pat}/")
    for pat in RISKY_TECH:
        if re.search(pat, text, re.I):
            errors.append(f"含高幻觉技术（须用户点名才可用）: /{pat}/")
    if re.search(r"【待补|TODO(?!\s*:?S)|占位框", text):
        errors.append("含未填占位符")
    body = text
    if re.search(r"```", body):
        blocks = re.findall(r"```[a-zA-Z]*\n(.*?)```", body, re.S)
        if blocks:
            body = max(blocks, key=len)
    if len(body.strip()) < 40:
        errors.append("prompt 正文过短（<40 字符）——不像可粘贴的生产级 prompt")
    return errors, soft


def main() -> int:
    ap = argparse.ArgumentParser(description="35-promptmaster 输出结构自检")
    ap.add_argument("--prompt", required=True)
    a = ap.parse_args()
    text = Path(a.prompt).read_text(encoding="utf-8-sig", errors="ignore")
    errors, soft = check(text)
    print(json.dumps({"ok": not errors, "errors": errors, "soft_notes": soft, "soft_count": len(soft)},
                     ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
