# Image API 配置规格（CONFIG-SPEC）

> 本文件供 SKILL.md 链接引用；实际配置模板见 `config.example.json`。

## 配置键

| 键 | 类型 | 说明 |
|---|---|---|
| `base_url` | str | 出图 API 网关地址（如 `http://<LLM_GATEWAY_HOST>:1519/v1`） |
| `api_key_env` | str | 环境变量名（脚本运行时读取，不硬编码） |
| `model` | str | 模型名（如 `sensenova-u1.5-lite` / `gpt-image-2`） |
| `output_dir` | str | 产出落盘目录（本机：`workspace/sensenova-images/`） |
| `negative_prompt` | str | 负向提示词（M05 出图必带负向底座） |

## 安全

- `config.json` 含本机 key，**不进仓库**（.gitignore 覆盖）。
- 发布/移植时只带 `config.example.json`，key 走环境变量。
