# i18n-review-workbench

**[English](./README.md) | 简体中文**

一个**零依赖**、面向 **AI 协作**的通用本地化与交互式网页审阅工作台，适用于所有使用键值 JSON 语言文件的游戏、Mod 与应用程序。

完全基于 **Python 3 标准库** + **原生 HTML/CSS/JS** 构建——无需 `pip install`、无需 `npm install`、无需打包构建。

> **需要 AI Agent 操作规范或二次开发指南？** 请查阅 [AGENTS.md](./AGENTS.md)。

---

## 核心特性

- **项目无关、配置驱动**：通过 `config.json` 即可接入任意 JSON 本地化项目（`source_json`、`sync_targets`、自定义模块分簇、术语分类、校验正则、可选元数据头键等）。
- **零明文安全鉴权**：内置加盐 `PBKDF2-HMAC-SHA256` + 一次性随机数 **SCRAM 挑战应答**登录验证（`data/auth.json` 不存储明文密码，纯 HTTP 环境下无需 `crypto.subtle` 也能正常运行），并配有 CSRF 自定义校验头（`X-I18N-WB: 1`）与单 IP 限流（10 分钟内失败 5 次触发 HTTP 429）。
- **IPv4 + IPv6 双栈服务**：同时支持本机访问（`127.0.0.1`）、局域网及外网/手机端审阅（`--host ::`）。
- **移动端优先的交互界面**：原生可滑动 `<dialog>` 侧边栏抽屉、容器查询堆叠式术语卡片、`100dvh` 与安全区适配、`44px` 触控热区、兼容输入法组合的 `Ctrl+Enter` 快速通过并跳转下一条、跟随系统的深浅色主题，以及 HTTP 剪贴板回退。
- **严格的格式与术语校验**：
  - 位置占位符（`{0}`、`{1}`）校验，并支持可选跳过附着于英文单词后的复数后缀占位符（例如 `item{1}`）。
  - 命名公式/模板占位符（`{BaseRate}`）一致性校验。
  - `\n` 换行符数量精确校验、布局符号缺失警告（`·`、`›`、`✓`、`▶`、`×`、`→`、`★`），以及拼接片段首尾空格检查。
  - 术语表与参考词典差异检测（支持 `forbidden` 禁用词告警与参考译文精确比对）。
- **保序原子同步导出**：导出纯净 UTF-8（无 BOM）JSON，严格保留源文件的键顺序与大小写区分（例如 `"10 min"` 与 `"10 Min"`）；校验异常、未翻译或标记保留原文（`keep_en`）的条目会自动安全回退为空串 `""`。
- **AI 友好的 CLI 工具链**：支持参考词典提取（`.po`、扁平 `.json`、Godot 4 `.pck` / 内嵌 PE32+ `.exe`）、项目初始化与自动分簇切分、附带术语提示的分批导出、校验合并，以及既有译文质量与术语审计。

---

## 快速上手（30 秒演示）

仓库 `examples/` 目录下内置了纯虚构的 UI 演示文本（不含任何真实游戏数据）：

```bash
# 1. 使用 config.example.json 初始化演示审阅进度与术语表
python scripts/init_project.py --glossary-template examples/sample_glossary.json

# 2. 启动本地工作台并自动在浏览器打开
python server.py --host 127.0.0.1 --port 18765 --open
```

首次启动会自动生成一个随机访问密码，并仅在终端**显示一次**（磁盘 `data/auth.json` 仅保存加盐 PBKDF2-SHA256 SCRAM 校验哈希）。

如需交互式重设自己的密码（输入不回显，至少 8 位）：

```bash
python server.py --set-password
```

---

## 接入你自己的项目

1. 复制示例配置 `config.example.json` 为 `config.json`（已被 `.gitignore` 忽略）：
   ```bash
   cp config.example.json config.json
   ```
2. 编辑 `config.json`：
   - `source_json`：源语言 JSON 文件路径（例如 `en.json`）。
   - `sync_targets`：每次同步时原子写入的目标文件路径列表（例如仓库语言文件 + 实机应用/Mod 目录）。
   - `export_meta_fields`：导出 JSON 顶部写入的元数据键（例如 `{"_language": "简体中文", "_translators": "YourName"}`）。设为空对象 `{}` 可完全禁用元数据键注入。
   - `validation`：自定义占位符正则、命名占位符正则、是否允许省略附着复数后缀、布局符号列表与首尾空格校验开关。
   - `keep_original_patterns` / `keep_original_exact`：必须保留原文（导出为 `""`）的正则或字面量。
   - `glossary_kinds`：术语表视图与筛选下拉框动态显示的术语分类。
   - `modules`：可选的关键词模块/小簇划分规则（留空时自动使用内置 6 模块通用分类器）。
3. *（可选）* 从已有的 `.po`、扁平 `.json` 或 Godot 4 `.pck` / `.exe` 中提取参考词典：
   ```bash
   python scripts/extract_reference.py --po path/to/zh_CN.po
   # 或：
   python scripts/extract_reference.py --json path/to/ref_dict.json
   # 或：
   python scripts/extract_reference.py --godot-exe path/to/Game.exe --pck-entry Locale/zh_CN.po
   ```
4. 初始化新项目或导入审计现有译文：
   ```bash
   # 从零初始化：
   python scripts/init_project.py --config config.json

   # 或导入并审计已有的社区/上游译文：
   python scripts/import_and_audit.py --config config.json --target-json path/to/existing_zh-CN.json
   ```
5. 启动服务（Windows 可直接双击 `start-workbench.bat` 或 `启动审阅工作台.bat`，也可在命令行运行）：
   ```bash
   python server.py --host :: --port 18765 --open
   ```

---

## CLI 工具速查

| 脚本 | 用途 |
| --- | --- |
| `server.py` | 双栈 HTTP 审阅工作台服务端（支持 `--config`、`--host`、`--port`、`--open`、`--set-password`） |
| `scripts/project_config.py` | 统一配置加载器（优先级：`--config` → `I18N_WB_CONFIG` → `config.json` → `config.example.json` → 默认值） |
| `scripts/validator.py` | 词条格式校验与保序多目标原子 JSON 导出器 |
| `scripts/extract_reference.py` | 从 `.po`、扁平 `.json` 或 Godot 4 `.pck` / PE32+ `.exe` 提取 `reference_dict.json` |
| `scripts/init_project.py` | 初始化 `review_state.json` 与 `glossary.json`，并自动拆分过大簇 |
| `scripts/export_batch.py` | 将筛选后的词条均匀导出为附带术语提示的 `in_<prefix>_N.json` 批次文件 |
| `scripts/apply_batch.py` | 合并 `out_*.json` 翻译/修复批次，执行校验、自动备份与目标文件同步 |
| `scripts/import_and_audit.py` | 导入已有译文 JSON，审计正则误译、格式错误、参考词典差异与术语冲突 |

---

## 远程 / 手机端访问说明

- 使用 `--host :: --port 18765` 启动即可同时监听 IPv4 与 IPv6 连接。
- 内置的 SCRAM 挑战应答登录确保即便在明文 HTTP 下也不在网络上传输明文密码，并带有单 IP 限流防爆破。若需长期暴露至公网，仍建议搭配 TLS 反向代理（Caddy / Nginx / Cloudflare Tunnel）并仅让服务端监听 `127.0.0.1`。
- `data/` 与 `config.json` 均已在 `.gitignore` 中排除，确保你的密码哈希、提取的参考文本、翻译进度与备份不会被意外提交。

---

## 运行测试

```bash
python -m unittest discover -s tests -v
```

---

## 署名与开源协议

- **作者**：**GodofTheFallen**
- **辅助构建工具**：**Google Antigravity**
- **协议**：[MIT + NO CLAUDE License (MITNC-1.0)](./LICENSE)（`SPDX-License-Identifier: LicenseRef-MITNC-1.0`）——除 Anthropic, PBC 及其关联方、模型与爬虫外，对其他所有人宽松授权。
