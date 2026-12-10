# -*- coding: utf-8 -*-
"""
Fix stuck (半成品) items sitting in the intake dirs.

This script handles the common case where intake scripts failed to complete the FM
assembly (missing type/status/domain fields) on files still sitting in an intake dir.
It's the standard remediation for "半成品堆积" scenarios.

扫描源 = 收件箱（_PKOS/INBOX + obsidian知识库 剪藏点）。
绝不扫描原件备份区 _PKOS/_archive/ingested-originals/（09-17 事故根因）。

Usage:
    python scripts/fix_stuck_items.py [--apply] [--min-items N]

默认 dry-run（只报告不写盘）；--apply 才真正写盘。--help / -h 打印本说明。

Output:
    - Stages fixed entries to _PKOS/_staging-fix-<date>/
    - Validates via validate_entry.py
    - Moves to domain folders
    - 原件移入 _PKOS/_rollback/fix-stuck-<ts>/（不删除）

安全约束（2026-09-17 事故后加固。事故经过：`--help` 被当作未知参数静默忽略，
脚本按默认真跑，把 _processed/ 里 50 件已入库件的原件重复入库 48 件、
静默覆盖 2 个既有条目、并 unlink 删除全部原件）:
    1. 未识别参数 → 打印用法退出，绝不静默忽略
    2. 默认 dry-run，写入必须显式 --apply
    3. 入库前查全库 source 去重，命中既有条目则跳过
    4. 目标文件已存在则跳过，绝不覆盖
    5. 原件移入 _rollback，不删除（cron 铁律：vault 内任何删除动作均禁止）
"""
import os
import re
import subprocess
import sys
import shutil
from collections import defaultdict
from datetime import datetime
from pathlib import Path

# Paths
SKILL_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILL_ROOT / "scripts"))
import pkos_paths as _ppm  # noqa: E402

VAULT = _ppm.get_vault()
# 原件备份区：每件都已在库内有对应条目，扫它 = 全量重复（09-17 事故）。仅登记路径，禁作输入。
ARCHIVE = VAULT / "_PKOS" / "_archive" / "ingested-originals"
# 真正的扫描源：两个收件箱
INTAKE_DIRS = [VAULT / "_PKOS" / "INBOX", VAULT / "obsidian知识库"]
STAGING = VAULT / "_PKOS" / f"_staging-fix-{datetime.now().strftime('%Y%m%d')}"
ROLLBACK = VAULT / "_PKOS" / "_rollback" / f"fix-stuck-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
VALIDATE = SKILL_ROOT / "contracts" / "validate_entry.py"

USAGE = """fix_stuck_items.py — 补全收件箱半成品 front matter 并归位

用法:
    python scripts/fix_stuck_items.py [--apply] [--min-items N]

默认 dry-run（只报告不写盘）；--apply 才真正写盘。--help / -h 打印本说明。

安全约束:
    - 未识别参数 → 打印用法退出
    - 入库前查全库 source 去重，命中既有条目则跳过
    - 目标文件已存在则跳过，绝不覆盖
    - 原件移入 _PKOS/_rollback/fix-stuck-<ts>/，不删除
"""

# Domain classification keywords (same as inbox_digest.py)
DOMAIN_RULES = [
    (["codex", "agent", "grok", "gpt", "chatgpt", "gemini", "cursor", "Claude",
      "openai", "anthropic", "llm", "AI工具", "编程", "代码", "脚本",
      "prompt", "skill", "mcp", "api"], "ai-coding"),
    (["obsidian", "workflow", "工作流", "效率", "productivity", "知识管理",
      "笔记", "写作", "排版", "公众号"], "ai-usage"),
    (["财", "钱", "收入", "赚", "副业", "变现", "理财", "投资", "股票",
      "基金", "税务", "汇率", "stablecoin", "usdt"], "invest"),
    (["人生", "个人", "成长", "认知", "思维", "心理", "情绪", "焦虑",
      "失业", "裁员", "职场", "职业", "工作"], "career-growth"),
    (["政治", "社会", "历史", "人性", "文化", "哲学", "经济", "国家",
      "制度", "法律", "人文"], "humanities"),
    (["小说", "科幻", "漫画", "二次元", "动漫", "游戏"], "ai-art"),
    (["单细胞", "scTenifold", "基因", "生物", "临床", "医学", "研究"], "scrn"),
]

DOMAIN_MAP = {
    "ai-coding": VAULT / "02-AI与Codex" / "使用相关" / "06-技术工具",
    "ai-usage": VAULT / "02-AI与Codex" / "使用相关" / "05-AI基础知识",
    "invest": VAULT / "08-理财投资",
    "career-growth": VAULT / "11-职业认知",
    "humanities": VAULT / "10-人文社科",
    "ai-art": VAULT / "02-AI与Codex" / "使用相关" / "生图prompt",
    "scrn": VAULT / "07-生信分析" / "单细胞基因调控网络",
}


def classify_domain(body, title):
    """Auto-classify by keyword matching."""
    text = (body + " " + title).lower()
    scores = defaultdict(int)
    for keywords, slug in DOMAIN_RULES:
        for kw in keywords:
            if kw.lower() in text:
                scores[slug] += 1
    if not scores:
        return "ai-coding"  # default fallback
    return max(scores, key=scores.get)


def is_archived(p: Path) -> bool:
    """路径是否落在原件备份区（或旧名 _processed）——是则一律拒收，绝不当输入。"""
    try:
        parts = set(p.resolve().parts)
    except Exception:
        parts = set(p.parts)
    return bool(parts & {"_archive", "ingested-originals", "_processed"})


def fix_fm(fm_text, src_url=""):
    """Add missing required fields to existing FM."""
    lines = fm_text.split("\n")
    result = []
    added = set()
    for line in lines:
        result.append(line)
        if line.startswith("type:"):
            added.add("type")
        elif line.startswith("status:"):
            added.add("status")
        elif line.startswith("domain:"):
            added.add("domain")
        elif line.startswith("capture-method:"):
            added.add("capture-method")
        elif line.startswith("pkos-schema:"):
            added.add("pkos-schema")
        elif line.strip().startswith("tags:"):
            added.add("tags")

    if "type" not in added:
        result.append("type: clipping")
    if "status" not in added:
        result.append("status: triaged")
    if "domain" not in added:
        result.append("domain: ai-coding")  # placeholder, updated below
    if "capture-method" not in added:
        result.append("capture-method: clipper")
    if "pkos-schema" not in added:
        result.append("pkos-schema: 1")
    if "tags" not in added:
        result.append("tags:")
        result.append('  - "clippings"')
        result.append('  - "x-post"')

    return "\n".join(result)


def parse_args(argv):
    """解析参数。返回 dict；返回 None 表示参数错误（exit 2）。--help 由 main 提前处理。"""
    known = {"--apply", "--write", "--dry", "--min-items"}
    unknown = [a for a in argv if a not in known and not a.lstrip("-").isdigit()]
    if unknown:
        print(f"未知参数: {unknown}\n\n{USAGE}")
        return None

    dry = not any(a in ("--apply", "--write") for a in argv)
    if "--dry" in argv:
        dry = True

    min_items = 10
    for i, a in enumerate(argv):
        if a == "--min-items" and i + 1 < len(argv):
            try:
                min_items = int(argv[i + 1])
            except ValueError:
                print(f"--min-items 需要整数，收到 {argv[i + 1]!r}\n\n{USAGE}")
                return None
    return {"dry": dry, "min_items": min_items}


def load_vault_sources():
    """全库 source 索引 → 入库前去重。

    2026-09-17 事故：缺此检查，导致原件备份区里已入库的 50 件被重复入库 48 件。
    """
    idx = defaultdict(list)
    for root, dirs, files in os.walk(VAULT):
        dirs[:] = [d for d in dirs if d not in {"_PKOS", ".obsidian", ".git"}]
        for fn in files:
            if not fn.endswith(".md"):
                continue
            fp = Path(root) / fn
            try:
                head = fp.read_text(encoding="utf-8", errors="replace")[:1200]
            except Exception:
                continue
            m = re.search(r'^source:\s*"?(.+?)"?\s*$', head, re.M)
            if m and m.group(1).strip():
                idx[m.group(1).strip()].append(str(fp.relative_to(VAULT)))
    return idx


def process_file(p, dry=False, vault_sources=None):
    """Read, fix FM, validate, and move to domain."""
    if is_archived(p):
        return None, f"ARCHIVED_PATH_REFUSED: 原件备份区禁作输入 -> {p}"
    vault_sources = vault_sources or {}
    try:
        t = p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return None, f"READ_ERROR: {e}"

    if not t.startswith("---"):
        return None, "NO_FM"

    e = t.find("\n---", 3)
    if e < 0:
        return None, "NO_CLOSING_DASHES"

    fm = t[3:e]
    body = t[e + 4:].lstrip("\n")

    # Extract source URL for classification
    m_src = re.search(r'^source:\s*(.+)$', fm, re.M)
    src_url = m_src.group(1).strip().strip('"') if m_src else ""

    # 入库前去重：库内已有同 source 条目 → 跳过（不重复入库）
    if src_url and vault_sources.get(src_url):
        return None, f"DUPLICATE: 库内已有同 source 条目 -> {vault_sources[src_url][0]}"

    # Classify domain
    domain = classify_domain(body, p.name)

    # Fix FM
    new_fm = fix_fm(fm, src_url)
    new_fm = re.sub(r'^domain:\s*.+$', f'domain: {domain}', new_fm, flags=re.M)

    if dry:
        # dry-run 不写任何文件（含 staging）
        return domain, None

    # Validate
    staged = STAGING / p.name
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_text("---\n" + new_fm + "\n---\n" + body, encoding="utf-8")

    r = subprocess.run(
        [sys.executable, str(VALIDATE), str(staged)],
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if r.returncode != 0:
        return None, f"VALIDATE_FAIL: {r.stdout[:100]}"

    # Move to domain
    dest = DOMAIN_MAP.get(domain)
    if dest:
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / staged.name
        if target.exists():
            return None, f"CONFLICT: 目标已存在，跳过不覆盖 -> {target.relative_to(VAULT)}"
        target.write_text(staged.read_text(encoding="utf-8"), encoding="utf-8")
        staged.unlink()
        # 原件移入 _rollback，不删除（cron 铁律：vault 内任何删除动作均禁止）
        ROLLBACK.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(ROLLBACK / p.name))

    return domain, None


def main():
    argv = sys.argv[1:]
    if any(a in ("--help", "-h") for a in argv):
        print(USAGE)
        return 0
    args = parse_args(argv)
    if args is None:
        return 2
    dry, min_items = args["dry"], args["min_items"]

    roots = [d for d in INTAKE_DIRS if d.exists()]
    if not roots:
        print(f"收件箱均不存在: {INTAKE_DIRS}")
        return 1

    files = [p for d in roots for p in sorted(d.glob("*.md")) if not is_archived(p)]
    print(f"扫描收件箱: {[str(d) for d in roots]}")
    print(f"Found {len(files)} files（原件备份区已排除，禁作输入: {ARCHIVE}）")
    print(f"Mode: {'DRY-RUN (不写盘)' if dry else 'APPLY (写盘)'}")

    if len(files) < min_items:
        print(f"Below threshold ({min_items}), skipping.")
        return 0

    if not dry:
        STAGING.mkdir(parents=True, exist_ok=True)
        print(f"Processing with min_items={min_items}...")

    vault_sources = load_vault_sources()
    print(f"Vault source index: {len(vault_sources)} 个 source（用于去重）\n")

    ok, skip, errors = 0, 0, []
    for p in sorted(files):
        domain, err = process_file(p, dry=dry, vault_sources=vault_sources)
        if err:
            errors.append((p.name, err))
            skip += 1
        else:
            ok += 1
            print(f"  {'[dry] ' if dry else '✓ '}{p.name[:50]} -> {domain}")

    print(f"\nResults: {ok} ok, {skip} skipped")
    if errors:
        print(f"Skipped ({len(errors)}):")
        for name, err in errors[:10]:
            print(f"  - {name}: {err}")

    if dry:
        print("\n[Dry run] No files written. 加 --apply 才真正写盘。")
        return 0

    # Cleanup staging if all succeeded
    if ok > 0 and not any(e for _, e in errors):
        if STAGING.exists():
            try:
                shutil.rmtree(STAGING)
            except Exception:
                pass

    if ROLLBACK.exists():
        print(f"原件已移入: {ROLLBACK}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
