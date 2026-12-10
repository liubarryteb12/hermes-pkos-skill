#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gzh_reconcile.py — 公众号五源对账器（capability: pkos.gzh.reconcile）

五源：①成稿目录(workspace/gzh/*/*/文案.md) ②00-文章索引.md ③发表顺序总表.md
      ④published_state.json(已发表终点态账本) ⑤线上草稿箱实测(微信 API)

差异六类，每类配唯一修正动作——本器不只报差异，它解决不对应：
  D1 已发表但账本标草稿箱/待排版  → 账本改 📤已发表
  D2 在草稿箱但账本未标           → 账本改 ✅草稿箱待发(日期)
  D3 幽灵稿（账本标草稿箱、线上两处皆无）→ 账本改 ⚠️线上已无 + 出补导清单
  D4 成稿未上线（账本标待排版/未制作、线上两处皆无）→ 进待导入队列
  D5 孤品（线上有、本地四源全无）  → 标记不删，交人工裁定
  D6 索引节标题篇数 ≠ 该节实际行数 → 改写标题里的数字

用法：
  python gzh_reconcile.py --check                      # 只读出差异单（默认连线上）
  python gzh_reconcile.py --check --json -                # 机器接口：JSON 走 stdout（供门禁调用）
  python gzh_reconcile.py --check --offline <snap.json> # 离线用快照（自测/断网）
  python gzh_reconcile.py --apply [--offline ...]      # 回写账本（先自动备份）
  python gzh_reconcile.py --selftest                   # 夹具自测，不触网

退出码：0 = 无差异（或 apply 成功）；1 = 有未解决差异；2 = 输入缺失/解析失败
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------- 常量与口径

CODE_RE = re.compile(r"(\d{2}-\d{2}-\d{2})")
CELL_SPLIT = re.compile(r"\s*\|\s*")

ST_PUB = "📤已发表"
ST_DRAFT = "✅草稿箱待发"
ST_IMPORTED = "📥已导入"
ST_PENDING = "⬜待排版"
ST_GHOST = "⚠️线上已无"
ST_UNMADE = "⬜未制作"

# 账本状态归一：把索引/总表两种写法映射到同一口径
NORM_STATUS = {
    ST_PUB: "published", "✅ 已发表": "published", "✅已发表": "published",
    ST_DRAFT: "draft", "✅ 草稿箱待发": "draft", "✅草稿箱待发": "draft",
    ST_IMPORTED: "draft", "📥 已导入": "draft",
    ST_PENDING: "pending", "⬜待排版": "pending", "⬜ 待排版": "pending",
    ST_UNMADE: "pending", "⬜未制作": "pending", "⬜ 未制作": "pending",
    ST_GHOST: "ghost", "⚠️ 线上已无": "ghost", "⚠线上已无": "ghost",
    # 索引第三套词汇表：已写/已撰写 = 成稿未上线（与总表 ⬜待排版 同态，非 unknown）
    "✅ 已写": "written", "✅已写": "written",
    "✅ 已撰写": "written", "✅已撰写": "written",
}


def norm_status(raw: str) -> str:
    """剥掉日期括号后归一化状态词。未知状态 → 'unknown'（不擅自改）。"""
    s = re.sub(r"\(\d{4}-\d{2}-\d{2}\)", "", (raw or "").strip())
    s = re.sub(r"\s+", " ", s).strip()
    if s in NORM_STATUS:
        return NORM_STATUS[s]
    s2 = s.replace(" ", "")
    for k, v in NORM_STATUS.items():
        if k.replace(" ", "") == s2:
            return v
    return "unknown"


def strip_code(title: str) -> str:
    return CODE_RE.sub("", title or "", count=1).strip(" ·:：-—")


def norm_title(t: str) -> str:
    """标题归一化：去编码前缀、去转义、全角转半角、去空白与标点，小写。"""
    t = strip_code(t)
    t = t.replace("\\\\/", "").replace("\\/", "").replace("\\", "")
    table = {"（": "(", "）": ")", "：": ":", "，": ",", "？": "?", "！": "!",
             "·": "", "　": "", "/": "", " ": "", "“": "", "”": "", "\"": ""}
    t = t.translate({ord(k): v for k, v in table.items()})
    return re.sub(r"\s", "", t).lower()


# ---------------------------------------------------------------- 五源读取

def src_articles(gzh_root: Path) -> dict:
    """源①：成稿目录。{code: {title, dir, rel}}"""
    out = {}
    if not gzh_root.is_dir():
        return out
    for d in sorted(gzh_root.iterdir()):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        for sub in sorted(d.iterdir()):
            if not sub.is_dir():
                continue
            m = CODE_RE.match(sub.name)
            md = sub / "文案.md"
            if not m or not md.is_file():
                continue
            title = ""
            try:
                head = md.read_text(encoding="utf-8-sig", errors="replace")[:2000]
                h1 = re.search(r"^#\s+(.+)$", head, re.M)
                if h1:
                    title = h1.group(1).strip()
            except OSError:
                pass
            out[m.group(1)] = {
                "title": title,
                "dir": str(sub),
                "rel": f"{d.name}/{sub.name}",
            }
    return out


def _parse_md_rows(path: Path, min_cells: int):
    """通用行解析：返回 [(line_no, cells, raw_line)]，只取以 | 开头且单元格数够的行。"""
    rows = []
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    for i, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if not s.startswith("|"):
            continue
        cells = [c.replace("**", "").strip() for c in s.strip("|").split("|")]
        if len(cells) < min_cells:
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append((i, cells, raw))
    return rows


def src_order(path: Path) -> dict:
    """源③：发表顺序总表。{code: {seq, mu, title, rel, status, raw_status, line}}"""
    out = {}
    if not path.is_file():
        return out
    for line_no, cells, _raw in _parse_md_rows(path, 5):
        m = CODE_RE.fullmatch(cells[1]) or CODE_RE.match(cells[1])
        if not m or len(cells) < 6:
            continue
        out[m.group(1)] = {
            "seq": cells[0], "mu": cells[2], "title": cells[3], "rel": cells[4],
            "raw_status": cells[5], "status": norm_status(cells[5]), "line": line_no,
        }
    return out


def _scan_sections(lines: list) -> list:
    """扫描索引里的 `## 母题 NN：名称（N篇）` 节，统计各节实际数据行数。"""
    sections, cur = [], None
    for i, raw in enumerate(lines, 1):
        hs = re.match(r"^##\s*母题\s*(\d{2})\s*[:：]\s*(.+?)\s*$", raw.strip())
        if hs:
            m2 = re.search(r"[(（](\d+)\s*篇[)）]", hs.group(2))
            cur = {"no": hs.group(1), "line": i,
                   "name": re.sub(r"[(（]\d+\s*篇[)）]", "", hs.group(2)).strip(),
                   "declared": int(m2.group(1)) if m2 else None, "count": 0}
            sections.append(cur)
            continue
        s = raw.strip()
        if not s.startswith("|"):
            continue
        cells = [c.replace("**", "").strip() for c in s.strip("|").split("|")]
        if len(cells) < 4 or all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if cur is not None and CODE_RE.fullmatch(cells[0]):
            cur["count"] += 1
    return sections


def src_index(path: Path) -> tuple:
    """源②：00-文章索引。返回 ({code: {...}}, [节标题记录])"""
    rows = {}
    if not path.is_file():
        return rows, []
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    sections = _scan_sections(lines)
    mu_at = {}
    for k, sec in enumerate(sections):
        end = sections[k + 1]["line"] if k + 1 < len(sections) else len(lines) + 1
        for ln in range(sec["line"], end):
            mu_at[ln] = sec["no"]
    for i, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s.startswith("|"):
            continue
        cells = [c.replace("**", "").strip() for c in s.strip("|").split("|")]
        if len(cells) < 4 or all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        m = CODE_RE.fullmatch(cells[0])
        if not m:
            continue
        rows[m.group(1)] = {
            "title": cells[1], "rel": cells[2], "raw_status": cells[3],
            "status": norm_status(cells[3]), "line": i,
            "mu": mu_at.get(i, m.group(1)[:2]),
        }
    return rows, sections


def src_published(path: Path) -> dict:
    """源④：published_state.json（终点态，只增不删）。返回 {codes:set, norms:set, dates:{}}"""
    if not path.is_file():
        return {"codes": set(), "norms": set(), "dates": {}}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    pub = data.get("published", data) if isinstance(data, dict) else {}
    codes, norms, dates = set(), set(), {}
    for k, v in (pub.items() if isinstance(pub, dict) else []):
        raw = k[6:] if k.startswith("title:") else k
        m = CODE_RE.fullmatch(k)
        if m:
            codes.add(m.group(1))
        n = norm_title(raw)
        if len(n) >= 8:
            norms.add(n)
        if m and isinstance(v, dict) and v.get("date"):
            dates[m.group(1)] = v["date"]
    return {"codes": codes, "norms": norms, "dates": dates}


def src_drafts_offline(path: Path) -> dict:
    """源⑤（离线）：草稿箱快照 JSON。接受 {titles:[...]} / {"drafts":[...]} / [ ... ]"""
    if not path.is_file():
        return {"codes": set(), "norms": set(), "titles": []}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        titles = data.get("titles") or data.get("drafts") or []
    else:
        titles = data
    titles = [t if isinstance(t, str) else (t.get("title") or "") for t in titles]
    codes, norms = set(), set()
    for t in titles:
        m = CODE_RE.match(t.strip())
        if m:
            codes.add(m.group(1))
        n = norm_title(t)
        if len(n) >= 8:
            norms.add(n)
    return {"codes": codes, "norms": norms, "titles": titles}


def src_drafts_live(tools_dir: Path) -> dict:
    """源⑤（线上）：微信 API 拉草稿箱。只读，不改远端。"""
    sys.path.insert(0, str(tools_dir))
    try:
        from wx_api import get_token, list_drafts  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"[reconcile] 无法导入 wx_api({tools_dir}): {exc}")
    r = get_token()
    if not r.get("ok"):
        raise SystemExit(f"[reconcile] 取 token 失败: {str(r.get('error'))[:200]}")
    token = r["token"]
    titles, offset = [], 0
    while True:
        batch = list_drafts(token, offset=offset, count=20)
        items = batch.get("item")
        if items is None:
            raise SystemExit(f"[reconcile] list_drafts 失败@{offset}: {str(batch)[:200]}")
        for d in items:
            try:
                titles.append(d["content"]["news_item"][0].get("title", ""))
            except (KeyError, IndexError, TypeError):
                titles.append("")
        if len(items) < 20 or offset >= 300:
            break
        offset += 20
    codes, norms = set(), set()
    for t in titles:
        m = CODE_RE.match(t.strip())
        if m:
            codes.add(m.group(1))
        n = norm_title(t)
        if len(n) >= 8:
            norms.add(n)
    return {"codes": codes, "norms": norms, "titles": titles}


# ---------------------------------------------------------------- 对账核心

def reconcile(arts, order, index, published, drafts, sections) -> dict:
    """五源交叉 → 差异单。纯函数，便于夹具自测。"""
    diffs = []
    all_codes = set(arts) | set(order) | set(index)

    for code in sorted(all_codes):
        a = arts.get(code)
        o = order.get(code)
        x = index.get(code)
        o_st = o["status"] if o else None
        x_st = x["status"] if x else None
        led = o_st if o_st in ("published", "draft", "pending", "ghost") else x_st
        title = (a or {}).get("title") or (o or {}).get("title") or (x or {}).get("title") or ""
        is_pub = code in published["codes"] or norm_title(title) in published["norms"]
        is_draft = code in drafts["codes"] or norm_title(title) in drafts["norms"]
        rel = (a or {}).get("rel") or (o or {}).get("rel") or (x or {}).get("rel") or ""

        base = {"code": code, "title": title, "rel": rel,
                "ledger": led, "order_line": (o or {}).get("line"),
                "index_line": (x or {}).get("line")}

        if is_pub and led != "published":
            diffs.append({**base, "class": "D1", "sev": "error", "auto": True,
                          "note": "线上已发表，账本未标已发表",
                          "fix": f"总表/索引状态 → {ST_PUB}"})
        elif is_pub and led == "published":
            continue
        elif not is_pub and not is_draft and led == "draft":
            diffs.append({**base, "class": "D3", "sev": "error", "auto": True,
                          "note": "账本标草稿箱待发，但线上草稿箱与已发表两处皆无",
                          "fix": f"状态 → {ST_GHOST} + 出补导清单"})
        elif is_draft and led != "draft":
            diffs.append({**base, "class": "D2", "sev": "warn", "auto": True,
                          "note": "线上草稿箱有，账本未标",
                          "fix": f"总表/索引状态 → {ST_DRAFT}(日期)"})
        elif not is_pub and not is_draft and led == "pending":
            diffs.append({**base, "class": "D4", "sev": "info", "auto": False,
                          "note": "成稿未上线，待导入草稿箱",
                          "fix": "进 15-pkos-gzhpublish 待导入队列"})
        elif led == "unknown":
            diffs.append({**base, "class": "DX", "sev": "warn", "auto": False,
                          "note": f"账本状态词无法识别: {((o or {}).get('raw_status') or (x or {}).get('raw_status'))!r}",
                          "fix": "人工确认后归一"})

    # D5 孤品：线上有编码，本地四源全无
    for code in sorted(drafts["codes"] - all_codes):
        diffs.append({"class": "D5", "sev": "info", "auto": False, "code": code,
                      "title": "", "rel": "", "ledger": None,
                      "order_line": None, "index_line": None,
                      "note": "线上草稿箱有，本地四源皆无对应成稿",
                      "fix": "标记不删，交人工裁定"})

    # D6 索引节标题篇数漂移
    for sec in sections:
        if sec["declared"] is not None and sec["declared"] != sec["count"]:
            diffs.append({"class": "D6", "sev": "warn", "auto": True, "code": f"母题{sec['no']}",
                          "title": sec["name"], "rel": "", "ledger": None,
                          "order_line": None, "index_line": sec["line"],
                          "note": f"节标题声明 {sec['declared']} 篇，实际 {sec['count']} 行",
                          "fix": f"节标题篇数 → {sec['count']}"})

    # D7/D8 账本间行缺失
    for code in sorted(set(order) - set(index)):
        o = order[code]
        diffs.append({"class": "D7", "sev": "warn", "auto": True, "code": code,
                      "title": o["title"], "rel": o["rel"], "ledger": o["status"],
                      "order_line": o["line"], "index_line": None,
                      "raw_status": o["raw_status"],
                      "note": "发表顺序总表有此篇，00-文章索引缺行",
                      "fix": "索引补行"})
    for code in sorted(set(index) - set(order)):
        x = index[code]
        diffs.append({"class": "D8", "sev": "warn", "auto": False, "code": code,
                      "title": x["title"], "rel": x["rel"], "ledger": x["status"],
                      "order_line": None, "index_line": x["line"],
                      "raw_status": x["raw_status"],
                      "note": "00-文章索引有此篇，发表顺序总表缺行",
                      "fix": "总表补行（需先定 # 序号，交 15 处理）"})

    order_of = {"D1": 0, "D3": 1, "D2": 2, "D4": 3, "D5": 4, "D7": 5, "D6": 6, "D8": 7, "DX": 8}
    diffs.sort(key=lambda d: (order_of.get(d["class"], 9), d.get("code", "")))
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "counts": {k: sum(1 for d in diffs if d["class"] == k)
                   for k in sorted({d["class"] for d in diffs})},
        "total": len(diffs),
        "resolved": sum(1 for d in diffs if d["auto"]),
        "need_human": sum(1 for d in diffs if not d["auto"]),
        "sources": {"articles": len(arts), "order": len(order), "index": len(index),
                    "published": len(published["codes"]), "drafts": len(drafts["codes"])},
        "diffs": diffs,
    }


# ---------------------------------------------------------------- 回写账本

def _backup(path: Path, stamp: str) -> Path:
    bak = path.with_name(f"backup_{path.stem}_{stamp}{path.suffix}")
    shutil.copy2(path, bak)
    return bak


def _index_status_word(raw_status: str, today: str) -> str:
    """总表状态词 → 索引状态词（保留原日期，缺则用今天）。"""
    st = norm_status(raw_status)
    m = re.search(r"\((\d{4}-\d{2}-\d{2})\)", raw_status or "")
    d = m.group(1) if m else today
    return {"published": "✅ 已发表", "draft": f"✅ 草稿箱待发({d})",
            "ghost": f"⚠️ 线上已无({d})"}.get(st, "⬜未制作")


def _index_insert_pos(x_lines: list, mu_no: str):
    """索引补行插入位置 = 该母题节最后一条数据行之后。找不到节返回 None。"""
    hdr = None
    for i, raw in enumerate(x_lines):
        if re.match(rf"^##\s*母题\s*{mu_no}\s*[:：]", raw.strip()):
            hdr = i
            break
    if hdr is None:
        return None
    last = None
    for i in range(hdr + 1, len(x_lines)):
        if x_lines[i].strip().startswith("## "):
            break
        s = x_lines[i].strip()
        if s.startswith("|"):
            c = [z.replace("**", "").strip() for z in s.strip("|").split("|")]
            if c and CODE_RE.fullmatch(c[0]):
                last = i
    return (last + 1) if last is not None else None


def set_cell(lines: list, line_no, parser_idx: int, new_val: str) -> bool:
    """替换第 parser_idx 个「解析单元格」（解析器口径 = strip 掉前导/尾随 | 后的编号）。

    偏移必须按该行实际前导管数动态算：索引里存在 `||| code | 标题 | 路径 | 状态 |`
    这类多前导管行，用固定 +1 偏移会把状态词写进标题列。
    """
    if not line_no or line_no > len(lines):
        return False
    parts = lines[line_no - 1].split("|")
    lead = 0
    while lead < len(parts) and not parts[lead].strip():
        lead += 1
    tail = 0
    while tail < len(parts) - lead and not parts[len(parts) - 1 - tail].strip():
        tail += 1
    idx = lead + parser_idx
    if idx >= len(parts) - tail:
        return False
    orig = parts[idx]
    p_lead = orig[:len(orig) - len(orig.lstrip())]
    p_trail = orig[len(orig.rstrip()):]
    parts[idx] = p_lead + new_val + p_trail
    lines[line_no - 1] = "|".join(parts)
    return True


def set_cell_probe(path: Path) -> bool:
    """自测桩：对含多前导管的索引行写状态，断言只改到第 4 格、标题格原样保留。"""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    target = next((i for i, r in enumerate(lines, 1)
                   if re.match(r"^\|+\s*\*{0,2}\d{2}-\d{2}-\d{2}", r)), None)
    if target is None or not set_cell(lines, target, 3, "PROBE"):
        return False
    cells = [c.replace("**", "").strip()
             for c in lines[target - 1].strip("|").split("|")]
    return len(cells) == 4 and cells[3] == "PROBE" and cells[1] == "粗体标题"


def apply_fixes(report: dict, order_path: Path, index_path: Path, stamp: str) -> list:
    """按差异单回写两本账（三阶段）。返回已执行动作清单。"""
    acts = []
    today = datetime.now().strftime("%Y-%m-%d")
    o_new = order_path.read_text(encoding="utf-8-sig").splitlines()
    x_new = index_path.read_text(encoding="utf-8-sig").splitlines()

    # 阶段 1：状态单元格替换（D1/D2/D3）——用原始行号，必须在插行之前
    for d in report["diffs"]:
        if not d["auto"] or d["class"] not in ("D1", "D2", "D3"):
            continue
        cls, code = d["class"], d["code"]
        o_st = {"D1": ST_PUB, "D2": f"{ST_DRAFT}({today})", "D3": f"{ST_GHOST}({today})"}[cls]
        # parser_idx：总表状态=解析单元格 5，索引状态=解析单元格 3
        if d.get("order_line") and set_cell(o_new, d["order_line"], 5, o_st):
            acts.append({"class": cls, "code": code, "action": f"总表状态 → {o_st}"})
        if d.get("index_line"):
            # 按差异类取索引状态词——不可用 o_st 反查（o_st 带日期后缀，查表必 miss）
            x_st = {"D1": "✅ 已发表", "D2": f"✅ 草稿箱待发({today})",
                    "D3": f"⚠️ 线上已无({today})"}[cls]
            if set_cell(x_new, d["index_line"], 3, x_st):
                acts.append({"class": cls, "code": code, "action": f"索引状态 → {x_st}"})

    # 阶段 2：索引补行（D7）——降序插入，避免行号漂移
    ins = []
    for d in report["diffs"]:
        if d["class"] != "D7" or not d["auto"]:
            continue
        pos = _index_insert_pos(x_new, d["code"][:2])
        if pos is None:
            acts.append({"class": "D7", "code": d["code"],
                         "action": "索引补行失败（未找到母题节）"})
            continue
        rel = re.sub(r"[\\/]+", "/", d.get("rel") or "")
        row = (f"| {d['code']} | {d['title']} | {rel} | "
               f"{_index_status_word(d.get('raw_status', ''), today)} |")
        ins.append((pos, d["code"], row))
    for pos, code, row in sorted(ins, key=lambda t: -t[0]):
        x_new.insert(pos, row)
        acts.append({"class": "D7", "code": code, "action": "索引补行"})

    # 阶段 3：重算节标题篇数（插行后口径已变，不用阶段前的 D6 值）
    for sec in _scan_sections(x_new):
        if sec["declared"] is None or sec["declared"] == sec["count"]:
            continue
        raw = x_new[sec["line"] - 1]
        new_raw = re.sub(r"([(（])\d+(\s*篇[)）])",
                         lambda m: f"{m.group(1)}{sec['count']}{m.group(2)}", raw)
        if new_raw != raw:
            x_new[sec["line"] - 1] = new_raw
            acts.append({"class": "D6", "code": f"母题{sec['no']}",
                         "action": f"索引节标题篇数 → {sec['count']}"})

    if acts:
        _backup(order_path, stamp)
        _backup(index_path, stamp)
        order_path.write_text("\n".join(o_new) + "\n", encoding="utf-8-sig")
        index_path.write_text("\n".join(x_new) + "\n", encoding="utf-8-sig")
    return acts


# ---------------------------------------------------------------- 输出

def render_md(report: dict) -> str:
    L = ["# 公众号五源对账报告", "",
         f"> 生成：{report['generated_at']} ｜ 五源：成稿 {report['sources']['articles']} ｜ "
         f"总表 {report['sources']['order']} ｜ 索引 {report['sources']['index']} ｜ "
         f"已发表账本 {report['sources']['published']} ｜ 线上草稿箱 {report['sources']['drafts']}",
         f"> 差异合计 **{report['total']}** 处（可自动修正 {report['resolved']} ／ 需人工 {report['need_human']}）", ""]
    if not report["diffs"]:
        L.append("**五源一致，零差异。**")
        return "\n".join(L)
    titles = {"D1": "D1 已发表但账本未标", "D2": "D2 在草稿箱但账本未标",
              "D3": "D3 幽灵稿（账本标草稿箱·线上已无）", "D4": "D4 成稿未上线",
              "D5": "D5 孤品（线上有·本地无）", "D6": "D6 索引节标题篇数漂移",
              "D7": "D7 索引漏行（总表有·索引无）", "D8": "D8 总表漏行（索引有·总表无）",
              "DX": "DX 状态词无法识别"}
    for cls in ["D1", "D3", "D2", "D4", "D5", "D7", "D6", "D8", "DX"]:
        group = [d for d in report["diffs"] if d["class"] == cls]
        if not group:
            continue
        L += [f"## {titles[cls]}（{len(group)}）", "",
              "| 编码 | 标题 | 处置 |", "|---|---|---|"]
        for d in group:
            L.append(f"| {d['code']} | {(d['title'] or '—')[:38]} | {d['fix']} |")
        L.append("")
    return "\n".join(L)


# ---------------------------------------------------------------- 自测

def selftest() -> int:
    """夹具自测：造一份含 D1/D2/D3/D4/D5/D6 的合成五源，断言分类与回写。"""
    fails = []

    def ck(cond, msg):
        if not cond:
            fails.append(msg)

    arts = {"01-01-01": {"title": "已发表文", "rel": "01-公考面试技巧/01-01-01-x"},
            "02-02-02": {"title": "幽灵文", "rel": "02-生信/02-02-02-x"},
            "03-03-03": {"title": "草稿文", "rel": "03-AI/03-03-03-x"},
            "04-04-04": {"title": "待上线文", "rel": "04-PKOS/04-04-04-x"}}
    order = {"01-01-01": {"seq": "1", "mu": "公考", "title": "已发表文", "rel": "a",
                          "raw_status": ST_DRAFT, "status": "draft", "line": 2},
             "02-02-02": {"seq": "2", "mu": "生信", "title": "幽灵文", "rel": "b",
                          "raw_status": ST_DRAFT, "status": "draft", "line": 3},
             "03-03-03": {"seq": "3", "mu": "AI", "title": "草稿文", "rel": "c",
                          "raw_status": ST_PENDING, "status": "pending", "line": 4},
             "04-04-04": {"seq": "4", "mu": "PKOS", "title": "待上线文", "rel": "d",
                          "raw_status": ST_PENDING, "status": "pending", "line": 5}}
    index = {k: {"title": v["title"], "rel": v["rel"], "raw_status": ST_DRAFT,
                 "status": "draft", "line": i + 10, "mu": "01"}
             for i, (k, v) in enumerate(arts.items())}
    published = {"codes": {"01-01-01"}, "norms": set(), "dates": {}}
    drafts = {"codes": {"03-03-03"}, "norms": set(), "titles": []}
    sections = [{"no": "01", "line": 1, "name": "公考", "declared": 5, "count": 4}]

    rep = reconcile(arts, order, index, published, drafts, sections)
    got = {d["code"]: d["class"] for d in rep["diffs"]}
    ck(got.get("01-01-01") == "D1", f"D1 未识别: {got}")
    ck(got.get("02-02-02") == "D3", f"D3 未识别: {got}")
    ck(got.get("03-03-03") == "D2", f"D2 未识别: {got}")
    ck(got.get("04-04-04") == "D4", f"D4 未识别: {got}")
    ck(got.get("母题01") == "D6", f"D6 未识别: {got}")
    ck(rep["counts"].get("D5", 0) == 0, "D5 误报")

    rep2 = reconcile(arts, order, index, published,
                     {"codes": {"03-03-03", "99-99-99"}, "norms": set(), "titles": []}, sections)
    ck(any(d["class"] == "D5" and d["code"] == "99-99-99" for d in rep2["diffs"]), "D5 未识别")

    # 五源一致 → 只剩 D4（未上线是正常态，不是差异）
    order_ok = {k: {"seq": str(i + 1), "mu": "m", "title": v["title"], "rel": v["rel"],
                    "raw_status": "", "status": st, "line": 20 + i}
                for i, (k, v) in enumerate(arts.items())
                for st in [{"01-01-01": "published", "02-02-02": "draft",
                            "03-03-03": "pending", "04-04-04": "pending"}[k]]}
    index_ok = {k: {"title": v["title"], "rel": v["rel"], "raw_status": "",
                    "status": order_ok[k]["status"], "line": 40 + i, "mu": "01"}
                for i, (k, v) in enumerate(arts.items())}
    rep3 = reconcile(arts, order_ok, index_ok,
                     {"codes": {"01-01-01"}, "norms": set(), "dates": {}},
                     {"codes": {"02-02-02"}, "norms": set(), "titles": []},
                     [{"no": "01", "line": 1, "name": "公考", "declared": 4, "count": 4}])
    ck(rep3["total"] == 2 and all(d["class"] == "D4" for d in rep3["diffs"]),
       f"一致态误报: {rep3['counts']}")

    # 回写：D1 只改状态单元格，行数不变，其它单元格原样
    tmp = Path(__file__).resolve().parent / "_selftest_tmp"
    tmp.mkdir(exist_ok=True)
    op = tmp / "发表顺序总表.md"
    xp = tmp / "00-文章索引.md"
    op.write_text("| # | 编码 | 母题 | 标题 | 本地路径 | 状态 |\n"
                  "|---:|---|---|---|---|---|\n"
                  "| 1 | 01-01-01 | 公考 | 已发表文 | a | ✅草稿箱待发(2026-09-08) |\n",
                  encoding="utf-8-sig")
    xp.write_text("## 母题 01：公考（5篇）\n\n| 编号 | 标题 | 路径 | 状态 |\n|---|---|---|---|\n"
                  "| 01-01-01 | 已发表文 | a | ✅ 草稿箱待发 |\n", encoding="utf-8-sig")
    rep4 = reconcile({"01-01-01": {"title": "已发表文", "rel": "a"}},
                     {"01-01-01": {"seq": "1", "mu": "公考", "title": "已发表文", "rel": "a",
                                   "raw_status": ST_DRAFT, "status": "draft", "line": 3}},
                     {"01-01-01": {"title": "已发表文", "rel": "a", "raw_status": ST_DRAFT,
                                   "status": "draft", "line": 5, "mu": "01"}},
                     published, {"codes": set(), "norms": set(), "titles": []}, sections)
    acts = apply_fixes(rep4, op, xp, "selftest")
    o_after = op.read_text(encoding="utf-8-sig").splitlines()
    x_after = xp.read_text(encoding="utf-8-sig").splitlines()
    ck(len(o_after) == 3, f"回写改了行数: {len(o_after)}")
    ck(ST_PUB in o_after[2], f"总表未改状态: {o_after[2]}")
    ck(o_after[2].count("|") == 7, f"总表单元格结构破坏: {o_after[2]}")
    ck("| a |" in o_after[2], f"路径列被误改: {o_after[2]}")
    ck("已发表" in x_after[4], f"索引未改状态: {x_after[4]}")
    ck("| a |" in x_after[4], f"索引路径列被误改: {x_after[4]}")
    ck(acts, "无动作返回")

    # 三态索引状态词各写各的（D1/D2/D3）——防 o_st 带日期后缀导致查表 miss 落兜底
    for cls_, o_raw, x_expect in [
            ("D1", ST_DRAFT, "✅ 已发表"),
            ("D2", ST_PENDING, "✅ 草稿箱待发"),
            ("D3", ST_DRAFT, "⚠️ 线上已无")]:
        code3 = "05-05-05"
        o3 = {code3: {"seq": "1", "mu": "m", "title": "t", "rel": "r",
                      "raw_status": o_raw, "status": norm_status(o_raw), "line": 3}}
        x3 = {code3: {"title": "t", "rel": "r", "raw_status": o_raw,
                      "status": norm_status(o_raw), "line": 3, "mu": "05"}}
        drafts3 = {"codes": {code3}, "norms": set(), "titles": []} if cls_ == "D2" \
            else {"codes": set(), "norms": set(), "titles": []}
        pubs3 = {"codes": {code3}, "norms": set(), "dates": {}} if cls_ == "D1" \
            else {"codes": set(), "norms": set(), "dates": {}}
        op3 = tmp / f"o_{cls_}.md"
        xp3 = tmp / f"x_{cls_}.md"
        op3.write_text("| # | 编码 | 母题 | 标题 | 本地路径 | 状态 |\n|---:|---|---|---|---|---|\n"
                       f"| 1 | {code3} | m | t | r | {o_raw} |\n", encoding="utf-8-sig")
        xp3.write_text("| 编号 | 标题 | 路径 | 状态 |\n|---|---|---|---|\n"
                       f"| {code3} | t | r | {o_raw} |\n", encoding="utf-8-sig")
        r3 = reconcile({code3: {"title": "t", "rel": "r"}}, o3, x3, pubs3, drafts3, [])
        ck(any(d["class"] == cls_ for d in r3["diffs"]), f"{cls_} 夹具未触发: {r3['counts']}")
        apply_fixes(r3, op3, xp3, "st")
        x3_after = xp3.read_text(encoding="utf-8-sig")
        ck(x_expect in x3_after,
           f"{cls_} 索引状态词错误，期望 {x_expect}，实得: {x3_after.splitlines()[-1]}")

    # D7 回写：索引补行 + 节标题篇数重算（阶段 3）
    op2 = tmp / "发表顺序总表2.md"
    xp2 = tmp / "00-文章索引2.md"
    op2.write_text("| # | 编码 | 母题 | 标题 | 本地路径 | 状态 |\n|---:|---|---|---|---|---|\n"
                   "| 1 | 07-08-01 | 我的AI工作流 | 索引漏行文 | 07-我的AI工作流\\07-08-01-x | 📥已导入(2026-09-18) |\n",
                   encoding="utf-8-sig")
    xp2.write_text("## 母题 07：我的AI工作流（1篇）\n\n| 编号 | 标题 | 路径 | 状态 |\n|---|---|---|---|\n"
                   "| 07-07-01 | 已有文 | 07-我的AI工作流/07-07-01-y | ✅ 草稿箱待发(2026-09-15) |\n",
                   encoding="utf-8-sig")
    rep7b = reconcile(
        {"07-08-01": {"title": "索引漏行文", "rel": "07-我的AI工作流/07-08-01-x"},
         "07-07-01": {"title": "已有文", "rel": "07-我的AI工作流/07-07-01-y"}},
        {"07-08-01": {"seq": "1", "mu": "我的AI工作流", "title": "索引漏行文",
                      "rel": "07-我的AI工作流\\07-08-01-x",
                      "raw_status": ST_IMPORTED + "(2026-09-18)", "status": "draft", "line": 3},
         "07-07-01": {"seq": "2", "mu": "我的AI工作流", "title": "已有文",
                      "rel": "07-我的AI工作流\\07-07-01-y",
                      "raw_status": ST_DRAFT + "(2026-09-15)", "status": "draft", "line": 4}},
        {"07-07-01": {"title": "已有文", "rel": "07-我的AI工作流/07-07-01-y",
                      "raw_status": ST_DRAFT + "(2026-09-15)", "status": "draft",
                      "line": 5, "mu": "07"}},
        published, {"codes": {"07-07-01", "07-08-01"}, "norms": set(), "titles": []},
        [{"no": "07", "line": 1, "name": "我的AI工作流", "declared": 1, "count": 1}])
    ck(any(d["class"] == "D7" and d["code"] == "07-08-01" for d in rep7b["diffs"]),
       f"D7 未识别: {rep7b['counts']}")
    acts7 = apply_fixes(rep7b, op2, xp2, "selftest7")
    x7 = xp2.read_text(encoding="utf-8-sig")
    ck(any(a["class"] == "D7" for a in acts7), f"D7 未执行: {acts7}")
    ck(len(re.findall(r"^\|\s*07-\d{2}-\d{2}\s*\|", x7, re.M)) == 2,
       f"D7 补行数异常: {x7}")
    ck("✅ 草稿箱待发(2026-09-18)" in x7, "D7 补行状态词错误（应保留总表原日期）")
    ck("（2篇）" in x7, f"阶段3 篇数未重算: {x7.splitlines()[0]}")
    ck(op2.read_text(encoding="utf-8-sig").count("\n") == 3, "总表被 D7 误改")

    # 粗体行 + 多前导管行必须能解析（曾因未剥 ** 误判「索引缺行」并补出重复行）
    xb = tmp / "idx_bold.md"
    xb.write_text("## 母题 07：我的AI工作流（1篇）\n\n| 编号 | 标题 | 路径 | 状态 |\n|---|---|---|---|\n"
                  "|||| **07-08-01** | **粗体标题** | **p** | ✅ **已写 (2026-09-17)** |\n",
                  encoding="utf-8-sig")
    rw, _ = src_index(xb)
    ck("07-08-01" in rw, f"粗体行未解析: {list(rw)}")
    ck(rw.get("07-08-01", {}).get("status") == "written",
       f"粗体状态未归一: {rw.get('07-08-01', {}).get('status')!r}")
    # 三前导管行的状态必须写回第 4 格（曾把状态词写进标题列）
    ck(set_cell_probe(xb), "多前导管行 set_cell 偏移错误")

    # 机器接口回归：`--json -` 必须只出 JSON（供 gzh_gate.py 解析），不得混入 Markdown
    (tmp / "发表顺序总表.md").write_text(op2.read_text(encoding="utf-8-sig"), encoding="utf-8")
    (tmp / "00-文章索引.md").write_text(xp2.read_text(encoding="utf-8-sig"), encoding="utf-8")
    mrun = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--check", "--gzh", str(tmp),
         "--offline", str(tmp / "no-such-snap.json"), "--json", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        mj = json.loads(mrun.stdout)
        ck("diffs" in mj and "total" in mj, f"--json - 缺 diffs/total 键: {list(mj)[:6]}")
        ck(not mrun.stdout.lstrip().startswith("#"), "--json - 仍混入 Markdown")
        ck(mrun.returncode in (0, 1), f"--json - 退出码异常: {mrun.returncode}")
    except Exception as e:  # noqa: BLE001
        ck(False, f"--json - 输出非 JSON（{e}）: {mrun.stdout[:200]}")

    for f in tmp.glob("*"):
        f.unlink()
    tmp.rmdir()

    if fails:
        print("SELFTEST FAIL:")
        for f in fails:
            print("  ✗", f)
        return 1
    print("SELFTEST PASS: 6/6 差异类 + 回写结构守恒 + 一致态零误报")
    return 0


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--offline", metavar="SNAP.json")
    ap.add_argument("--gzh", default=None)
    ap.add_argument("--json", dest="json_out", default=None,
                    help="JSON 输出路径；传 `-` 表示 stdout（机器接口，不混 Markdown）")
    ap.add_argument("--md", dest="md_out", default=None)
    args = ap.parse_args()

    if args.selftest:
        return selftest()
    if not (args.check or args.apply):
        ap.print_help()
        return 2

    root = Path(__file__).resolve().parents[2]
    tools = root / "_ops" / "gzh" / "_tools"
    try:
        sys.path.insert(0, str(root / "scripts"))
        import pkos_paths  # type: ignore
        gzh_root = Path(args.gzh) if args.gzh else Path(pkos_paths.get_output_root()) / "gzh"
    except Exception:  # noqa: BLE001
        gzh_root = Path(args.gzh) if args.gzh else root / "workspace" / "gzh"
    if args.gzh:
        gzh_root = Path(args.gzh)

    order_path = gzh_root / "发表顺序总表.md"
    index_path = gzh_root / "00-文章索引.md"
    for p in (order_path, index_path):
        if not p.is_file():
            print(f"[reconcile] 缺账本: {p}")
            return 2

    arts = src_articles(gzh_root)
    order = src_order(order_path)
    index, sections = src_index(index_path)
    published = src_published(tools / "published_state.json")
    if args.offline:
        drafts = src_drafts_offline(Path(args.offline))
    else:
        drafts = src_drafts_live(tools)

    report = reconcile(arts, order, index, published, drafts, sections)
    # 机器接口：`--json -` 时 stdout 只出 JSON，不混 Markdown（供 gzh_gate.py 等调用方解析）
    machine = (args.json_out == "-")
    if not machine:
        print(render_md(report))

    acts = []
    if args.apply:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        acts = apply_fixes(report, order_path, index_path, stamp)
        if not machine:
            print(f"\n[reconcile] APPLY: 执行 {len(acts)} 个动作（备份 stamp={stamp}）")
            for a in acts:
                print(f"  {a['class']} {a['code']}: {a['action']}")
            if report["need_human"]:
                print(f"\n[reconcile] 仍有 {report['need_human']} 处需人工裁定（D4 待导入 / D5 孤品 / DX）")

    if machine:
        out = dict(report)
        if acts:
            out["acts"] = acts
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
        print(f"\n[reconcile] JSON → {args.json_out}")
    if args.md_out:
        Path(args.md_out).write_text(render_md(report), encoding="utf-8")
        print(f"[reconcile] 报告 → {args.md_out}")

    if args.apply:
        return 0
    return 1 if report["total"] else 0


if __name__ == "__main__":
    sys.exit(main())
