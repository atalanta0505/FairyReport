# ISSUE-003：可研等含方案比选模板写完前序比选章后报 `NameError: name 'ch_pattern' is not defined` 根因与牵连分析及根治方案

- **关联 Issue**：`https://github.com/atalanta0505/FairyReport/issues/3`
- **文档状态**：已归档并进入工程实施
- **适用版本**：`v1.6.5` 及后续版本
- **涉及模块**：`engine/app/writing/writer.py`、`engine/app/writing/outline.py`、`generic_knowledge/templates/*.json`、`engine/tests/test_writing_unit.py`、`engine/tests/test_writing_router.py`

---

## 一、问题现象还原

用户在编制 11 章《可行性研究报告》（项目名称已脱敏）时，按照系统推荐写作顺序（`第 2 章 -> 第 3 章 -> 第 4 章 -> ...`）顺利写完第 2 章与第 3 章（累计 13,791 字）；当推进到「第四章 项目选址与要素保障」时，左上角立即报错中断：

```text
生成章节失败: name 'ch_pattern' is not defined
```

---

## 二、深度根因分析

### 1. 代码级直接根因：历史重构遗留两处已删除符号（`ch_pattern` 与 `_extract_ch_seq`）

在 `engine/app/writing/writer.py` 的 `ChapterWriter._build_cross_chapter_lock()`（第 1120～1127 行）中：

```python
for ch_num in sorted(comparison_points.keys()):
    ch_title = f"第{ch_num}章"
    for line in lines:
        m = ch_pattern.match(line)
        if m and _extract_ch_seq(line) == ch_num:
            ch_title = line.strip('# ').strip()
            break
```

- 追溯 Git 历史（提交 `a16b6c2` 及后续大纲章边界统一重构）：`writer.py` 中的 `_trim_outline_to_position()`、`_extract_chapter_skeleton()`、`_parse_outline_hierarchy()` 均已迁移至 `outline.py` 的单一事实源函数 `find_chapter_heading_indices()` 与 `_extract_chapter_titles()`，旧版顶层正则 `ch_pattern` 与辅助函数 `_extract_ch_seq` 已被删除；
- 唯独位于文件后半部的 `_build_cross_chapter_lock()` 未同步迁移，在同一循环内同时残留了 **`ch_pattern`**（第 1123 行）和 **`_extract_ch_seq`**（第 1124 行）两个未定义全局符号！若仅修补 `ch_pattern`，下一行立即会抛出第二个 `NameError: name '_extract_ch_seq' is not defined`。

### 2. 触发条件精确复盘：为何第 2、3 章正常，恰好在第 4 章必现崩溃？

```mermaid
flowchart LR
    C2["写第 2 章（推荐首章）\npredecessor_chapters = {}\n第 1054 行提前返回 '' ✅"] --> C3["写第 3 章\n前序仅第 2 章（建设背景）\n第 2 章无 '### ... 比选' 小节\ncomparison_points = {} 提前返回 '' ✅"]
    C3 --> C4["写第 4 章（选址与要素保障）\n前序含第 3 章（3.2.1 建设规模方案比选 + 括号说明行）\ncomparison_points = {3: [...]} 首次非空\n执行至第 1123 行 ch_pattern.match -> NameError ❌"]
```

### 3. 全仓 Python `symtable` 静态扫描与 15 类内置模板排查结论

1. **全仓符号表静态扫描**：对 `engine/` 与 `scripts/` 下全部 Python 源文件执行编译期 `symtable` 作用域符号审计，确认除 `writer.py:_build_cross_chapter_lock` 中的 `ch_pattern` 和 `_extract_ch_seq` 外，**全仓无任何其他未定义全局符号**。
2. **15 类内置模板影响范围**：
   - **默认大纲即必现阻断（2 类核心高频模板）**：
     - `kexingxing_yanjiu.json`（**可行性研究报告**）：写完第 3 章（含 `3.2.1 建设规模方案比选` + `（...）`）后，第 4～11 章及第 1 章全部阻断；
     - `chubu_kexingxing.json`（**初步可行性研究报告**）：写完第 3 章（含 `3.1.2 规模方案比选` + `（...）`）后，后续所有章节全部阻断。
   - **用户编辑或 AI 扩写大纲后可触发（其余 13 类模板，如《项目申请书》含 `3.3.5 措施方案技术经济比选`）**：只要前序已写章节的大纲中出现 `### ... 比选/比较` 且同行或下方 3 行内带括号说明，后续章节即会触发同一崩溃。
3. **测试盲区根因**：既有 `test_writing_router.py` 与 `test_writing_unit.py` 中的测试大纲（如 `_outline_md()` 仅含 `1.1 项目概况` 等简单标题）均未包含 `### ... 比选` + `（...）` 结构且传入 `predecessor_chapters={}`，导致 `_build_cross_chapter_lock()` 的第 1114～1140 行从未被单测覆盖。

---

## 三、全链路牵连分析（Blast-Radius Matrix）

| 编号 | 牵连模块 / 调用点 | 交互关系与潜在边界问题 | 修复与防回归策略 |
| :--- | :--- | :--- | :--- |
| **1** | **章节写作全入口**<br>`writing/router.py`（`/writing/chapter` 流式 SSE 与非流式 JSON）及 `mcp_server.py`（`draft_chapter_with_engine`） | 三处入口均经 `ChapterWriter._build_chapter_write_args()` 调用 `_build_cross_chapter_lock(outline_md, predecessor_chapters)`。 | 在 `_build_cross_chapter_lock()` 原位根治，流式写作、非流式写作与 MCP 代理写作同步修复。 |
| **2** | **章边界与章标题提取一致性**<br>`writing/outline.py` vs `writing/writer.py` | 原 `_build_cross_chapter_lock()` 手工按 `^#\s+` 累加 `current_ch`，若遇到公文二级章（`## 一、`）或总标题占位行，易与 `outline.py` 的章序号发生偏移错位。 | 统一复用已导入的 `find_chapter_heading_indices(lines)`（或 `_get_chapter_line_span`）与 `_extract_chapter_titles(outline_md)` 单一事实源，确保章序号和章标题与大纲解析器 100% 对齐。 |
| **3** | **前端传入空白前序章字典值**<br>`desktop/src/stores/slices/writingSlice.ts` | 前端 `writingSlice.ts` 已过滤空白章节，但直接调用 API 或单元测试可能传入 `{"3": ""}` 或非数字键。 | 在 `_build_cross_chapter_lock()` 入口先校验并提取正文非空的整数章集合 `completed_seqs`，防止未实际撰写的空章误触发方案锁定。 |
| **4** | **括号全半角与句末标点拼接质量**<br>`generic_knowledge/templates/*.json` | 内置模板括号内说明末尾自带句号（如 `...推荐最优方案并说明理由。`），原拼接模板 `已完成{pt['instruction']}，推荐方案已锁定` 会产生 `。，` 双标点粘连；此外用户手改大纲可能使用英文半角括号 `(...)`。 | 1. 同时支持中文全角 `（...）` 与英文半角 `(...)` 提取比选说明；<br>2. 对提取出的 `instruction` 剥离首尾冗余句号/分号/逗号（为空时兜底 `多方案比选论证`），确保注入写作 Prompt 的全局约束语句通顺规范。 |
| **5** | **全仓未来重构未定义符号防回归**<br>`engine/`、`scripts/` | Python 属于动态解释语言，低频分支中的拼写错误或重构删漏（如历史 `bdeedd5` 与本次 `ch_pattern`）在未命中分支时不会在常规冒烟测试暴露。 | 在 `test_writing_unit.py` 新增编译期 `symtable` 全仓静态符号守卫单测 `test_no_undefined_global_symbols_in_engine_or_scripts()`，并新增遍历全部 15 类内置模板按推荐顺序模拟全书逐章写作的回归单测。 |

---

## 四、根治方案实施清单

1. **重构 `engine/app/writing/writer.py:ChapterWriter._build_cross_chapter_lock()`**：
   - 彻底移除未定义的 `ch_pattern` 与 `_extract_ch_seq`；
   - 使用 `find_chapter_heading_indices(lines)` 确定每一章的行区间 `[start, end)`，仅扫描 `completed_seqs`（正文非空的前序已完成章节）；
   - 使用 `_extract_chapter_titles(outline_md)`（并以大纲章标题行兜底）获取规范章标题 `ch_title`；
   - 兼容全半角括号说明提取，清洗末尾标点避免 `。，` 粘连。
2. **新增三组永久防回归测试**：
   - **用户真实场景端到端复现测试**（`test_writing_router.py`）：使用真实《可行性研究报告》内置大纲，传入已完成第 2 章与第 3 章的 `predecessor_chapters`，调用 `POST /writing/chapter`（流式 SSE 与非流式 JSON）生成第 4 章《第四章 项目选址与要素保障》，验证生成成功且发送给 LLM 的 Prompt 中准确注入了 `🔒 跨章方案锁定（全局约束）`（锁定 `第三章 项目需求分析与产出方案 → 3.2.1 建设规模方案比选`）；
   - **15 类内置报告模板全书推荐顺序逐章构建测试**（`test_writing_unit.py`）：遍历 `REPORT_TYPES` 全部 15 类标准模板，按各自 `get_writing_order()` 模拟从首章写到末章（逐步累积 `predecessor_chapters`），对全部约 130+ 个章节逐一执行 `_build_chapter_write_args()`，确保零异常；
   - **全仓 Python `symtable` 静态未定义符号门禁测试**（`test_writing_unit.py`）：扫描 `engine/` 与 `scripts/` 全部 `.py` 文件，从根源杜绝任何分支出现未定义全局名称（`NameError`）。
