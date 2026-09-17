# 收件箱半成品补救（fix_stuck_items.py）

## 用途

批量处理**收件箱里**残留的半成品剪藏（缺 `type`/`status`/`domain`/`capture-method`/`pkos-schema`），
补全 front matter 后写入目标域目录。

**扫描源 = 收件箱**：`_PKOS/INBOX/` + `obsidian知识库/`（第二 INBOX）。
**绝不扫描** `_PKOS/_archive/ingested-originals/`（原件备份区）——那里每一件都已在库内有对应条目，
扫它等于全量重复入库（2026-09-17 事故：48 件重复入库 + 2 件静默覆盖 + 50 件原件被删）。

## 用法

```bash
cd <PKOS_SKILL_ROOT>
python 03-pkos-ingest/scripts/fix_stuck_items.py            # 默认 dry-run，只报告
python 03-pkos-ingest/scripts/fix_stuck_items.py --apply    # 才真正写盘
python 03-pkos-ingest/scripts/fix_stuck_items.py --help
```

## 安全约束（09-17 事故后加固，逐条对应事故成因）

| 约束 | 事故成因 |
|---|---|
| 未识别参数 → 打印用法 exit 2（`--help` 不再被静默吞掉） | 裸 `sys.argv` 判断把 `--help` 当未知参数忽略后按默认模式真跑 |
| 默认 dry-run，写盘必须显式 `--apply` | 默认即写盘 |
| 入库前查全库 source 去重，命中即跳过 | 无去重检查 |
| 目标已存在 → 报 CONFLICT 跳过，绝不覆盖 | `write_text` 静默覆盖同名条目 |
| 原件移 `_PKOS/_rollback/fix-stuck-<ts>/`，不删除 | `p.unlink()` 删原件 |
| 路径落在备份区 → `ARCHIVED_PATH_REFUSED` 拒收 | 把备份区当输入目录扫 |

## 原子写入顺序（不变）

1. 先写目标域目录（`.tmp` + `rename()` 原子操作）
2. `validate_entry.py` 校验通过
3. **成功后**才把原件移入备份区（只移不删）

**禁止**：先移源文件再写目标 —— 会制造悬空半成品。

## 回归断言（改这个脚本后必跑）

```bash
python tests/run_tests.py                                    # 含 inbox_digest 端到端 + 备份区语义回归
python 03-pkos-ingest/scripts/fix_stuck_items.py --help      # exit 0，打用法
python 03-pkos-ingest/scripts/fix_stuck_items.py --bogus     # exit 2
python 03-pkos-ingest/scripts/fix_stuck_items.py             # 打印 DRY-RUN (不写盘)
```
