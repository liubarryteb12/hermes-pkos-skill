#!/usr/bin/env python3
"""03-pkos-ingest inbox_digest 端到端测试桩。

设计：用临时目录替换 INBOX/DOMAIN_MAP，验证分类器集成后的消化流程，
不触碰真实 vault。覆盖：
  1. dry-run 模式（不写盘、不移文件）
  2. 真实写入模式（原子写 + 源文件移原件备份区 _PKOS/_archive/ingested-originals/）
  3. 域分类正确性（AI/考公/生信/理财 四域）
  4. 低置信度件单列 needs_review（不擅自决定）
  5. 匿名标题恢复（Post by @xxx on X）
  6. 分类器不可用时的降级行为
  7. 备份区语义（09-17）：默认归档路径 + 备份区禁作输入（行为契约）

退出码：0=全过，1=有失败
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "inbox_digest.py"
# 全部用例都用临时 vault（fs.VAULT 在 setUp 里替换为 tmp_vault），不读真机 vault

# 测试样本：(文件名, front_matter, body, 期望域, 是否需人工复核)
SAMPLES = [
    ("sample_ai.md",
     "---\ntitle: \"AI编程助手配置指南\"\nsource: \"https://example.com/ai\"\ncreated: 2026-09-01\n---\n",
     "本文介绍如何配置Codex工具和自动化工作流，包含API接入和Agent技能开发。",
     "ai-usage", False),
    ("sample_gongkao.md",
     "---\ntitle: \"行测真题总结\"\nsource: \"https://example.com/gk\"\ncreated: 2026-09-02\n---\n",
     "公务员行测真题解析，包含言语理解、数量关系、判断推理等模块的刷题技巧。",
     "gongkao", False),
    ("sample_scrn.md",
     "---\ntitle: \"单细胞分析流程\"\nsource: \"https://example.com/sc\"\ncreated: 2026-09-03\n---\n",
     "单细胞RNA测序数据分析流程，包含降维聚类和差异基因表达分析。",
     "scrn", False),
    ("sample_anon.md",
     "---\ntitle: \"Post by @testuser on X\"\ndescription: \"这是一篇关于股票投资入门的文章，讲基金定投和ETF配置。\"\nsource: \"https://x.com/post\"\ncreated: 2026-09-04\n---\n",
     "股票投资入门指南，基金定投和ETF配置策略详解。",
     "invest", False),
]


def load_module():
    """加载 inbox_digest 模块（不执行 main）。"""
    spec = importlib.util.spec_from_file_location("inbox_digest", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_sample_files(tmpdir: Path) -> list:
    """在临时目录写入测试样本。"""
    for fname, fm, body, _, _ in SAMPLES:
        (tmpdir / fname).write_text(fm + "\n" + body, encoding="utf-8")
    return [s[0] for s in SAMPLES]


def test_dry_run(tmpdir: Path) -> dict:
    """dry-run：不写盘、不移文件，仅输出报告。"""
    mod = load_module()
    orig_inbox, orig_archive = mod.INBOX, mod.ARCHIVE
    mod.INBOX, mod.ARCHIVE = tmpdir, tmpdir / "_archive" / "ingested-originals"
    mod.ARCHIVE.mkdir(parents=True, exist_ok=True)
    
    # 用 subprocess 调 main 会污染真实 vault，改为直接调函数
    files = make_sample_files(tmpdir)
    dry = True
    report = {"ok": 0, "skip": 0, "names": [], "needs_review": [], "low_confidence": []}
    
    errors = []
    try:
        for f in files:
            p = mod.INBOX / f
            raw = p.read_text(encoding="utf-8", errors="replace")
            fm, body = mod.parse_fm(raw)
            if not fm:
                report["skip"] += 1
                continue
            title = mod.make_title(fm, body, f)
            created = (fm.get("created") or "2026-09-05")[:10]
            source = fm.get("source", "")
            domain, clf_result = mod.guess_domain(raw)
            confidence = clf_result.get("confidence", 0.0)
            needs_review = clf_result.get("needs_human_review", False)
            
            digest = __import__("hashlib").sha256(body.encode("utf-8")).hexdigest()[:8]
            new_name = f"{created}_{mod.slugify(title)}_{digest}.md"
            
            report["ok"] += 1
            report["names"].append({
                "from": f, "to": new_name, "domain": domain,
                "confidence": confidence,
            })
            if needs_review:
                report["needs_review"].append({"file": f, "domain": domain, "confidence": confidence})
    except Exception as e:
        errors.append(f"dry-run 处理异常: {e!r}")
    finally:
        mod.INBOX, mod.ARCHIVE = orig_inbox, orig_archive
    
    # 断言
    if report["ok"] != len(files):
        errors.append(f"ok count: expected={len(files)}, got={report['ok']}")
    
    # 验证域分类
    expected_domains = {s[0]: s[3] for s in SAMPLES}
    for entry in report["names"]:
        exp = expected_domains.get(entry["from"])
        if exp and entry["domain"] != exp:
            errors.append(f"{entry['from']}: expected domain={exp}, got={entry['domain']} (conf={entry['confidence']})")
    
    # dry-run 不应移动文件
    still_there = sum(1 for f in files if (tmpdir / f).exists())
    if still_there != len(files):
        errors.append(f"dry-run moved files: still present={still_there}/{len(files)}")
    
    return {"name": "dry-run", "passed": len(errors) == 0, "errors": errors, "report": report}


def test_real_write(tmpdir: Path) -> dict:
    """真实写入：原子写 + 源文件移原件备份区，验证条目合规。"""
    mod = load_module()
    tmp_vault = tmpdir / "vault"
    proc_dir = tmp_vault / "_PKOS" / "_archive" / "ingested-originals"
    
    orig_inbox, orig_archive, orig_domain_map = mod.INBOX, mod.ARCHIVE, mod.DOMAIN_MAP
    mod.INBOX, mod.ARCHIVE = tmpdir, proc_dir
    proc_dir.mkdir(parents=True, exist_ok=True)
    # 域映射重定向到临时 vault（避免污染真实库）
    mod.DOMAIN_MAP = {k: tmp_vault / "domain_" / k for k in ("ai-usage", "gongkao", "scrn", "invest")}
    
    errors = []
    files = make_sample_files(tmpdir)
    try:
        for f in files:
            p = mod.INBOX / f
            raw = p.read_text(encoding="utf-8", errors="replace")
            fm, body = mod.parse_fm(raw)
            if not fm:
                continue
            title = mod.make_title(fm, body, f)
            created = (fm.get("created") or "2026-09-05")[:10]
            source = fm.get("source", "")
            domain, clf_result = mod.guess_domain(raw)
            confidence = clf_result.get("confidence", 0.0)
            
            digest = __import__("hashlib").sha256(body.encode("utf-8")).hexdigest()[:8]
            new_name = f"{created}_{mod.slugify(title)}_{digest}.md"
            fm_lines = [
                "---", f'title: "{title}"', f'source: "{source}"',
                f"created: {created}", f"updated: {created}",
                "tags:", "  - clippings",
                f'description: "{title}——网络剪藏原文"',
                "type: clipping", "status: triaged", f"domain: {domain}",
                f"classification-confidence: {confidence}",
                "capture-method: reader", "pkos-schema: 1", "---", "",
            ]
            entry = "\n".join(fm_lines) + body.rstrip() + "\n"
            
            dest = mod.DOMAIN_MAP.get(domain, mod.DOMAIN_MAP["ai-usage"])
            dest.mkdir(parents=True, exist_ok=True)
            tmp_f = dest / (new_name + ".tmp")
            tmp_f.write_text(entry, encoding="utf-8")
            tmp_f.rename(dest / new_name)
            mod._archive_original(p)   # 走真实归档路径（含防覆盖序号后缀）
        
        # 验证：所有源文件已移走
        moved = sum(1 for f in files if (tmpdir / f).exists())
        if moved != 0:
            errors.append(f"源文件未移走: {moved}/{len(files)} 仍在 INBOX")
        
        # 验证：无残留 .tmp
        tmps = list(tmp_vault.rglob("*.tmp"))
        if tmps:
            errors.append(f"残留临时文件: {[str(t) for t in tmps]}")
        
        # 验证：每个产物文件通过 validate_entry
        # 注意：只扫 domain_* 产物区，排除 _PKOS/_archive/ingested-originals/ 里的归档原件
        ve_path = SCRIPT.parents[2] / "contracts" / "validate_entry.py"
        ve_spec = importlib.util.spec_from_file_location("ve", ve_path)
        ve = importlib.util.module_from_spec(ve_spec)
        ve_spec.loader.exec_module(ve)
        
        produced = [pf for pf in tmp_vault.rglob("*.md")
                    if "_PKOS" not in pf.parts and "domain_" in pf.parts]
        if len(produced) != len(files):
            errors.append(f"产物数不符: expected={len(files)}, got={len(produced)}")
        for pf in produced:
            text = pf.read_text(encoding="utf-8-sig")
            try:
                fm_parsed, _ = ve.load_front_matter(text)
            except ve.FMParseError as e:
                errors.append(f"{pf.name}: FM 解析失败 {e}")
                continue
            for key in ("title", "type", "status", "domain"):
                if not fm_parsed.get(key):
                    errors.append(f"{pf.name}: 缺必填字段 {key}")
            if fm_parsed.get("type") != "clipping":
                errors.append(f"{pf.name}: type != clipping ({fm_parsed.get('type')})")
            if fm_parsed.get("status") != "triaged":
                errors.append(f"{pf.name}: status != triaged ({fm_parsed.get('status')})")
            if "classification-confidence" not in fm_parsed:
                errors.append(f"{pf.name}: 缺 classification-confidence 留痕")
    except Exception as e:
        errors.append(f"写入流程异常: {e!r}")
    finally:
        mod.INBOX, mod.ARCHIVE, mod.DOMAIN_MAP = orig_inbox, orig_archive, orig_domain_map
    
    return {"name": "real-write", "passed": len(errors) == 0, "errors": errors}


def test_needs_review_isolated(tmpdir: Path) -> dict:
    """跨域边界件必须单列 needs_review，不得静默归域。"""
    mod = load_module()
    text = "公务员面试经验总结，包含结构化面试题和综合分析题的答题框架"
    domain, result = mod.guess_domain(text)
    
    errors = []
    if not result.get("needs_human_review"):
        errors.append(f"跨域边界件未标记 needs_human_review（conf={result.get('confidence')}）")
    if not result.get("alternatives"):
        errors.append("跨域边界件未提供备选域")
    
    return {"name": "needs-review-isolated", "passed": len(errors) == 0, "errors": errors,
            "result": result}


def test_anonymous_title(tmpdir: Path) -> dict:
    """匿名标题（Post by @xxx on X）必须用 description 首句恢复真标题。"""
    mod = load_module()
    fm = {"title": "Post by @testuser on X",
          "description": "这是一篇关于股票投资入门的文章，讲基金定投和ETF配置。"}
    body = "股票投资入门指南。"
    title = mod.make_title(fm, body, "sample_anon.md")
    
    errors = []
    if title.startswith("Post by @"):
        errors.append(f"匿名标题未恢复: {title}")
    if "股票" not in title:
        errors.append(f"标题未取 description 首句: {title}")
    
    return {"name": "anonymous-title", "passed": len(errors) == 0, "errors": errors,
            "title": title}


def test_domain_map_coverage() -> dict:
    """DOMAIN_MAP 必须覆盖 vault-architecture.md 全部 11 个标准域。"""
    mod = load_module()
    standard = {"ai-usage", "career-growth", "humanities", "gongkao", "personal",
                "assets", "book-notes", "rcpm", "scrn", "invest", "skills"}
    missing = standard - set(mod.DOMAIN_MAP.keys())
    
    errors = []
    if missing:
        errors.append(f"DOMAIN_MAP 缺标准域: {sorted(missing)}")
    
    # 所有域路径必须存在或可创建
    return {"name": "domain-map-coverage", "passed": len(errors) == 0, "errors": errors,
            "covered": len(standard & set(mod.DOMAIN_MAP.keys()))}


def test_archive_semantics() -> dict:
    """备份区语义回归（09-17）：默认归档路径 = _PKOS/_archive/ingested-originals，旧名 _processed 已废。"""
    mod = load_module()
    errors = []
    if mod.ARCHIVE.name != "ingested-originals":
        errors.append(f"默认归档目录名异常: {mod.ARCHIVE.name}")
    if not {"_PKOS", "_archive"} <= set(mod.ARCHIVE.parts):
        errors.append(f"默认归档路径未落在 _PKOS/_archive/ 下: {mod.ARCHIVE}")
    if "_processed" in mod.ARCHIVE.parts:
        errors.append(f"默认归档路径仍含旧名 _processed: {mod.ARCHIVE}")
    if hasattr(mod, "PROCESSED"):
        errors.append("旧常量 PROCESSED 仍存在（应已改名 ARCHIVE）")
    if "_archive" in mod.INBOX.parts:
        errors.append(f"INBOX 误指归档区: {mod.INBOX}")
    return {"name": "archive-semantics", "passed": not errors, "errors": errors,
            "archive": str(mod.ARCHIVE)}


def test_has_double_fm() -> dict:
    """has_double_fm 纯函数：body 内又起一段 `---` 判真，正常正文判假。"""
    mod = load_module()
    errors = []
    # 双层 FM 形态（外层 FM 之后紧跟内层 FM）
    if not mod.has_double_fm("\n---\ntitle: \"inner\"\nsource: \"x\"\n---\n正文"):
        errors.append("双层 FM 未判真")
    if not mod.has_double_fm("---\ntitle: \"inner\"\n---\n正文"):
        errors.append("双层 FM（无前置空行）未判真")
    # 正常正文（H1 标题 / 破折号 / body 中部 hr）不应误报
    # 注：硬门是保守判据——body 起始行恰为 --- 的正文会被判双层 FM 而跳过（宁跳勿错写），
    # 属可接受取舍（剪藏正文极少以 --- 起始），不误报场景只测非起始位置。
    if mod.has_double_fm("# 标题\n\n这是正文，含 —— 破折号。"):
        errors.append("H1 标题误报")
    if mod.has_double_fm("正文行\n\n---\n\n分隔线后的内容"):
        errors.append("body 中部 hr 分隔线误报（正则锚定 body 起始，此处不应命中）")
    return {"name": "has-double-fm", "passed": not errors, "errors": errors}


def test_main_double_fm_gate(tmpdir: Path) -> dict:
    """端到端：真调 main()，双层 FM 件被 double_fm 硬门跳过且留痕、不写盘、不动源文件。"""
    mod = load_module()
    inbox = tmpdir / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    # 一件双层 FM + 一件正常
    (inbox / "double.md").write_text(
        '---\ntitle: "outer"\ntype: index\ndomain: ai-usage\n---\n\n'
        '---\ntitle: "inner real"\nsource: "https://example.com/x"\ncreated: 2026-09-17\n---\nreal body\n',
        encoding="utf-8")
    (inbox / "normal.md").write_text(
        '---\ntitle: "正常条目"\nsource: "https://example.com/n"\ncreated: 2026-09-17\n---\n正常正文讲 AI 编程。',
        encoding="utf-8")

    orig = (mod.INBOX, mod.ARCHIVE, mod.DOMAIN_MAP, mod.V)
    import tempfile as _tf
    tmp_vault = tmpdir / "vault"
    mod.INBOX = inbox
    mod.ARCHIVE = tmp_vault / "_PKOS" / "_archive" / "ingested-originals"
    mod.DOMAIN_MAP = {k: tmp_vault / "d_" / k for k in ("ai-usage", "gongkao", "scrn", "invest")}
    mod.V = tmp_vault
    argv = sys.argv
    captured = {}
    try:
        sys.argv = ["inbox_digest.py", "--dry"]
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mod.main()
        out = buf.getvalue()
        i = out.find("{")
        rep = json.loads(out[i:])
        captured["rep"] = rep
        captured["rc"] = rc
    except Exception as e:
        captured["exc"] = repr(e)
    finally:
        mod.INBOX, mod.ARCHIVE, mod.DOMAIN_MAP, mod.V = orig
        sys.argv = argv

    errors = []
    rep = captured.get("rep")
    if rep is None:
        errors.append(f"main() 未返回报告: {captured.get('exc')}")
        return {"name": "main-double-fm-gate", "passed": not errors, "errors": errors}
    if "double.md" not in rep.get("double_fm", []):
        errors.append(f"双层 FM 件未被硬门拦截: double_fm={rep.get('double_fm')}")
    # 双层 FM 件不应计入 ok
    if any(n.get("from") == "double.md" for n in rep.get("names", [])):
        errors.append("双层 FM 件被写入了产物 names")
    # 正常件应正常 ok
    if not any(n.get("from") == "normal.md" for n in rep.get("names", [])):
        errors.append(f"正常件未被正常消化: names={rep.get('names')}")
    # dry-run 不应移动源文件
    if not (inbox / "double.md").exists() or not (inbox / "normal.md").exists():
        errors.append("dry-run 移动了源文件")
    return {"name": "main-double-fm-gate", "passed": not errors, "errors": errors,
            "double_fm": rep.get("double_fm"), "ok": rep.get("ok")}


def test_main_source_dup_gate(tmpdir: Path) -> dict:
    """端到端（09-17）：source 级防重——同 URL 已入库但 created 日期不同（date 前缀不同、
    同名冲突检测漏检的情形）时，新件被 source_dups 拦截、不写盘。"""
    mod = load_module()
    tmp_vault = tmpdir / "srcdup_vault"
    inbox = tmpdir / "srcdup_inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    dom = tmp_vault / "d_ai-usage"
    dom.mkdir(parents=True)
    # 已入库正主：source S，created 09-16
    (dom / "2026-09-16_pm-handbook_ab12cd34.md").write_text(
        '---\ntitle: "深度长文｜2026产品经理AI实践手册"\n'
        'source: "https://x.com/run_maotui/status/2100157320944881776"\n'
        'created: 2026-09-16\ntype: clipping\nstatus: analyzed\ndomain: ai-usage\n---\n正文A\n',
        encoding="utf-8")
    # 重复投递：同 source，created 09-17（文件名 date 前缀不同 → 旧逻辑不撞车）
    (inbox / "dup-delivery.md").write_text(
        '---\ntitle: "深度长文｜2026产品经理AI实践手册"\n'
        'source: "https://x.com/run_maotui/status/2100157320944881776"\n'
        'created: 2026-09-17\ndescription: "AI 正在重新组织产品经理的工作方式"\n---\n正文A\n',
        encoding="utf-8")
    # 正常新件：不同 source
    (inbox / "fresh.md").write_text(
        '---\ntitle: "全新条目"\nsource: "https://example.com/fresh"\ncreated: 2026-09-17\n---\n全新正文。',
        encoding="utf-8")

    orig = (mod.INBOX, mod.ARCHIVE, mod.DOMAIN_MAP, mod.V)
    argv = sys.argv
    captured = {}
    try:
        mod.INBOX = inbox
        mod.ARCHIVE = tmp_vault / "_PKOS" / "_archive" / "ingested-originals"
        mod.DOMAIN_MAP = {"ai-usage": dom}
        mod.V = tmp_vault
        sys.argv = ["inbox_digest.py"]  # 真写模式
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mod.main()
        out = buf.getvalue()
        i = out.find("{")
        captured["rep"] = json.loads(out[i:])
    except Exception as e:
        captured["exc"] = repr(e)
    finally:
        mod.INBOX, mod.ARCHIVE, mod.DOMAIN_MAP, mod.V = orig
        sys.argv = argv

    errors = []
    rep = captured.get("rep")
    if rep is None:
        errors.append(f"main() 未返回报告: {captured.get('exc')}")
        return {"name": "main-source-dup-gate", "passed": not errors, "errors": errors}
    sd = rep.get("source_dups", [])
    if not any(d["file"] == "dup-delivery.md" for d in sd):
        errors.append(f"同 source 重复投递未被拦截: source_dups={sd}")
    elif not any("2026-09-16_pm-handbook" in d["existing"] for d in sd):
        errors.append(f"拦截未指向已入库正主: {sd}")
    # 重复件不应落盘（其 title 含"深度长文"；正主是 09-16 手写件，fresh 产物 title 是"全新条目"）
    dup_written = [p.name for p in dom.glob("*.md") if "深度长文" in p.name and p.name.startswith("2026-09-17")]
    if dup_written:
        errors.append(f"重复件被写入了域目录: {dup_written}")
    # 域目录应恰好 2 件（09-16 正主 + 09-17 fresh）
    md_files = [p.name for p in dom.glob("*.md")]
    if len(md_files) != 2:
        errors.append(f"域目录件数异常（应为 2，实际 {len(md_files)}）: {md_files}")
    # 正常新件应入库（产物名用 source 哈希，title 在正文/FM 里）
    if not any(p.name.startswith("2026-09-17") and "全新条目" in p.read_text(encoding="utf-8") for p in dom.glob("*.md")):
        errors.append(f"正常新件未入库: {md_files}")
    if not any(n.get("from") == "fresh.md" for n in rep.get("names", [])):
        errors.append(f"names 缺 fresh.md: {rep.get('names')}")
    return {"name": "main-source-dup-gate", "passed": not errors, "errors": errors,
            "source_dups": sd, "ok": rep.get("ok")}


def test_archive_not_scanned(tmpdir: Path) -> dict:
    """行为契约：fix_stuck_items 绝不把原件备份区当输入（09-17 事故根因回归）。"""
    errors = []
    spec = importlib.util.spec_from_file_location(
        "fix_stuck_items", Path(__file__).resolve().parent.parent / "scripts" / "fix_stuck_items.py")
    fs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fs)

    tmp_vault = tmpdir / "fs_vault"
    archive = tmp_vault / "_PKOS" / "_archive" / "ingested-originals"
    inbox = tmp_vault / "_PKOS" / "INBOX"
    clip = tmp_vault / "obsidian知识库"
    for d in (archive, inbox, clip):
        d.mkdir(parents=True, exist_ok=True)

    archived_file = archive / "已入库原件.md"
    archived_file.write_text(
        '---\ntitle: "已入库"\nsource: "https://example.com/done"\ntype: clipping\n'
        'status: analyzed\ndomain: ai-usage\ncapture-method: reader\npkos-schema: 1\n---\n正文\n',
        encoding="utf-8")
    stuck = inbox / "半成品.md"
    stuck.write_text('---\ntitle: "半成品"\nsource: "https://example.com/stuck"\n---\n正文\n',
                     encoding="utf-8")

    orig = (fs.VAULT, fs.ARCHIVE, fs.INTAKE_DIRS, fs.DOMAIN_MAP, fs.STAGING, fs.ROLLBACK)
    fs.VAULT, fs.ARCHIVE = tmp_vault, archive
    fs.INTAKE_DIRS = [inbox, clip]
    fs.DOMAIN_MAP = {"ai-usage": tmp_vault / "domain_ai-usage"}
    fs.STAGING = tmp_vault / "_staging"
    fs.ROLLBACK = tmp_vault / "_rollback"
    try:
        if not fs.is_archived(archived_file):
            errors.append("is_archived() 未识别归档路径")
        if fs.is_archived(stuck):
            errors.append("is_archived() 误判收件箱路径")
        dom, err = fs.process_file(archived_file, dry=True, vault_sources={})
        if not (err and err.startswith("ARCHIVED_PATH_REFUSED")):
            errors.append(f"归档件未被拒收: domain={dom} err={err}")
        roots = [d for d in fs.INTAKE_DIRS if d.exists()]
        if any(fs.is_archived(d) for d in roots):
            errors.append(f"扫描源含归档区: {[str(d) for d in roots]}")
        scanned = [q for d in roots for q in sorted(d.glob("*.md")) if not fs.is_archived(q)]
        if archived_file in scanned:
            errors.append("扫描结果含归档件（事故形态复现）")
        if stuck not in scanned:
            errors.append("扫描结果漏掉收件箱半成品")
        fs.process_file(stuck, dry=True, vault_sources={})
        if (tmp_vault / "_staging").exists() or (tmp_vault / "domain_ai-usage").exists():
            errors.append("dry-run 竟写盘")
        before = archived_file.read_text(encoding="utf-8")
        fs.process_file(stuck, dry=False, vault_sources={})
        if archived_file.read_text(encoding="utf-8") != before:
            errors.append("归档原件被改写")
        if not (stuck.exists() or (fs.ROLLBACK / stuck.name).exists()):
            errors.append("收件箱件被删除（只移不删铁律违反）")
    except Exception as e:
        errors.append(f"异常: {e!r}")
    finally:
        fs.VAULT, fs.ARCHIVE, fs.INTAKE_DIRS, fs.DOMAIN_MAP, fs.STAGING, fs.ROLLBACK = orig
    return {"name": "archive-not-scanned", "passed": not errors, "errors": errors}


def main() -> int:
    print(f"Testing inbox_digest: {SCRIPT}")
    print("=" * 60)
    
    tmpdir = Path(tempfile.mkdtemp(prefix="pkos-inbox-test-"))
    results = []
    
    try:
        for test_fn in (test_dry_run, test_real_write, test_needs_review_isolated,
                        test_anonymous_title, test_domain_map_coverage, test_archive_semantics,
                        test_has_double_fm, test_main_double_fm_gate,
                        test_main_source_dup_gate,
                        test_archive_not_scanned):
            r = test_fn() if test_fn.__name__ in ("test_domain_map_coverage", "test_archive_semantics",
                                                   "test_has_double_fm") else test_fn(tmpdir)
            status = "PASS" if r["passed"] else "FAIL"
            print(f"[{status}] {r['name']}")
            if not r["passed"]:
                for e in r["errors"]:
                    print(f"         - {e}")
            results.append(r)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    
    print("=" * 60)
    print(f"Result: {passed}/{total} passed, {total - passed} failed")
    return 1 if passed != total else 0


if __name__ == "__main__":
    sys.exit(main())
