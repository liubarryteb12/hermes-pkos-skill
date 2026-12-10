#!/usr/bin/env python3
"""13-pkos-wenzhang-skill 机器质检工具（article_tools.py）

子命令:
  lint   <article.md> [--length long|short|<int>] [--json out.json]   风格/格式机器质检
  stats  <article.md>                                                  统计（供 manifest 组装）
  selftest                                                             正/负 fixture 回归

lint 规则分级（对齐 references/style-rules.md 可确定性校验子集）:
  FAIL（成稿不合格，必须定点修改后重跑，≤2 轮 P-05）:
    L1 段落超长（long>90 字 / short>70 字）
    L2 字数越界（long 1200-4000 / short ≤1000 / int ≤N）
    L3 >2000 字无 ## 小节
    L4 AI 腔黑名单词（本质上/说白了就是/值得注意的是/综上所述/笔者认为/不难看出/希望对大家有帮助/共勉/一起加油/愿你我都能）
    L5 编造案例模式（某公司/某用户/某位朋友/某互联网大厂/某知名企业…）
    L6 「」直角引号
  WARN（进交付汇报，不阻塞）:
    W1 中文语境半角标点（对齐公众号发布审核 BLOCK 项，正文清洗后仍命中才报）
    W2 「母题」（文学语境豁免，交人工裁决）
    W3 破折号 —— >2 次
    W4 「不是…而是」 >1 次
    W5 连续 ≥2 段以「而/然而」开头
    W6 结尾无行动引导 / 引导动作 ≥2 组（只给一个）
    W7 身份式收尾（出现"我是XXX，一个..."类自我介绍）FAIL
  承接契约（09-06 用户裁定）:
    C1 EP01 正文出现「上一篇」（首篇无前文，虚构连载）FAIL
    C2 正文出现【待补：xxx】（素材边界：撑不住就不写，禁占位）FAIL
    C3 承接语境句提到非本篇母题（跨母题承接）FAIL；词表 _PKOS/assets/series-registry.json

失败语义（P-07）: 文件不存在/为空 → stdout {"rejected":true,...} exit 2，不抛裸 traceback。
退出码: lint 0=无 FAIL（WARN 允许）; 1=有 FAIL; 2=拒收。selftest 0=全过 1=有失败。
不变量: 本脚本只读入参文件 + 写 --json 指定输出; 永不写 vault（Hook 3）; 零第三方依赖。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# ---------- 词表（单一来源，style-rules.md 为权威人读版） ----------
AI_BLACKLIST = [
    "本质上", "说白了就是", "简单来说就是", "换句话说", "换个角度看",
    "背后的逻辑是一样的", "值得注意的是", "综上所述", "笔者认为", "不难看出",
    "希望对大家有帮助", "共勉", "一起加油", "愿你我都能",
]
# D3 强调词池（09-17）：my-voice 第五节原「常用强调词」——限量不断供，通胀即报
EMPHASIS_WORDS = ["真正", "本质", "恰恰", "值得", "记住", "其实"]
FAKE_EXAMPLE_RE = re.compile(
    r"某(互联网)?(大厂|公司|企业|用户|位朋友|位读者|团队|机构|品牌|医院|学校)")
DASH = "——"
PENDING_RE = re.compile(r"【待补[:：][^】]*】")

_SERIES_REG_CACHE: dict = {}

def _load_series_registry() -> dict:
    """读 _PKOS/assets/series-registry.json（承接契约词表）；找不到返回 {}（C3 静默跳过）。"""
    if "loaded" in _SERIES_REG_CACHE:
        return _SERIES_REG_CACHE["loaded"]
    import json as _json
    p = Path(__file__).resolve()
    reg = {}
    for _ in range(8):  # 从 scripts/ 往上找套件根
        p = p.parent
        cand = p / "_PKOS" / "assets" / "series-registry.json"
        if cand.is_file():
            try:
                reg = _json.loads(cand.read_text(encoding="utf-8"))
            except ValueError:
                reg = {}
            break
    _SERIES_REG_CACHE["loaded"] = reg
    return reg

def _own_series(fm_head: str) -> str | None:
    """从 front matter 的 title（NN-合集名 EPxx）判定本篇母题编号。"""
    m = re.search(r"(\d{2})-[^\"\n]*?EP\d{2}", fm_head)
    return m.group(1) if m else None
VOICE_BLOCK_RE = re.compile(r"```json voice-overrides\s*\n(.*?)\n```", re.S)
CTA_GROUPS = {
    "comment": ["评论", "留言", "聊聊", "说说你的"],
    "zai": ["在看", "点赞"],
    "forward": ["转发", "分享"],
    "prev": ["上一篇"],
    "group": ["加群"],
    "follow": ["关注"],
}

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
HALF_PUNCT_RE = re.compile(r"([\u4e00-\u9fff])\s*([,;!?])")


def _die(msg: str, code: int = 2) -> None:
    print(json.dumps({"rejected": True, "reason": msg, "v2_failure_mode": "not_found"},
                     ensure_ascii=False))
    sys.exit(code)


def strip_front_matter(text: str) -> str:
    if text.lstrip().startswith("---"):
        parts = re.split(r"^---\s*$", text, flags=re.M)
        # 常见形态: ['', fm, body] 或前导空行
        if len(parts) >= 3:
            # 文章正文里常有 `---` 装饰分隔线（标题区后），body 是 fm 之后的全部——
            # 只取 parts[2] 会把真正文丢掉（09-17 修复：实测 3 篇全中，段落/标题检测全失明）
            return "\n".join(parts[2:]) if len(parts) > 3 else parts[2]
    return text


def clean_body(text: str) -> str:
    """去 markdown 噪声，只留正文语义字符（计数与标点检查共用）。"""
    t = re.sub(r"```.*?```", " ", text, flags=re.S)      # 代码块
    t = re.sub(r"`[^`]*`", " ", t)                        # 行内代码
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)           # 图片
    t = re.sub(r"\[[^\]]*\]\((?:https?|ftp)[^)]*\)", " ", t)  # 外链（保留锚文本）
    t = re.sub(r"https?://\S+", " ", t)                   # 裸 URL
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)   # 标题记号
    t = re.sub(r"^\s*[>\-\*\+]\s+", "", t, flags=re.M)    # 引用/列表记号
    t = re.sub(r"\*\*|__|~~|==", "", t)                   # 强调记号
    return t


def count_words(text: str) -> int:
    """CJK 字 + 非 CJK 词元（英文/数字按词计）。"""
    body = clean_body(text)
    cjk = len(CJK_RE.findall(body))
    latin = len(re.findall(r"[A-Za-z0-9]+(?:[.\-'][A-Za-z0-9]+)*", re.sub(CJK_RE, " ", body)))
    return cjk + latin


def paragraphs(text: str) -> list[str]:
    body = clean_body(strip_front_matter(text))
    paras = []
    for chunk in re.split(r"\n\s*\n", body):
        line = re.sub(r"\s+", "", chunk)
        if len(line) >= 5:  # 忽略装饰性短块（分隔线等）
            paras.append(chunk.strip())
    return paras


def longest_paragraph_len(text: str) -> int:
    return max((count_words(p) for p in paragraphs(text)), default=0)


def _heading_count(text: str) -> int:
    return len(re.findall(r"^\s*##\s", strip_front_matter(text), flags=re.M))


def _ending_window(text: str) -> str:
    paras = paragraphs(text)
    return "".join(paras[-3:]) if paras else ""


def _cta_groups_hit(text: str) -> list[str]:
    window = _ending_window(text)
    return [k for k, kws in CTA_GROUPS.items() if any(w in window for w in kws)]


def _load_polish_rules() -> dict:
    """动态读 06-pkos-polish/references/rules-zh.md 的触发词表（单一真相，E 链路抽检源）。

    只取 R1-R20 负面清单的**词表类**规则；模式类（R1 破折号/R2 排比/R5 否定式）由 W3/D4/W4
    覆盖不在此扫；R21+ 是正面规范/定量红线，语义不同不纳入。文件缺失 → {}（静默跳过）。
    """
    path = Path(__file__).resolve().parents[2] / "06-pkos-polish/references/rules-zh.md"
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    out = {}
    cur = None
    for line in text.splitlines():
        m = re.match(r"^## (R\d+)", line)
        if m:
            cur = m.group(1)
            continue
        if cur and "触发词表" in line:
            seg = line.split("：", 1)[1] if "：" in line else ""
            words = re.findall(r"「([^」]{1,12})」", seg)
            if not words:
                cand = []
                for c in re.split(r"[、；;]", seg):
                    c = re.sub(r"（[^）]*）", "", c).strip().strip("「」")
                    if 1 < len(c) <= 8 and "……" not in c and "连续" not in c and "/" not in c:
                        cand.append(c)
                words = cand
            words = [w for w in dict.fromkeys(words) if 1 < len(w) <= 8 and "……" not in w]
            if words and cur.isdigit() and int(cur) <= 20:
                out[cur] = words
            cur = None  # 每条规则只取第一行触发词表
    return out


def load_voice_overrides(path: Path) -> dict:
    """从 my-voice.md 的 ```json voice-overrides 块读机器阈值（档案即配置）。

    块缺失/非法 → {}（lint 走通用规则），不报错——文风档案允许纯人读版。
    """
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    m = VOICE_BLOCK_RE.search(text)
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def lint(text: str, length: str = "long", overrides: dict | None = None) -> dict:
    """返回 {length, stats, items:[{level,rule,detail}], fails, warnings}。

    overrides（voice-overrides 块）可覆盖: para_cap / dash_max /
    length_ranges{mode:[min,max]}；length 参数与 mode 同名时取区间。
    """
    ov = overrides or {}
    items: list[dict] = []
    def add(level: str, rule: str, detail: str) -> None:
        items.append({"level": level, "rule": rule, "detail": detail})

    body = clean_body(strip_front_matter(text))
    wc = count_words(text)
    longest = longest_paragraph_len(text)
    pending = len(PENDING_RE.findall(body))

    # 段落上限（voice 可覆盖：long 90 / short 70 → para_cap）
    para_cap = int(ov.get("para_cap") or (70 if length == "short" else 90))
    for p in paragraphs(text):
        n = count_words(p)
        if n > para_cap:
            add("FAIL", "L1", f"段落 {n} 字超上限 {para_cap}：{p[:24]}…")

    # 字数区间（voice length_ranges 优先，如 {"matrix": [600,1100]}）
    ranges = ov.get("length_ranges") or {}
    if length in ranges:
        lo, hi = ranges[length]
        if not (int(lo) <= wc <= int(hi)):
            add("FAIL", "L2", f"字数 {wc} 不在 voice 区间 {lo}-{hi}")
    elif length == "short":
        if wc > 1000:
            add("FAIL", "L2", f"短文 {wc} 字 > 1000")
    elif length == "long":
        if not (1200 <= wc <= 4000):
            add("FAIL", "L2", f"长文 {wc} 字不在 1200-4000")
    else:
        try:
            cap = int(length)
            if wc > cap:
                add("FAIL", "L2", f"字数 {wc} 超自定义上限 {cap}")
        except ValueError:
            add("FAIL", "L2", f"length 参数非法: {length}")

    # 小节
    if wc > 2000 and _heading_count(text) == 0:
        add("FAIL", "L3", "超 2000 字但无 ## 小节标题")

    # AI 腔黑名单
    for w in AI_BLACKLIST:
        n = body.count(w)
        if n:
            add("FAIL", "L4", f"AI 腔「{w}」×{n}")

    # 编造案例
    for m in set(FAKE_EXAMPLE_RE.findall(body)) or []:
        pass  # findall 组返回可能为元组，统一用 finditer
    for m in FAKE_EXAMPLE_RE.finditer(body):
        add("FAIL", "L5", f"疑似编造案例「{m.group(0)}」")
        break  # 同类只报一次，定位交给人

    # 直角引号
    if "「" in body or "」" in body:
        add("FAIL", "L6", "出现「」直角引号（统一用“”）")

    # ---- C 系列：承接契约与素材边界（09-06 用户裁定）----
    fm = text[:text.find("## ")] if "## " in text else text[:400]
    ep = re.search(r"EP(\d{2})", fm)
    ep_num = int(ep.group(1)) if ep else None
    own = _own_series(fm)
    # C2 素材边界：成稿零【待补】
    if pending:
        add("FAIL", "C2", f"正文出现 {pending} 处【待补】——素材撑不住的内容写作时即不写，禁止占位（09-06 裁定）")
    # C1 EP01 不得虚构上一篇
    if ep_num == 1 and "上一篇" in body:
        add("FAIL", "C1", "EP01 出现「上一篇」——该母题首篇无前文，不得虚构连载感")
    # C3 跨母题承接：承接语境句里出现非本篇合集的 alias
    reg = _load_series_registry()
    if reg and own:
        hooks = reg.get("hook_markers", [])
        for sent in re.split(r"[。！？\n]", body):
            if not any(h in sent for h in hooks):
                continue
            for num, meta in reg["series"].items():
                if num == own:
                    continue
                for al in meta.get("aliases", []):
                    if al and al in sent:
                        add("FAIL", "C3", f"跨母题承接：本篇属 {own}，承接句「{sent[:28]}…」提到 {num}-{meta['name']}（alias「{al}」）")
                        break

    # ---- WARN ----
    half = HALF_PUNCT_RE.findall(body)
    if half:
        add("WARN", "W1", f"中文语境半角标点 {len(half)} 处（如 …{half[0][0]}{half[0][1]}…）")
    if "母题" in body:
        add("WARN", "W2", "出现「母题」（文学语境豁免，交人工裁决）")
    nd = body.count(DASH)
    dash_cap = int(ov.get("dash_max") or 2)
    if nd > dash_cap:
        add("WARN", "W3", f"破折号 —— {nd} 次 >{dash_cap}")
    nb = len(re.findall(r"不是[^。！？\n]{0,12}而是", body))
    if nb > int(ov.get("notbut_fail_max") or 2):
        add("FAIL", "D4", f"「不是…而是」{nb} 次 >{ov.get('notbut_fail_max') or 2}（强调结构通胀，09-17 裁定）")
    elif nb > 1:
        add("WARN", "W4", f"「不是…而是」{nb} 次 >1")

    # ---- D 系列：信息密度与节奏（09-17 用户裁定三项硬伤的门禁化：
    #      打字机节奏/强调词通胀/节内同构。阈值可被 voice-overrides 覆盖）----
    sent_re = re.compile(r"[。！？!?]")

    def _sent_count(p: str) -> int:
        return len([s for s in sent_re.split(p) if s.strip()])

    def _is_content(p: str) -> bool:
        # 排除标题/表格/列表行——它们天然短，不参与节奏统计
        return not p.lstrip().startswith(("#", "|", "-", ">", "1.", "2.", "3.", "4.", "5.", "6.", "7.", "8.", "9.",
                                          "一、", "二、", "三、", "四、", "五、", "六、", "七、", "八、", "九、", "十、"))

    content_paras = [p for p in paragraphs(text) if _is_content(p)]
    n_content = len(content_paras)
    if n_content >= 6:
        # v3 分档键：mono_ratio_max_<mode> / para_avg_min_<mode> 优先于全局键（节奏随篇幅缩放）
        mono_max = float(ov.get(f"mono_ratio_max_{length}") or ov.get("mono_ratio_max") or 0.35)
        n_mono = sum(1 for p in content_paras
                     if _sent_count(p) <= 1 and count_words(p) <= 60)
        mono_ratio = n_mono / n_content
        if mono_ratio > mono_max:
            add("FAIL", "D1", f"单句成段占比 {mono_ratio:.0%}（{n_mono}/{n_content}）> {mono_max:.0%}"
                f"——打字机节奏，信息被切碎；关键判断句才独立成段")
        avg_len = sum(count_words(p) for p in content_paras) / n_content
        para_avg_min = int(ov.get(f"para_avg_min_{length}") or ov.get("para_avg_min") or 55)
        if avg_len < para_avg_min:
            add("WARN", "D2", f"段均 {avg_len:.0f} 字 < {para_avg_min}——低于信息密度健康线")

    emph_total_max = int(ov.get("emphasis_total_max") or 6)
    emph_each_max = int(ov.get("emphasis_each_max") or 3)
    emph_counts = {w: body.count(w) for w in EMPHASIS_WORDS}
    emph_total = sum(emph_counts.values())
    over_each = {w: n for w, n in emph_counts.items() if n > emph_each_max}
    if emph_total > emph_total_max or over_each:
        detail = f"合计 {emph_total} 次>{emph_total_max}" if emph_total > emph_total_max else \
                 "；".join(f"「{w}」×{n}>{emph_each_max}" for w, n in over_each.items())
        add("FAIL", "D3", f"强调词通胀：{detail}（{','.join(EMPHASIS_WORDS)}）——强调靠证据不靠副词")

    # D5/D6 同构小节与长篇分块——H2 分割必须在 clean_body 之前的原文上做
    # （clean_body 会删标题记号，在其产物上 split("\n## ") 永远只出 1 块 = D5 失明，09-17 修复）
    raw_body = strip_front_matter(text)
    h2_blocks = re.split(r"\n## ", "\n" + raw_body)[1:]
    if len(h2_blocks) >= 4:
        sec_counts = [len([p for p in re.split(r"\n\s*\n", b) if _is_content(p)]) for b in h2_blocks]
        if len(set(sec_counts)) == 1:
            add("WARN", "D5", f"{len(h2_blocks)} 个小节段数完全相同（{sec_counts[0]}）——节内结构同质化，读者可预测性过高")
    # D6 长篇意群分块（09-17 用户裁定：>3500 字必须分块写作，禁薄节/巨节）
    block_min = int(ov.get("longform_block_min") or 3500)
    if wc >= block_min:
        if len(h2_blocks) < 5:
            add("FAIL", "D6", f"长文 {wc} 字仅 {len(h2_blocks)} 个小节 <5——意群分块写作：每块=一个完整论证单元（感受切入→分析→证据→小结）")
        else:
            for b in h2_blocks:
                bwc = count_words(b)
                if bwc > 1500:
                    add("WARN", "D6", f"存在 {bwc} 字巨节（>1500）——再切一块，单节超 1500 字读者必弃")
                    break

    # ---- P 系列：06-polish 规则库抽检（09-17 用户裁定 E 链路接入）----
    # 触发词表动态读自 06-pkos-polish/references/rules-zh.md（单一真相），缺失则跳过；模式类规则（R1/R2/R5）由 W3/D4/W4 覆盖，此处只扫词表类。
    polish_rules = _load_polish_rules()
    if polish_rules:
        p_hits = []
        for rid, words in polish_rules.items():
            for w in words:
                n = body.count(w)
                if n >= 2 and w not in AI_BLACKLIST:  # ≥2 次才报；黑名单已覆盖的不重复报
                    p_hits.append(f"{rid}「{w}」×{n}")
        if p_hits:
            add("WARN", "P", "polish 规则库抽检命中：" + "；".join(p_hits[:4]) +
                (" 等" if len(p_hits) > 4 else "") + " → 按 06-pkos-polish rules-zh 对应条目改写")

    ps = paragraphs(text)
    for i in range(1, len(ps)):
        if (ps[i].lstrip().startswith(("而", "然而")) and
                ps[i - 1].lstrip().startswith(("而", "然而"))):
            add("WARN", "W5", "连续两段以「而/然而」开头")
            break
    hits = _cta_groups_hit(text)
    if ov.get("cta_required") is False:
        pass  # 档案声明 CTA 非硬约束（如矩阵连载文以「下一篇钩子」收尾）
    elif not hits:
        add("WARN", "W6", "结尾未检出行动引导（留言/在看/转发/上一篇/加群…）")
    elif len(hits) >= 2:
        add("WARN", "W6", f"结尾行动引导 {len(hits)} 组（{','.join(hits)}）——只给一个")

    # W7: 禁止身份式收尾（09-20 用户裁定）
    ending = _ending_window(text)
    if re.search(r"我是\s*\w+，?\s*一个", ending):
        add("FAIL", "W7", "结尾出现身份式自我介绍（如'我是XXX，一个...'）——结尾应是行动指令或判断收束，非自我介绍")

    fails = sum(1 for it in items if it["level"] == "FAIL")
    warns = sum(1 for it in items if it["level"] == "WARN")
    return {
        "length": length,
        "stats": {"word_count": wc, "longest_paragraph": longest,
                  "headings": _heading_count(text), "pending_fill": pending},
        "items": items,
        "fails": fails,
        "warnings": warns,
        "pass": fails == 0,
    }


def cmd_lint(args: list[str]) -> int:
    if not args:
        _die("usage: article_tools.py lint <article.md> [--length long|short|matrix|<int>] "
             "[--voice my-voice.md] [--no-voice] [--json out]\n"
             "  默认自动加载套件文风档案 _PKOS/assets/my-voice.md 的阈值（档案即配置）；"
             "--no-voice 强制通用规则。")
    path = Path(args[0])
    if not path.is_file():
        _die(f"file not found: {path}")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if not text.strip():
        _die(f"empty file: {path}")
    length = None
    length_given = False
    out_json = None
    overrides: dict = {}
    voice_used = None
    for i, a in enumerate(args):
        if a == "--length" and i + 1 < len(args):
            length = args[i + 1]
            length_given = True
        elif a == "--voice" and i + 1 < len(args):
            overrides = load_voice_overrides(Path(args[i + 1]))
            voice_used = args[i + 1]
        elif a == "--json" and i + 1 < len(args):
            out_json = args[i + 1]
    # 档案即配置（09-20 修复）：未显式指定 --voice 时自动加载本套件文风档案阈值。
    # 不自动加载会让 para_cap 退回硬编码 90，而正文按档案 130 写 → 全量假 L1 FAIL，
    # 门禁一接上就 76/76 全拒。--no-voice 可强制走通用规则（用于跨档案校验）。
    if not overrides and "--no-voice" not in args:
        canonical = Path(__file__).resolve().parents[2] / "_PKOS" / "assets" / "my-voice.md"
        overrides = load_voice_overrides(canonical)
        voice_used = str(canonical) if overrides else None
    # 显式 --length 优先，未显式指定时才用档案 default_length。
    # （旧逻辑拿 length=="long" 当"未指定"哨兵，导致显式 `--length long` 被 default_length
    #  顶掉成 matrix → 长文被判 600-1100 区间超长，无法显式请求 long。）
    if not length_given:
        length = overrides.get("default_length") or "long"
    report = lint(text, length, overrides)
    report["voice"] = voice_used
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if out_json:
        Path(out_json).write_text(payload, encoding="utf-8")
    print(payload)
    return 0 if report["pass"] else 1


def cmd_stats(args: list[str]) -> int:
    if not args:
        _die("usage: article_tools.py stats <article.md>")
    path = Path(args[0])
    if not path.is_file():
        _die(f"file not found: {path}")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    body = clean_body(strip_front_matter(text))
    print(json.dumps({"word_count": count_words(text),
                      "longest_paragraph": longest_paragraph_len(text),
                      "headings": _heading_count(text),
                      "pending_fill": len(PENDING_RE.findall(body))},
                     ensure_ascii=False))
    return 0


# ---------- selftest fixtures ----------
GOOD_LONG = """---
route_id: RT-20260831-001
---
# 测试好稿

昨晚我把三个月攒下的五十九篇笔记扔给了 Agent，想看看自己到底在重复写什么。它吐出来的分布让我愣了一下，当场把五个文件夹重新归了类。

五十九篇里有二十九篇在写同一件事，占了整整一半。人对自己写过的东西有近因偏差，光靠记忆和翻目录，是看不出这种重复模式的。

Agent 没有这个问题。它一次读完五十九篇，只对文本负责，不会因为哪篇是上周刚写的就多看一眼，也不会被哪个花哨的标题带偏。

## 01 重合度比想象的高

更有意思的是选题的重合度。有八篇在讲同一个工具的不同侧面，有六篇的结论几乎一致，只是把例子换了两轮，连转折的位置都差不多。

这说明我的选题材库里有一个看不见的引力场。每次动笔都觉得这个角度很新，写完回头一看，只是同一块磁铁的另一个面。

看清分布之后，要做的事反而变简单了。把重复的二十九篇归成一条主线，把八篇工具文合成一篇横评，剩下的按时间排成一条进化轨迹。

## 02 归并看增量

归并的标准不写得好坏，而是信息增量。两篇讲同一件事，留下有数字、有踩坑细节的那篇，另一篇只保留一个链接放进附录。

数字是最抗衰减的东西。三周之后我未必记得某篇里的修辞，但“二十九篇里重合二十九篇”这种比例，永远一眼扎眼。

Agent 在这件事里的角色是一面镜子。它不生产判断，也不替我做取舍，只负责把事实摆到一个我自己看不见的角度上，帮我把盲区照亮。

## 03 成本与行动

这也顺带改了我对存档的看法。以前觉得写完就算交付，现在觉得写完只是入库，定期让机器重读一遍，才算把存货盘活。

盘活之后还有第二个好处。老文章里埋的观点被重新翻出来，配合最近的新素材，经常能拼出一篇全新的选题，等于白捡。

整个过程的花费是一杯咖啡钱和三分钟等待。对比它换回来的选题清晰度，这笔账怎么算都划算，值得每月固定跑一次。

你要是也存了一堆写过的东西，不管是一百篇还是五十篇，都可以照这个办法跑一次。重复不可怕，看不见重复才可怕。

工具本身很简单，一个提示词加一份导出文件就够用，难的是面对重合度时愿意下狠手归并，这一步机器替代不了。

你要是也想跑一次，评论区聊聊你猜自己的重合度是多少，我下一篇文章把这套提示词完整放出来。
""" * 2  # 拉长到 long 区间（重复两次，段落结构保持健康节奏）

BAD = """# 测试坏稿

最近很多人在问我一个问题，本质上就是不知道怎么用。说白了就是工具没选对。
值得注意的是，某互联网大厂的做法值得借鉴。综上所述，笔者认为 AI 正在深刻改变世界。
「这个例子」很典型。换句话说，大家都这么干。希望对大家有帮助，共勉。

这是一段超过九十个字的测试段落用来触发段落超长规则这是一段超过九十个字的测试段落用来触发段落超长规则这是一段超过九十个字的测试段落用来触发段落超长规则这是一段超过九十个字的测试段落用来触发段落超长规则。
"""


def cmd_selftest(_args: list[str]) -> int:
    fails: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  :: {detail}"))
        if not cond:
            fails.append(name)

    good = lint(GOOD_LONG, "long")
    check("good fixture: fails==0", good["fails"] == 0, str(good["items"]))
    check("good fixture: word_count in range", 1200 <= good["stats"]["word_count"] <= 4000,
          str(good["stats"]))
    check("good fixture: has CTA", not any(i["rule"] == "W6" for i in good["items"]))

    bad = lint(BAD, "long")
    rules = {i["rule"] for i in bad["items"]}
    check("bad fixture: L1 段落超长命中", "L1" in rules)
    check("bad fixture: L2 字数越界命中", "L2" in rules)
    check("bad fixture: L4 AI腔命中", "L4" in rules)
    check("bad fixture: L5 编造案例命中", "L5" in rules)
    check("bad fixture: L6 直角引号命中", "L6" in rules)
    check("bad fixture: W2 母题不误报", "W2" not in rules)

    mu = lint("这是母题测试。" * 300, "long")
    check("母题 → WARN 非 FAIL", any(i["rule"] == "W2" and i["level"] == "WARN" for i in mu["items"]))

    short_bad = lint("短句测试内容。" * 400, "short")
    check("short 超 1000 字 L2 命中", any(i["rule"] == "L2" for i in short_bad["items"]))

    # 半角标点：清洗后（无代码块/URL）才报
    hp = lint("这段文字里有个半角逗号,应该被检出。" + "正常句子。" * 300, "long")
    check("半角标点 W1 命中", any(i["rule"] == "W1" for i in hp["items"]))
    hp2 = lint("命令写法 `git commit -m \"msg\", 保留` 不该报。\n\n" + "正常句子。" * 300, "long")
    check("行内代码内半角标点不误报", not any(i["rule"] == "W1" for i in hp2["items"]),
          str(hp2["items"]))

    # stats 与 lint 口径一致
    st = {"word_count": count_words(GOOD_LONG)}
    check("stats 口径一致", st["word_count"] == good["stats"]["word_count"])

    # voice overrides：档案阈值生效
    ov = {"para_cap": 110, "dash_max": 10, "length_ranges": {"matrix": [600, 1100]}, "default_length": "matrix"}
    # 构造：一段 96 字（>通用90 误报 / ≤档案110 放行）+ 若干短段凑进 matrix 区间
    big_para = "验证段落上限被档案放宽的测试内容" * 6          # 96 字
    filler = "\n\n".join(["这是矩阵节奏的普通短段落内容。"] * 40)  # 15字×40=600
    tail = "\n\n收尾判断句。评论区聊聊。\n"
    matrix_text = big_para + "\n\n" + filler + tail
    m1 = lint(matrix_text, "matrix", ov)
    m0 = lint(matrix_text, "long", None)
    check("voice para_cap 放宽后 L1 不再误报", not any(i["rule"] == "L1" for i in m1["items"]), str(m1["items"])[:150])
    check("无 overrides 时同文 L1 命中（对照）", any(i["rule"] == "L1" for i in m0["items"]))
    check("voice length_ranges matrix 生效", not any(i["rule"] == "L2" for i in m1["items"]), str(m1["stats"]))
    dash_text = "测试——破折号。" * 5 + "\n\n" + filler + tail   # 5 个破折号
    d1 = lint(dash_text, "long", None)
    d2 = lint(dash_text, "long", ov)
    check("dash_max 覆盖生效（通用报/档案不报）",
          any(i["rule"] == "W3" for i in d1["items"]) and not any(i["rule"] == "W3" for i in d2["items"]),
          f"d1={[i['rule'] for i in d1['items']]} d2={[i['rule'] for i in d2['items']]}")
    check("load_voice_overrides 缺块返回 {}", load_voice_overrides(Path(__file__)) == {})
    # 真实档案文件可读且阈值正确（若存在）
    real_voice = Path(__file__).resolve().parents[2] / "_PKOS" / "assets" / "my-voice.md"
    if real_voice.is_file():
        rov = load_voice_overrides(real_voice)
        check("真实 my-voice.md voice-overrides 可解析", rov.get("para_cap") == 130 and rov.get("dash_max") == 10, str(rov))

    # ---- C 系列：承接契约（09-06 用户裁定）----
    reg = _load_series_registry()
    check("series-registry 可加载且含 07/08/09", bool(reg) and {"07","08","09"} <= set(reg.get("series", {})),
          f"keys={list(reg.get('series', {}).keys())[:5]}")

    fm07 = '---\ntitle: "07-我的AI工作流 EP01：测试"\n---\n\n'
    filler700 = "正常句子内容无违规。\n\n" * 40
    # C1: EP01 + 上一篇
    c1 = lint(fm07 + filler700 + "上一篇我们聊了别的。\n", "matrix", {"length_ranges": {"matrix": [600,1100]}})
    check("C1 EP01含上一篇 FAIL", any(i["rule"] == "C1" for i in c1["items"]))
    c1b = lint(fm07 + filler700 + "上一篇我们聊了别的。\n", "matrix", {"length_ranges": {"matrix": [600,1100]}}) if False else lint(
        '---\ntitle: "07-我的AI工作流 EP02：测试"\n---\n\n' + filler700 + "上一篇我们聊了别的。\n", "matrix", {"length_ranges": {"matrix": [600,1100]}})
    check("C1 EP02 不误报", not any(i["rule"] == "C1" for i in c1b["items"]))
    # C2: 正文待补
    c2 = lint(fm07 + filler700 + "【待补：某数字】\n", "matrix", {"length_ranges": {"matrix": [600,1100]}})
    check("C2 正文待补 FAIL", any(i["rule"] == "C2" for i in c2["items"]))
    # C3: 承接句提到别的母题 alias（本篇 07，用 08 的 alias「两万 Star」）
    c3 = lint(fm07 + filler700 + "下一篇我们接着说：一个月新建的 AI 仓库谁拿走了两万 Star。\n", "matrix", {"length_ranges": {"matrix": [600,1100]}})
    check("C3 承接句跨母题 FAIL", any(i["rule"] == "C3" for i in c3["items"]), str(c3["items"])[:150])
    c3b = lint(fm07 + filler700 + "第二大脑这个词来自国外。\n", "matrix", {"length_ranges": {"matrix": [600,1100]}})
    check("C3 非承接句提及 alias 不误报", not any(i["rule"] == "C3" for i in c3b["items"]))
    c3c = lint('---\ntitle: "07-我的AI工作流 EP02：测试"\n---\n\n' + filler700 + "上一篇我们讲了四层架构的三层。\n", "matrix", {"length_ranges": {"matrix": [600,1100]}})
    check("C3 同母题承接不误报", not any(i["rule"] == "C3" for i in c3c["items"]))

    # D 系列：信息密度与节奏（09-17 用户裁定）
    frag = "---\ntitle: t\n---\n\n" + "一句话十个字。\n\n" * 12
    d1 = lint(frag, "short")
    check("D1 单句成段占比 FAIL", any(i["rule"] == "D1" for i in d1["items"]), str(d1["items"])[:120])
    d3t = ("---\ntitle: t\n---\n\n真正的东西很简单。\n\n其实你没看到。真正的问题在于它本质上变了。"
           "其实我也想说真正有效的办法。其实记住一点就够。\n\n其实再来一条。真正最后一句话。\n")
    d3 = lint(d3t, "short")
    check("D3 强调词通胀 FAIL", any(i["rule"] == "D3" for i in d3["items"]),
          str([i for i in d3["items"] if i["rule"] == "D3"])[:150])
    d4t = "---\ntitle: t\n---\n\n不是A而是B。不是C而是D。不是E而是F。\n\n" + "正常内容用来凑长度。\n\n" * 30
    d4 = lint(d4t, "long")
    check("D4 不是而是>2 FAIL", any(i["rule"] == "D4" for i in d4["items"]))
    ok4 = "---\ntitle: t\n---\n\n不是A而是B。后面接正常长度的内容，展开说两句话，构成一个正常段落。\n\n" + "正常内容用来凑长度，这段只说一件事，不影响节奏统计。\n\n" * 20
    ok4r = lint(ok4, "long")
    check("D4 ≤2 次不误报", not any(i["rule"] == "D4" for i in ok4r["items"]),
          str([i for i in ok4r["items"] if i["rule"] == "D4"]))

    # D6 长篇意群分块（>3500 字）
    big = fm07 + "正文填充段落讲一件具体的事并给出数字证据。\n\n" * 200
    d6 = lint(big, "long")
    check("D6 长文无分块 FAIL", any(i["rule"] == "D6" for i in d6["items"]),
          str([i for i in d6["items"] if i["rule"] == "D6"])[:120])
    check("D6 长文阈值不误伤中篇", not any(i["rule"] == "D6" for i in ok4r["items"]))

    # P 系列：polish 规则库抽检（动态读 rules-zh，存在才测）
    pr = _load_polish_rules()
    check("polish 规则库可加载且含 R3/R7", ("R3" in pr and "R7" in pr) if pr else True,
          f"keys={list(pr)[:8]}")
    if pr:
        pfix = "---\ntitle: t\n---\n\n" + "这个平台给创作者赋能，是效率抓手。\n\n还有一个赋能点藏在后台。它的抓手在细节里。\n\n" + "正常内容凑长度。\n\n" * 10
        pr_lint = lint(pfix, "short")
        check("P 抽检命中 WARN", any(i["rule"] == "P" for i in pr_lint["items"]),
              str([i for i in pr_lint["items"] if i["rule"] == "P"])[:150])
        check("P 抽检 good fixture 不误报", not any(i["rule"] == "P" for i in good["items"]))

    # W7 系列：身份式收尾检测（09-20 用户裁定）
    w7_bad = "---\ntitle: t\n---\n\n" + "这是总结性文字。\n\n我是伍六七，一个热爱分享的工具人，希望能帮到大家。\n"
    w7_bad_lint = lint(w7_bad, "short")
    check("W7 身份式收尾 FAIL", any(i["rule"] == "W7" for i in w7_bad_lint["items"]),
          str([i for i in w7_bad_lint["items"] if i["rule"] == "W7"])[:150])
    w7_ok = "---\ntitle: t\n---\n\n" + "这是总结性文字。\n\n照着做就行，有问题评论区聊。\n"
    w7_ok_lint = lint(w7_ok, "short")
    check("W7 正常结尾不误报", not any(i["rule"] == "W7" for i in w7_ok_lint["items"]))

    print(f"\narticle_tools selftest: {len(fails)} failures")
    return 0 if not fails else 1


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("lint", "stats", "selftest"):
        print("available: lint, stats, selftest")
        return 4
    cmd = sys.argv[1]
    return {"lint": cmd_lint, "stats": cmd_stats, "selftest": cmd_selftest}[cmd](sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
