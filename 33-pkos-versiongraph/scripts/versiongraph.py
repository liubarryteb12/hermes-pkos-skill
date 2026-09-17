#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""版本 × 代码图 维护编排器（pkos.versiongraph.maintain）

用途：套件每推进一个小版本（a.n.b 的 n 段变化），重建 code-review-graph
      代码图与架构 wiki —— 让 agent 用图导航代替全文读，省 token。

用法:
  python 33-pkos-versiongraph/scripts/versiongraph.py check        # 只读：版本段 + 新鲜度 + 建议
  python 33-pkos-versiongraph/scripts/versiongraph.py apply        # 执行：build 图 + 重建 wiki + 写谱系
  python 33-pkos-versiongraph/scripts/versiongraph.py apply --force     # 忽略版本门，强制重建
  python 33-pkos-versiongraph/scripts/versiongraph.py apply --full      # 全量重解析（非增量）
  python 33-pkos-versiongraph/scripts/versiongraph.py history      # 看版本谱系
  python 33-pkos-versiongraph/scripts/versiongraph.py --help

版本段语义（用户 2026-09-17 定义）:
  a.n.b →  a = 大版本（架构级）· n = 小版本（功能级）· b = 分支更新号（修补级）
  触发门：a 段变化 → 强制全量重建；n 段变化 → 强制重建；b 段变化 → 仅在产物过期时重建

不做（防职责糅杂）:
  - 不改任何 SKILL.md 文本        → 那是 23-pkos-skillopt 的职责
  - 不做 vault 内容体检           → 那是 20-pkos-audit / 17-audit-lint 的职责
  - 不推进版本号本身              → 那是 scripts/version_sync.py 的职责（本单元调用它，不重实现）

退出码: 0 正常（含 skip）/ 2 参数或前置错误 / 3 执行失败
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
GRAPH_DIR = ROOT / ".code-review-graph"
WIKI_DIR = GRAPH_DIR / "wiki"
LEDGER = ROOT / "_ops" / "versiongraph" / "ledger.jsonl"
REGISTRY = ROOT / "pipeline" / "registry.json"

# 代码面扫描根（避开 _PKOS 知识库大目录，保证秒级）
CODE_DIRS = ("scripts", "contracts", "tests", "pipeline", "references", "templates")
SRC_EXTS = (".py", ".json", ".yaml", ".yml")
SKIP_PARTS = frozenset({"__pycache__", ".code-review-graph", "_ops", "_PKOS", "_trash",
                        "_archive", "_snapshots", "_rollback", ".git", "node_modules"})

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)")
LEVEL_LABEL = {"first": "首次", "major": "大版本", "minor": "小版本",
               "patch": "分支更新", "stale": "产物过期", "force": "强制", "skip": "无需"}


def die(msg: str, code: int = 2) -> None:
    print(f"[ERROR] {msg}", file=sys.stderr)
    sys.exit(code)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_semver(s: str) -> tuple[int, int, int]:
    m = SEMVER_RE.match(str(s).strip())
    if not m:
        die(f"版本号无法解析（期望 a.n.b）: {s!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def read_semver() -> str:
    if not REGISTRY.is_file():
        die(f"registry 缺失: {REGISTRY}")
    try:
        data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        die(f"registry.json 解析失败: {exc}")
    ver = data.get("pkos_semver")
    if not ver:
        die("registry.pkos_semver 缺失（版本 SSOT 不在，拒绝猜测）")
    return str(ver)


def find_crg() -> str | None:
    """CRG CLI 定位：PATH 优先，回退 ~/.local/bin（Windows 会话常缺该 PATH）。"""
    hit = shutil.which("code-review-graph")
    if hit:
        return hit
    fallback = Path.home() / ".local" / "bin"
    for name in ("code-review-graph.exe", "code-review-graph.cmd", "code-review-graph"):
        cand = fallback / name
        if cand.is_file():
            return str(cand)
    return None


def iter_code_files():
    for d in CODE_DIRS:
        base = ROOT / d
        if base.is_dir():
            yield from base.rglob("*")
    for base in sorted(ROOT.glob("[0-9][0-9]-pkos-*")):
        if base.is_dir():
            yield from base.rglob("*")


def newest_source_mtime() -> float:
    best = 0.0
    for p in iter_code_files():
        if p.suffix not in SRC_EXTS or any(s in p.parts for s in SKIP_PARTS):
            continue
        try:
            best = max(best, p.stat().st_mtime)
        except OSError:
            continue
    return best


def newest_artifact_mtime() -> tuple[float, float]:
    """返回 (graph.db mtime, wiki mtime)。"""
    db = GRAPH_DIR / "graph.db"
    g_mt = db.stat().st_mtime if db.is_file() else 0.0
    w_mt = 0.0
    if WIKI_DIR.is_dir():
        for p in WIKI_DIR.rglob("*.md"):
            try:
                w_mt = max(w_mt, p.stat().st_mtime)
            except OSError:
                continue
    return g_mt, w_mt


def read_ledger(limit: int = 0) -> list[dict]:
    if not LEDGER.is_file():
        return []
    rows: list[dict] = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # 坏行跳过但不静默：check 会报计数差
    return rows[-limit:] if limit else rows


def decide(force: bool) -> dict:
    semver = read_semver()
    a, n, b = parse_semver(semver)
    ledger = read_ledger()
    src_mt = newest_source_mtime()
    g_mt, w_mt = newest_artifact_mtime()

    info = {
        "semver": semver,
        "segments": {"a": a, "n": n, "b": b},
        "ledger_entries": len(ledger),
        "source_mtime": src_mt,
        "graph_mtime": g_mt,
        "wiki_mtime": w_mt,
        "graph_exists": (GRAPH_DIR / "graph.db").is_file(),
        "wiki_pages": len(list(WIKI_DIR.rglob("*.md"))) if WIKI_DIR.is_dir() else 0,
    }

    if force:
        info.update(level="force", reasons=["--force 指定"])
        return info
    if not ledger:
        info.update(level="first", reasons=["首次维护（谱系为空）"])
        return info

    la, ln, lb = parse_semver(ledger[-1].get("semver", "0.0.0"))
    if (a, n, b) == (la, ln, lb):
        reasons = []
        if not info["graph_exists"]:
            reasons.append("代码图不存在")
        if src_mt > g_mt:
            reasons.append("源码比代码图新")
        if src_mt > w_mt:
            reasons.append("源码比 wiki 新")
        if reasons:
            info.update(level="stale", reasons=reasons)
        else:
            info.update(level="skip", reasons=["版本未变且产物新鲜"])
        return info

    if a != la:
        info.update(level="major", reasons=[f"大版本 {la}→{a}（架构级，强制全量）"])
    elif n != ln:
        info.update(level="minor", reasons=[f"小版本 {ln}→{n}（功能级，强制重建）"])
    else:
        info.update(level="patch", reasons=[f"分支更新 {lb}→{b}"])
    return info


def run_crg(crg: str, args: list[str], timeout: int = 1800) -> tuple[int, str]:
    proc = subprocess.run([crg] + args, capture_output=True, text=True,
                          timeout=timeout, cwd=str(ROOT))
    tail = (proc.stdout or proc.stderr or "").strip().splitlines()
    return proc.returncode, (tail[-1][:160] if tail else "")


def run_crg_stdout(crg: str, args: list[str], timeout: int = 300) -> str:
    """跑 CRG 子命令并返回完整 stdout（用于 architecture 等纯文本输出）。"""
    try:
        proc = subprocess.run([crg] + args, capture_output=True, text=True,
                              timeout=timeout, cwd=str(ROOT))
    except subprocess.TimeoutExpired:
        return ""
    return proc.stdout or ""


def crg_status(crg: str) -> dict:
    try:
        proc = subprocess.run([crg, "status"], capture_output=True, text=True,
                              timeout=300, cwd=str(ROOT))
    except subprocess.TimeoutExpired:
        return {}
    out = proc.stdout or ""
    stats: dict = {}
    for key, label in (("nodes", "Nodes"), ("edges", "Edges"), ("files", "Files")):
        m = re.search(rf"{label}:\s*(\d+)", out)
        if m:
            stats[key] = int(m.group(1))
    m = re.search(r"Last updated:\s*(\S+)", out)
    if m:
        stats["last_updated"] = m.group(1)
    return stats


def run_version_sync_check() -> dict:
    """调用 version_sync.py --check（上下位复用，不重实现版本投影）。"""
    script = ROOT / "scripts" / "version_sync.py"
    if not script.is_file():
        return {"ran": False, "ok": None, "note": "version_sync.py 不存在，跳过"}
    try:
        proc = subprocess.run([sys.executable, str(script), "--check"],
                              capture_output=True, text=True, timeout=120, cwd=str(ROOT))
    except subprocess.TimeoutExpired:
        return {"ran": True, "ok": False, "note": "超时"}
    tail = (proc.stdout or proc.stderr or "").strip().splitlines()
    return {"ran": True, "ok": proc.returncode == 0,
            "note": tail[-1][:160] if tail else ""}


def cmd_check(args: argparse.Namespace) -> int:
    info = decide(args.force)
    label = LEVEL_LABEL.get(info["level"], info["level"])
    needs = info["level"] not in ("skip",)
    info["needs_maintenance"] = needs
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    a, n, b = info["segments"]["a"], info["segments"]["n"], info["segments"]["b"]
    print(f"套件版本    : {info['semver']}   (a={a} 大 · n={n} 小 · b={b} 分支)")
    print(f"谱系记录    : {info['ledger_entries']} 条")
    print(f"代码图      : {'存在' if info['graph_exists'] else '缺失'} · "
          f"{info['graph_mtime'] and datetime.fromtimestamp(info['graph_mtime']).isoformat(timespec='seconds') or '—'}")
    print(f"架构 wiki   : {info['wiki_pages']} 页 · "
          f"{info['wiki_mtime'] and datetime.fromtimestamp(info['wiki_mtime']).isoformat(timespec='seconds') or '—'}")
    print(f"源码最新    : {info['source_mtime'] and datetime.fromtimestamp(info['source_mtime']).isoformat(timespec='seconds') or '—'}")
    print(f"判定        : {label} — {'；'.join(info['reasons'])}")
    print(f"结论        : {'需要维护 → 跑 apply' if needs else '无需维护'}")
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    started = time.time()
    info = decide(args.force)
    label = LEVEL_LABEL.get(info["level"], info["level"])

    if info["level"] == "skip" and not args.force:
        print(f"[SKIP] {label} — {'；'.join(info['reasons'])}")
        print("       （要强制重建加 --force）")
        return 0

    crg = find_crg()
    if crg is None:
        die("code-review-graph CLI 未安装 —— pipx install code-review-graph", 2)

    print(f"[1/5] 版本门: {label} — {'；'.join(info['reasons'])}")

    sync = run_version_sync_check()
    if sync["ran"]:
        print(f"      版本投影 version_sync --check: "
              f"{'一致' if sync['ok'] else '漂移 ⚠（不阻断图重建）'}  {sync['note']}")

    is_git = (ROOT / ".git").is_dir()
    full = args.full or info["level"] == "major" or not is_git
    verb = "build" if full else "update"
    print(f"[2/5] 重建代码图（{verb}{' · 全量重解析' if full else ' · 增量'}）…")
    rc, tail = run_crg(crg, [verb, "--repo", str(ROOT), "-q"])
    if rc != 0:
        print(f"      失败 exit={rc} {tail}", file=sys.stderr)
        return 3

    print("[3/5] 重建社区 wiki …")
    rc_w, tail_w = run_crg(crg, ["wiki", "--repo", str(ROOT), "--force"])
    wiki_ok = rc_w == 0
    if not wiki_ok:
        print(f"      失败 exit={rc_w} {tail_w}", file=sys.stderr)

    print("[4/5] 生成架构快照 …")
    stats = crg_status(crg)
    snapshot = run_crg_stdout(crg, ["architecture", "--repo", str(ROOT)])
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    snap_path = LEDGER.parent / f"architecture-{info['semver']}.md"
    snap_header = (
        "# PKOS 套件架构快照（自动生成，勿手工编辑）\n\n"
        f"> 套件版本：{info['semver']} · 触发：{label} · 生成：{now_iso()}\n"
        f"> 规模：{stats.get('nodes', '?')} 节点 / {stats.get('edges', '?')} 边 / "
        f"{stats.get('files', '?')} 文件 · 图更新：{stats.get('last_updated', '?')}\n"
        "> 手工解读版（社区→目录映射、结论）见 "
        ".code-review-graph/wiki/00-ARCHITECTURE-REPORT.md —— 本快照不覆盖它。\n\n"
    )
    snap_path.write_text(snap_header + snapshot, encoding="utf-8")
    snap_ok = bool(snapshot.strip())

    manual = WIKI_DIR / "00-ARCHITECTURE-REPORT.md"
    graph_db = GRAPH_DIR / "graph.db"
    manual_stale = bool(manual.is_file() and graph_db.is_file()
                        and manual.stat().st_mtime < graph_db.stat().st_mtime)

    elapsed = round(time.time() - started, 1)
    record = {
        "ts": now_iso(),
        "semver": info["semver"],
        "segments": info["segments"],
        "trigger": info["level"],
        "reasons": info["reasons"],
        "version_sync_ok": sync.get("ok"),
        "graph": stats,
        "wiki": {"pages": len(list(WIKI_DIR.rglob("*.md"))) if WIKI_DIR.is_dir() else 0,
                 "regenerated": wiki_ok},
        "snapshot": {"file": snap_path.name, "ok": snap_ok},
        "manual_report_stale": manual_stale,
        "full_rebuild": full,
        "duration_s": elapsed,
    }
    with LEDGER.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(f"[5/5] 谱系已记录 → {LEDGER.relative_to(ROOT)}")
    print(f"      图: {stats.get('nodes', '?')} 节点 / {stats.get('edges', '?')} 边 / "
          f"{stats.get('files', '?')} 文件 · 社区 wiki {record['wiki']['pages']} 页 · 用时 {elapsed}s")
    print(f"      快照: {snap_path.name}")
    if manual_stale:
        print("      ⚠ 手工解读版 00-ARCHITECTURE-REPORT.md 的「图谱版本」字段已落后 → 需人工更新")
    if not wiki_ok:
        return 3
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    rows = read_ledger(limit=args.limit)
    if not rows:
        print("谱系为空（尚未跑过 apply）")
        return 0
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print(f"{'时间':<20} {'版本':<9} {'触发':<10} {'节点':>6} {'边':>7} {'wiki':>5}  理由")
    for r in rows:
        seg = r.get("segments", {})
        ver = r.get("semver", "?")
        g = r.get("graph", {})
        print(f"{r.get('ts','')[:19]:<20} {ver:<9} "
              f"{LEVEL_LABEL.get(r.get('trigger',''), r.get('trigger','')):<10} "
              f"{g.get('nodes','?'):>6} {g.get('edges','?'):>7} "
              f"{r.get('wiki',{}).get('pages','?'):>5}  {'；'.join(r.get('reasons', []))[:40]}"
              f"{'  [' + str(seg.get('a')) + '.' + str(seg.get('n')) + '.' + str(seg.get('b')) + ']' if seg else ''}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="versiongraph",
        description="PKOS 版本 × 代码图 维护编排器：小版本推进时重建代码图与架构 wiki",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="版本段语义: a.n.b → a=大版本(架构) · n=小版本(功能) · b=分支更新号(修补)\n"
               "触发门: a 变→强制全量 · n 变→强制重建 · b 变→仅过期时重建")
    sub = parser.add_subparsers(dest="cmd")

    p_check = sub.add_parser("check", help="只读：版本段 + 产物新鲜度 + 维护建议")
    p_check.add_argument("--force", action="store_true", help="忽略版本门，一律判定为需维护")
    p_check.add_argument("--json", action="store_true", help="JSON 输出")
    p_check.set_defaults(func=cmd_check)

    p_apply = sub.add_parser("apply", help="执行：重建代码图 + 架构 wiki + 写谱系")
    p_apply.add_argument("--force", action="store_true", help="版本未变也强制重建")
    p_apply.add_argument("--full", action="store_true", help="全量重解析（大版本默认全量）")
    p_apply.set_defaults(func=cmd_apply)

    p_hist = sub.add_parser("history", help="查看版本谱系")
    p_hist.add_argument("--limit", type=int, default=20, help="只显示最近 N 条（默认 20）")
    p_hist.add_argument("--json", action="store_true", help="JSON 输出")
    p_hist.set_defaults(func=cmd_history)

    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        build_parser().print_help()
        return 0
    args = build_parser().parse_args(argv)
    if not getattr(args, "func", None):
        build_parser().print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
