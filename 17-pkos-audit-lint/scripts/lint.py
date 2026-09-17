#!/usr/bin/env python3
"""pkos.audit.lint —— v0 audit 基础上的 auto-fix 层（v2.1 轮 12 实现）

规则集（10 类）：
  可 auto-fix（6 类）：
    fm-missing-fields      补 type/status/domain 缺失字段
    fm-default-status      新条目无 status → 默认 triaged
    status-machine         状态机字段错位（仅在 force=true 时回退）
    tag-coverage           强制至少 1 个 tag（无则从 path slug 提取）
    title-recover          标题占位/残缺 → 机械恢复（description 首句 → 正文 H1 →
                           正文首个非空行 → 文件名；X 帖取正文档时加 @作者｜ 前缀）
    domain-normalize       legacy/非法 domain slug → 权威 slug（+ 子域补全）
  仅报告（4 类）：
    dangling-backlinks     悬空双链
    orphan-promotion       零入链条目（建议补双链）
    cross-domain-recommend 跨域关联推荐（消费 MASTER_INDEX）
    status-retrograde-blocked status 倒退被 B1 gate_1 拦下

用法：
  python lint.py --vault <库根> [--mode auto-fix|report-only] [--rules a,b,c] [--dry-run] [--max-fix 100]
  python lint.py --vault <库根> --use-master-index <path/to/MASTER_INDEX.json>   # 消费索引做跨域

产物：
  <out>/YYYY-MM-DD_lint.md（人读报告）
  <out>/YYYY-MM-DD_lint.json（机读：applied/reported/diff 详情）
  auto-fix 时：
    旧 4 类：直接改 front matter（不备份——audit 范式容忍此类批量微改）
    title-recover / domain-normalize：**逐行外科式改写**（只替换目标 key 的行，其余字节不动，
      不经 render_fm 重排）+ **写前备份**到 _PKOS/_rollback/lint-<ts>/<relpath>（只增不覆盖）

退出码：
  0 正常；1 用法/IO 错误；2 vault 不可达。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
_AUDIT_SCRIPTS = _SCRIPTS.parents[1] / "20-pkos-audit" / "scripts"
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("audit", _AUDIT_SCRIPTS / "audit.py")
audit = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(audit)

FRONT_MATTER_RE = re.compile(r"^(---\n)(.*?)(\n---\n)(.*)$", re.S)
VALID_STATES = {"triaged", "analyzed", "polished", "routed", "exported", "published"}
EXCLUDE_DIRS = {"_PKOS", ".staging", "node_modules", ".git", "skills"}

def _load_exempt_dirs(vault: Path | None = None) -> set:
    """R2 豁免区：vault/_PKOS/exempt-zones.json 里登记的目录动态并入排除集（数据驱动，不改词表）。"""
    extra = set()
    try:
        cand = (vault or Path.cwd()) / "_PKOS" / "exempt-zones.json"
        if cand.is_file():
            for z in json.loads(cand.read_text(encoding="utf-8-sig")).get("zones", []):
                extra.add(str(z.get("path", "")).strip())
    except Exception as e:
        import sys
        print(f"[warn] exempt-zones.json 解析失败: {e} —— 豁免区不生效，可能误伤", file=sys.stderr)
    return {e for e in extra if e}


ALL_RULES = [
    "fm-missing-fields", "fm-default-status", "status-machine", "tag-coverage",
    "title-recover", "domain-normalize",
    "dangling-backlinks", "orphan-promotion", "cross-domain-recommend",
    "status-retrograde-blocked",
]
AUTO_FIX_RULES = {"fm-missing-fields", "fm-default-status", "status-machine", "tag-coverage",
                  "title-recover", "domain-normalize"}
REPORT_ONLY_RULES = {"dangling-backlinks", "orphan-promotion", "cross-domain-recommend", "status-retrograde-blocked"}

# ---- title-recover（09-17 收口）----
AUTHOR_RE = re.compile(r"Post by @([A-Za-z0-9_.\-]+)")
PLACEHOLDER_TITLE_RE = re.compile(r"^(Post by @|参考图[:：]?$|Untitled$|无标题$)")
# ---- domain-normalize（09-17 收口）：legacy slug → 权威 slug（SSOT=contracts/vault-architecture.md §3）----
DOMAIN_MIGRATE = {
    "ai-coding": "ai-usage", "ai-art": "ai-usage", "selfhost-net": "ai-usage", "make-money": "ai-usage",
    "hermes-agent": "ai-usage", "obsidian-pkm": "ai-usage", "ai-office": "ai-usage",
    "ai-dev-tools": "ai-usage", "ai-codex": "ai-usage",
    "ai-knowledge": "skills", "books": "book-pdfs", "knowledge-management": "book-notes",
    "learning-method": "book-notes", "productivity": "book-notes",
    "03-个人办事": "personal", "misc": "personal-misc",
}
# ai-usage 下的合法子域（= 02-AI与Codex/使用相关 的一级子目录名，与 classifier.sub_domains 键对齐）
SUBDOMAIN_DIRS = {"01-Codex工具", "02-AI视频与数字人", "03-AI副业与变现", "04-Obsidian与AI",
                  "05-AI基础知识", "06-技术工具", "生图prompt", "_X帖子收藏"}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_fm_block(text: str) -> tuple[dict, str, str] | None:
    m = FRONT_MATTER_RE.match(text)
    if not m:
        return None
    header, fm_block, _, body = m.groups()
    fm = {}
    lines = fm_block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if ":" not in line:
            i += 1
            continue
        k, v = line.split(":", 1)
        key = k.strip()
        val = v.strip()
        # 块式 YAML 列表（v2）：`tags:\n  - a\n  - b`。行式解析会把首行读成空串，
        # 导致 rule_tag_coverage 误判"无 tags"并用文件名切词覆盖整个块（09-13 实损 1483 处）。
        if val == "" and i + 1 < len(lines) and lines[i + 1].lstrip().startswith("- "):
            items = []
            j = i + 1
            while j < len(lines) and lines[j].lstrip().startswith("- "):
                items.append(lines[j].lstrip()[2:].strip().strip('"\''))
                j += 1
            fm[key] = items
            i = j
            continue
        fm[key] = val
        i += 1
    return fm, header, body


def render_fm(fm: dict, header_marker: str, body: str) -> str:
    lines = ["---"]
    for k, v in fm.items():
        lines.append(f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines) + "\n\n" + body.lstrip("\n")


def atomic_write(p: Path, text: str) -> bool:
    try:
        fd, tmp = tempfile.mkstemp(prefix=".lint-", dir=p.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
            return True
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        return False


def patch_fm_keys(text: str, updates: dict[str, str]) -> str | None:
    """逐行外科式改写 front matter：只替换/追加指定 key 的行，其余字节逐字不动。

    为何不用 render_fm：render_fm 会把块式 YAML 列表（tags: /  - a）压成 Python repr、
    丢掉引号与缩进——批量改 domain/title 时这是静默破坏（09-17 事故同源教训）。
    """
    m = FRONT_MATTER_RE.match(text)
    if not m:
        return None
    header, block, sep, body = m.groups()
    done: set[str] = set()
    out: list[str] = []
    for ln in block.splitlines():
        km = re.match(r"^([A-Za-z0-9_.\-]+):", ln)
        if km and km.group(1) in updates:
            out.append(f"{km.group(1)}: {updates[km.group(1)]}")
            done.add(km.group(1))
        else:
            out.append(ln)
    for k, v in updates.items():
        if k not in done:
            out.append(f"{k}: {v}")
    return header + "\n".join(out) + sep + body


def backup_original(vault: Path, target: Path, text: str, stamp: str) -> None:
    """写前备份原件到 _PKOS/_rollback/lint-<stamp>/<relpath>（只增不覆盖）。"""
    try:
        rel = target.relative_to(vault)
    except ValueError:
        rel = Path(target.name)
    dst = vault / "_PKOS" / "_rollback" / f"lint-{stamp}" / rel
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            dst.write_text(text, encoding="utf-8")
    except OSError as e:
        print(f"[warn] 备份失败（跳过该件）: {target} — {e}", file=sys.stderr)


def clean_fm_value(v: str) -> str:
    """剥净 FM 标量的引号/畸形嵌套前缀：`"Post by @x on X"` → `Post by @x on X`；
    `"title: 'Post by @x on X'"` → `Post by @x on X`（库内实存的双层畸形）。"""
    s = (v or "").strip()
    for _ in range(3):
        nxt = s.strip().strip("\"'").strip()
        if nxt.startswith("title:"):
            nxt = nxt[6:].strip().strip("\"'").strip()
        if nxt == s:
            break
        s = nxt
    return s


def _first_sentence(s: str, limit: int = 40) -> str:
    """取首句：压空白、剥装饰符/引号、截到首个句末标点、限长。"""
    s = re.sub(r"\s+", " ", s or "").strip()
    s = s.strip('"\' ')
    for _ in range(2):  # 成对括号只剥配对的，避免 `【万字长文】…` 丢掉前括号
        for a, b in (("「", "」"), ("《", "》"), ("【", "】"), ("(", ")"), ("（", "）")):
            if s.startswith(a) and s.endswith(b) and len(s) > 2:
                s = s[1:-1].strip()
    s = re.sub(r"^[#>\-*\s]+", "", s)
    head = re.split(r"[。！？!?]", s, maxsplit=1)[0].strip() or s
    head = re.sub(r"[，,、；;：:]+$", "", head).strip()
    head = head[:limit].strip()
    # 截断可能正好落在标点上（实测：40 字切在「：」→ 标题以冒号收尾 → 下轮又被判残缺 → 不幂等）
    return re.sub(r"[，,、；;：:\-—]+$", "", head).strip()


def _usable_title(cand: str, old: str) -> bool:
    """候选可用性硬门：太短/仍是占位/像 YAML 键值行/含链接/与原值相同 → 不可用。"""
    c = (cand or "").strip()
    if len(c) < 6:
        return False
    if PLACEHOLDER_TITLE_RE.match(c):
        return False
    if re.match(r"^[A-Za-z][A-Za-z0-9_.\-]*:", c):
        return False
    if "http" in c or "www." in c:
        return False
    if c.endswith(("：", ":", "，", ",", "、", "；", ";", "-", "—")):
        return False
    return c != (old or "").strip()


PIPELINE_STEM_RE = re.compile(r"^(CLIP|METHOD|AN|RT|POL|CASE|NOTE)-|^\d{4}-\d{2}-\d{2}")


def _stem_title(stem: str) -> str:
    """文件名 → 标题：剥 hash/编号前缀；须含中日韩字符且非管线生成名（否则返回空）。"""
    s = re.sub(r"_[0-9a-f]{8}$", "", stem)
    s = re.sub(r"^\d{1,3}[-_]", "", s)
    if not re.search(r"[\u4e00-\u9fff]", s):
        return ""
    if PIPELINE_STEM_RE.match(s) or PLACEHOLDER_TITLE_RE.match(s):
        return ""
    return _first_sentence(s)


def rule_title_recover(target: Path, fm: dict, body: str) -> dict | None:
    """标题占位/残缺 → 机械恢复。

    两条链路（09-17 实测分档）：
      X 帖占位（`Post by @xxx`）：description 首句 → 正文 H1 → 正文首行；取正文档时加 `@作者｜` 前缀
      空/碎片标题：文件名（去 hash/编号）→ description 首句 → 正文 H1 → 正文首行
    候选须过 `_usable_title`；过不了就返回 None（报告里进 needs-manual，不硬改）。
    双层 front matter（body 又以 `---` 起头）属 FM 结构病，不在这里修，单独报。
    """
    ti = clean_fm_value(fm.get("title") or "")
    ok = bool(ti) and not PLACEHOLDER_TITLE_RE.match(ti) and len(ti) >= 4 and not ti.endswith(("：", ":"))
    if ok:
        return None
    if re.match(r"^---\s*\ntitle:", body.lstrip()):
        return {"rule": "title-recover", "path": str(target), "old_title": ti,
                "manual": "双层 front matter（body 又起一段 FM），需人工修 FM 结构"}
    am = AUTHOR_RE.search(ti) or AUTHOR_RE.search(target.stem)
    author = am.group(1) if am else ""
    is_post = bool(am)
    desc = clean_fm_value(fm.get("description") or "")
    cand, src = "", ""
    h1 = re.search(r"^#\s+(.+)$", body, re.M)
    first_line = ""
    for ln in body.splitlines():
        c = _first_sentence(ln)
        if len(c) >= 6 and not c.startswith("!["):
            first_line = c
            break

    def try_set(c, s):
        nonlocal cand, src
        if not cand and _usable_title(c, ti):
            cand, src = c, s

    if is_post:
        if desc and len(desc) >= 8 and not PLACEHOLDER_TITLE_RE.match(desc):
            try_set(_first_sentence(desc), "description")
        if h1:
            try_set(_first_sentence(h1.group(1)), "h1")
        try_set(first_line, "first-line")
    else:
        try_set(_stem_title(target.stem), "filename")
        if desc and len(desc) >= 8 and not PLACEHOLDER_TITLE_RE.match(desc):
            try_set(_first_sentence(desc), "description")
        if h1:
            try_set(_first_sentence(h1.group(1)), "h1")
        try_set(first_line, "first-line")
    if not cand:
        return {"rule": "title-recover", "path": str(target), "old_title": ti,
                "manual": "四级回退全不可用（太短/占位/含链接），需人工起名"}
    if author and src in ("h1", "first-line"):
        cand = f"@{author}｜{cand}"
    return {"rule": "title-recover", "path": str(target), "old_title": ti, "new_title": cand,
            "source": src, "set": {"title": '"' + cand.replace('"', "'") + '"'}}


def rule_domain_normalize(target: Path, fm: dict, vault: Path) -> dict | None:
    """legacy/非法 domain slug → 权威 slug；迁入 ai-usage 时按所在子目录补 classification-sub-domain。"""
    old = (fm.get("domain") or "").strip()
    if not old:
        return None
    try:
        rel = target.relative_to(vault).parts
    except ValueError:
        rel = (target.name,)
    if old == "ai-codex" and "90-归档" in rel:
        new = "archive"
    else:
        new = DOMAIN_MIGRATE.get(old)
    if not new or new == old:
        return None
    updates = {"domain": new}
    sub = ""
    if new == "ai-usage" and len(rel) >= 2 and rel[-2] in SUBDOMAIN_DIRS:
        sub = rel[-2]
        if not (fm.get("classification-sub-domain") or "").strip():
            updates["classification-sub-domain"] = sub
    return {"rule": "domain-normalize", "path": str(target), "old_domain": old, "new_domain": new,
            "sub_domain": sub, "set": updates}


def rule_fm_missing(target: Path, fm: dict, vault: Path | None = None) -> dict | None:
    """补 type/status/domain 缺失字段。"""
    needed = ["type", "status", "domain"]
    missing = [k for k in needed if k not in fm or not fm[k]]
    if not missing:
        return None
    new = dict(fm)
    for k in missing:
        if k == "status":
            new["status"] = "triaged"
        elif k == "type":
            new["type"] = "note"
        elif k == "domain":
            # 从 vault 相对路径首段提取；非 slug 形态一律不写（留给 domain-normalize/人工）
            # 旧式 target.relative_to(parents[-1]) 会取到盘符根 → 写出中文目录名（如 obsidian知识库）
            rel = None
            if vault is not None:
                try:
                    rel = target.relative_to(vault).parts
                except ValueError:
                    rel = None
            head = rel[0] if rel else ""
            new["domain"] = head if re.fullmatch(r"[a-z0-9][a-z0-9-]*", head or "") else "" 
    return {"rule": "fm-missing-fields", "path": str(target), "missing": missing, "applied": new}


def rule_fm_default_status(target: Path, fm: dict) -> dict | None:
    if "status" not in fm or not fm["status"]:
        new = dict(fm)
        new["status"] = "triaged"
        return {"rule": "fm-default-status", "path": str(target), "applied": "status=triaged"}
    return None


def rule_status_machine(target: Path, fm: dict) -> dict | None:
    """若 status 字段值不在 VALID_STATES 中 → 报告（不自动改）。"""
    s = fm.get("status", "")
    if s and s not in VALID_STATES:
        return {"rule": "status-machine", "path": str(target), "current": s, "valid": sorted(VALID_STATES), "auto_fix": False}
    return None


def rule_tag_coverage(target: Path, fm: dict) -> dict | None:
    if "tags" in fm and fm["tags"]:
        return None
    new = dict(fm)
    # 从 path slug 提取
    parts = target.stem.replace("-", " ").replace("_", " ").split()
    new["tags"] = parts[:2] if parts else ["uncategorized"]
    return {"rule": "tag-coverage", "path": str(target), "applied": new["tags"]}


def rule_dangling(audit_data: dict) -> list[dict]:
    return [{"rule": "dangling-backlinks", **d} for d in audit_data.get("dangling", [])]


def rule_orphan(audit_data: dict) -> list[dict]:
    return [{"rule": "orphan-promotion", **o} for o in audit_data.get("orphan_notes", [])]


def rule_cross_domain(audit_data: dict, master_index: dict | None) -> list[dict]:
    if not master_index:
        return []
    # 同 tag 但不同 domain → 跨域候选
    by_tag: dict[str, list[dict]] = {}
    for e in master_index.get("entries", []):
        for t in e.get("tags", []):
            by_tag.setdefault(t, []).append(e)
    recs = []
    for tag, entries in by_tag.items():
        domains = {e["domain"] for e in entries if e.get("domain")}
        if len(domains) > 1:
            recs.append({"rule": "cross-domain-recommend", "tag": tag, "domains": sorted(domains), "count": len(entries)})
    return recs


def rule_retrograde_blocked(audit_data: dict) -> list[dict]:
    """从 audit 数据中识别 status 倒退迹象（v0 audit 不报这个，需 lint 单独识别）。"""
    # 简化：跳过——这是 v2 gate_1 监控项
    return []


def apply_fixes(target: Path, fm: dict, header: str, body: str, applied: dict,
                text: str | None = None, vault: Path | None = None, stamp: str = "") -> bool:
    """根据 applied 规则合并 fm，写回。set 型规则走外科式改写 + 写前备份。"""
    if "set" in applied:
        if text is None:
            return False
        new_text = patch_fm_keys(text, applied["set"])
        if new_text is None or new_text == text:
            return False
        if vault is not None:
            backup_original(vault, target, text, stamp)
        return atomic_write(target, new_text)
    if "missing" in applied:
        new = dict(fm)
        for k, v in applied.items():
            if k in ("missing", "rule", "path", "applied"):
                continue
            new[k] = v
        new_text = render_fm(new, header, body)
    elif applied.get("rule") == "fm-default-status":
        new = dict(fm)
        new["status"] = "triaged"
        new_text = render_fm(new, header, body)
    elif applied.get("rule") == "tag-coverage":
        new = dict(fm)
        new["tags"] = applied["applied"]
        new_text = render_fm(new, header, body)
    else:
        return False
    return atomic_write(target, new_text)


def lint(vault: Path, mode: str, rules: set[str], max_fix: int, dry_run: bool, master_index_path: Path | None) -> dict:
    # R2 豁免区：动态并入 vault/_PKOS/exempt-zones.json 登记的目录
    global EXCLUDE_DIRS
    exempt_dirs = _load_exempt_dirs(vault)
    excl = EXCLUDE_DIRS | exempt_dirs
    # 1. 跑 v0 audit 拿基础数据
    audit_data = audit.audit(vault)
    notes = []  # [(path, fm, header, body, text), ...]
    for p in vault.rglob("*.md"):
        rel_parts = p.relative_to(vault).parts
        if audit.excluded(rel_parts):
            continue
        if exempt_dirs & set(rel_parts):
            continue
        text = p.read_text(encoding="utf-8-sig", errors="replace")
        parsed = parse_fm_block(text)
        if parsed is None:
            continue
        fm, header, body = parsed
        notes.append((p, fm, header, body, text))

    # 2. 加载 MASTER_INDEX（可选）
    master_index = None
    if master_index_path and master_index_path.exists():
        try:
            master_index = json.loads(master_index_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            master_index = None

    # 3. 跑规则
    applied_list: list[dict] = []
    reported_list: list[dict] = []
    fix_count = 0

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for p, fm, header, body, text in notes:
        if fix_count >= max_fix and mode == "auto-fix":
            reported_list.append({"rule": "max-fix-reached", "path": str(p)})
            continue
        # 同一文件的多条规则结果**合并成一次写**：两条规则各自基于同一份 text 改写，
        # 若各写各的，后写者会用陈旧 text 覆盖前者的改动（09-17 自测抓到：title 被 domain 回滚）。
        updates: dict[str, str] = {}
        file_results: list[dict] = []
        for rule in sorted(rules & AUTO_FIX_RULES):
            if rule == "fm-missing-fields":
                r = rule_fm_missing(p, fm, vault)
            elif rule == "fm-default-status":
                r = rule_fm_default_status(p, fm)
            elif rule == "status-machine":
                r = rule_status_machine(p, fm)
            elif rule == "tag-coverage":
                r = rule_tag_coverage(p, fm)
            elif rule == "title-recover":
                r = rule_title_recover(p, fm, body)
            elif rule == "domain-normalize":
                r = rule_domain_normalize(p, fm, vault)
            else:
                r = None
            if not r:
                continue
            if mode != "auto-fix" or dry_run:
                r["dry_run"] = True
                (applied_list if mode == "auto-fix" else reported_list).append(r)
                continue
            if rule == "status-machine":
                r["auto_fix"] = False
                reported_list.append(r)
                continue
            if "set" in r:
                updates.update(r["set"])
                file_results.append(r)
            elif "applied" in r and rule in ("fm-missing-fields", "fm-default-status", "tag-coverage"):
                file_results.append(r)          # 旧 3 类走 render_fm 通道
            else:
                reported_list.append(r)          # manual / 不可修
        if mode != "auto-fix" or dry_run or not file_results:
            continue
        merged_set: dict[str, str] = {}
        legacy: list[dict] = []
        for r in file_results:
            if r.get("set"):
                merged_set.update(r["set"])
            else:
                legacy.append(r)
        wrote = False
        if merged_set:
            # 一次性合并写：同一份 text 上改多个 key，避免后写者回滚前写者
            if apply_fixes(p, fm, header, body, {"set": merged_set}, text=text, vault=vault, stamp=stamp):
                wrote = True
            if legacy:   # render_fm 型规则会重排 FM，与外科改写互斥 → 让位并报告
                for r in legacy:
                    reported_list.append({**r, "deferred": "同文件已有 set 型改写，避免 FM 重排冲突"})
        else:
            for r in legacy:
                if apply_fixes(p, fm, header, body, r):
                    wrote = True
        if wrote:
            applied_list.extend(file_results)
            fix_count += 1
            if fix_count >= max_fix:
                break

    # 4. report-only 规则
    if "dangling-backlinks" in rules:
        reported_list.extend(rule_dangling(audit_data))
    if "orphan-promotion" in rules:
        reported_list.extend(rule_orphan(audit_data))
    if "cross-domain-recommend" in rules:
        reported_list.extend(rule_cross_domain(audit_data, master_index))
    if "status-retrograde-blocked" in rules:
        reported_list.extend(rule_retrograde_blocked(audit_data))
    if "stale-after-expired" in rules:
        for p, fm, header, body, _text in notes:
            r = rule_stale_after(p, fm)
            if r:
                reported_list.append(r)

    return {
        "generated_at": now_iso(),
        "mode": mode,
        "dry_run": dry_run,
        "rules": sorted(rules),
        "applied": applied_list,
        "reported": reported_list,
        "applied_count": len(applied_list),
        "reported_count": len(reported_list),
    }


def render_markdown(result: dict) -> str:
    lines = [f"# PKOS Lint 报告（{result['generated_at']}）", ""]
    lines.append(f"模式: {result['mode']}{' (dry_run)' if result['dry_run'] else ''}")
    lines.append(f"规则: {', '.join(result['rules'])}")
    lines.append("")
    lines.append(f"## 自动修正（{result['applied_count']}）")
    lines.append("")
    for a in result["applied"]:
        lines.append(f"- `{a.get('rule')}`: {a.get('path', '?')}")
        for k, v in a.items():
            if k in ("rule", "path"):
                continue
            lines.append(f"  - {k}: {v}")
    lines.append("")
    lines.append(f"## 报告项（{result['reported_count']}）")
    lines.append("")
    for r in result["reported"]:
        lines.append(f"- `{r.get('rule', '?')}`: {r.get('path', r.get('tag', r.get('src', '?')))}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="lint", description="PKOS v2 audit.lint")
    p.add_argument("--vault", required=True)
    p.add_argument("--mode", default="auto-fix", choices=["auto-fix", "report-only"])
    p.add_argument("--rules", default=",".join(ALL_RULES), help="逗号分隔规则名")
    p.add_argument("--max-fix", type=int, default=100)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--use-master-index", help="MASTER_INDEX.json 路径")
    p.add_argument("--out", default="_PKOS/reports/lint")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    vault = Path(args.vault)
    if not vault.exists() or not vault.is_dir():
        print(f"vault 不可达: {vault}", file=sys.stderr)
        return 2
    rules = set(args.rules.split(","))
    bad = rules - set(ALL_RULES)
    if bad:
        print(f"未知规则: {bad}", file=sys.stderr)
        return 1
    master_p = Path(args.use_master_index) if args.use_master_index else None
    out_dir = vault / args.out if not Path(args.out).is_absolute() else Path(args.out)

    try:
        result = lint(vault, args.mode, rules, args.max_fix, args.dry_run, master_p)
    except OSError as e:
        print(f"IO 错误: {e}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    ts = result["generated_at"].replace(":", "-")
    json_p = out_dir / f"{ts}_lint.json"
    md_p = out_dir / f"{ts}_lint.md"
    json_p.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    md_p.write_text(render_markdown(result), encoding="utf-8")

    if args.json:
        print(json.dumps({
            "applied_count": result["applied_count"],
            "reported_count": result["reported_count"],
            "applied": result["applied"][:20],
            "reported": result["reported"][:20],
        }, ensure_ascii=False, indent=2))
    else:
        print(f"Lint 完成：applied={result['applied_count']} reported={result['reported_count']}")
        print(f"  → {md_p}")
        print(f"  → {json_p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
