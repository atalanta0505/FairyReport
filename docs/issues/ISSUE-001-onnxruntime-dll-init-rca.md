# ISSUE-001：部分 Windows 环境导入底稿报 `onnxruntime_pybind11_state` 动态库初始化失败（WinError 1114）根因与牵连分析及根治方案

- **关联 Issue**：`https://github.com/atalanta0505/FairyReport/issues/1`
- **文档状态**：已归档并进入工程实施
- **适用版本**：`v1.6.5` 及后续版本
- **涉及模块**：`engine/app/embedding.py`、`engine/entrypoint.py`、`engine/app/materials/router.py`、`engine/app/materials/vectorstore.py`、`engine/app/writing/rag.py`、`engine/app/generic/store.py`、`engine/tools/build_generic_pack.py`、`scripts/build_engine.py`、`docs/USER_GUIDE.md`

---

## 一、问题现象还原

用户在桌面工作台「第 1 步：项目与资料」选取或拖入 `资料.docx` 时，界面弹出黄色告警卡片，无法完成底稿入库：

```text
发现 1 份文件未能成功解析入库
资料.docx  摄取失败: DLL load failed while importing onnxruntime_pybind11_state: 动态链接库(DLL)初始化例程失败。
```

### 调用链精确断点定位

结合 `engine/app/materials/router.py` 的摄取执行顺序可确认，**该故障并非 `.docx` 文件损坏或 `python-docx` 解析失败**，受影响终端导入 `.pdf`、`.xlsx`、`.csv`、`.md`、`.txt` 任意格式均会在同一位置失败：

```mermaid
flowchart LR
    A["1. ProjectVectorStore.get()\n加载 chromadb_rust_bindings.pyd\n（已通过）"] --> B["2. to_markdown()\npython-docx 解析 资料.docx\n（已通过）"]
    B --> C["3. chunk_text()\n语义切片分块\n（已通过）"]
    C --> D["4. embedder.encode()\n首次懒加载 fastembed -> onnxruntime\n（触发 WinError 1114 崩溃）"]
```

- 若 `chromadb` 初始化失败，异常将在进入 `_process_file()` 之前抛出 HTTP 500，而不会返回结构化的 `IngestResult(status="error")` 黄色卡片；
- 若 `资料.docx` 内容为空或无法读取，`to_markdown()` 会返回 `转换后内容为空`；
- 抛出 `DLL load failed while importing onnxruntime_pybind11_state: 动态链接库(DLL)初始化例程失败。`（Windows 原生错误码 `WinError 1114` / `ERROR_DLL_INIT_FAILED`）证明故障严格收敛在 **`onnxruntime/capi/onnxruntime_pybind11_state.pyd` 的 Windows `DllMain` 初始化阶段**。

---

## 二、深度根因分析（二进制实证与三类环境机理）

对当前打包环境的 `onnxruntime 1.27.0` 原生扩展执行 PE 导入表解析，并对历史与现行 `fairyreport-engine` PyInstaller 归档（`CArchiveReader`）对比核验，确认存在三层技术根因：

### 1. 主因：MSVC 14.40+ `constexpr std::mutex` ABI 断层与旧版 `msvcp140.dll` 冲突

1. **PE 导入表实证**：
   - `onnxruntime_pybind11_state.pyd` 与 `onnxruntime.dll` 均由 VS 2022 17.10+（MSVC 14.40+）编译，直接依赖 `MSVCP140.dll`、`MSVCP140_1.dll`、`VCRUNTIME140.dll`、`VCRUNTIME140_1.dll`。
   - 自 MSVC 14.40 起，标准库将 `std::mutex` 构造函数改为 `constexpr` 静态零初始化，要求进程加载的 `msvcp140.dll` 版本必须 **不低于 `14.40.33810.0`**（2024 年 5 月及之后的 VC++ 2015–2022 运行库）。一旦进程命中低于 `14.40` 的旧版 `msvcp140.dll`，`onnxruntime` 在 `DllMain` 静态对象初始化首次调用 `_Mtx_lock` 时即触发 `0xC0000005` 空指针访问违例，Windows 内核加载器 `LdrpCallInitRoutine` 捕获后统一返回 `WinError 1114`（`动态链接库(DLL)初始化例程失败`）。
2. **两条命中旧版 `msvcp140.dll` 的路径**：
   - **路径 A（构建期污染与同级绑定缺失）**：对比 `11-26` 修复前残留的引擎归档包可见，早期构建曾误收集第三方 `PATH` 目录中的旧版 `msvcp140.dll`（`594,680` 字节）及 40 个 `api-ms-win-*` 垫片；现行 `scripts/build_engine.py` 虽将 `System32` 置前，但未强校验构建机 `System32\msvcp140.dll` 的真实版本号是否 `>= 14.40`，也未将 VC++ 运行库拷贝至 `onnxruntime/capi/` 同级目录（错失 Windows `LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR` 最高优先级搜索路径）。
   - **路径 B（政企终端安全软件注入钩子抢先占坑）**：工程咨询院所与国企办公电脑普遍部署奇安信天擎、深信服 EDR、360 企业版、终端加密或输入法注入 DLL。此类钩子在 `fairyreport-engine.exe` 进程创建初期（早于 PyInstaller 解压 `_MEIPASS` 并注册搜索目录之前）抢先将系统 `C:\Windows\System32\msvcp140.dll`（旧版 `< 14.40`）加载进进程模块链表（`PEB->Ldr`）。由于 Windows 按模块基名 `msvcp140.dll` 复用内存已加载模块，且 `onnxruntime` 在首次导入文件时才懒加载，直接命中旧版运行库而崩溃。

### 2. 次因一：政务云桌面虚拟机或老旧物理 CPU 缺乏 `AVX2` 指令集

官方 PyPI 预编译的 Windows x64 `onnxruntime` 默认启用 `AVX2` 指令集优化。在未透传 `AVX2` 标志位的政务云桌面（深信服桌面云、华为云桌面、Citrix 等虚拟化环境）或十年前老旧办公 CPU 上，`DllMain` 静态初始化执行非法指令（`0xC000001D` `STATUS_ILLEGAL_INSTRUCTION`），Windows 加载器同样统一抛出 `WinError 1114`。此类硬件限制无法靠重装 VC++ 运行库解决。

### 3. 次因二：终端安全策略拦截 `%TEMP%\_MEIxxxxxx` 临时目录原生扩展

PyInstaller `--onefile` 单文件模式每次启动将 `.pyd` 与 `.dll` 解压至 `%TEMP%\_MEIxxxxxx\`。部分高密级政企内网的攻击面减少规则（ASR）或白名单软件会阻止 `%TEMP%` 目录下未签名 C++ 原生扩展的初始化例程。

### 4. 架构级短板：嵌入层单点硬耦合导致核心业务阻断

现有 `FastEmbedEmbedder` 缺乏无损降级兜底机制：一旦底层 `onnxruntime` C++ 扩展因上述任一终端环境限制无法加载，异常直接阻断整个底稿摄取流程，且将底层英文动态库异常裸露在前端卡片上，造成用户误判为“Word 文件无法解析”。

---

## 三、全链路牵连分析（Blast-Radius Matrix）

修改嵌入、启动与打包链路涉及桌面端、云端 Web 模式、MCP Server 及离线制包脚本，逐项核查全部 8 个牵连面如下：

| 编号 | 牵连模块 / 文件 | 交互关系与潜在风险 | 约束与防回归策略 |
| :--- | :--- | :--- | :--- |
| **1** | **底稿摄取四入口**<br>`materials/router.py`（`/ingest`、`/upload`、`/scan`）与 `mcp_server.py`（`ingest_project_materials`） | 四入口均调用 `_process_file()` + `get_embedder()`；同时轻量 `pip install fairyreport-mcp` 用户默认不装 `[rag]` 可选依赖。 | 1. 降级逻辑下沉至 `FastEmbedEmbedder` 内部，四入口统一受益；<br>2. **严格区分缺失包与原生库崩溃**：若捕获 `ModuleNotFoundError` 且缺失顶层包为 `fastembed`，原样抛出 `[rag]` 可选依赖安装提示，不破坏 `test_mcp_server.py` 轻量解耦契约；仅在 `onnxruntime` DLL 加载/初始化失败（`ImportError` / `OSError` / Session 初始化异常）时触发纯 Python 降级兜底。 |
| **2** | **项目底稿向量库检索一致性**<br>`materials/vectorstore.py`、`writing/rag.py` | 若降级向量只是随机哈希（如测试桩 `DeterministicStubEmbedder`），会导致检索毫无语义相关性；若用户先在降级模式入库、事后装好 VC++ 恢复 `FastEmbed`，同一项目库可能出现向量空间不一致。 | 1. 实现专门针对中英文工程文本的 384 维 **`LexicalHashEmbedder`**（中文字符 1/2/3-gram + 英文数值词元 + 带符号特征哈希 + 子线性词频权重 + L2 归一化），使 ChromaDB L2 距离严格等价于词汇余弦相似度；<br>2. 入库时在切片 `metadatas` 写入标量标记 `embed_mode`（`fastembed` 或 `lexical_hash`）；`query_rag` 检索项目底稿时探测集合已有 `embed_mode`，自动选用同空间编码器生成查询向量，消除跨期空间错位。 |
| **3** | **通用行业标准规程向量库**<br>`generic/store.py`、`writing/rag.py` | 独立下发的 `generic_kb` 向量库固定由 `FastEmbed` 神经网络模型构建。若拿降级后的 `LexicalHashEmbedder` 哈希向量去查 `generic_kb`，会跨向量空间召回随机无关条文污染写作 Prompt。 | 在 `query_rag` 第 2 路检索与 `GenericStore.query()` 中检查 `getattr(embedder, "is_degraded", False)`：若当前处于降级模式，**自动跳过 `generic_kb` 神经网络向量检索**并记录日志，同时完好保留第 1 路（项目底稿库）与第 3 路（权威联网检索）及本地 15 类 JSON 大纲模板读取。 |
| **4** | **官方知识包离线构建工具**<br>`engine/tools/build_generic_pack.py` | 维护者运行 `build_generic_pack.py` 构建正式 `pack.zip` 时，若本机 ONNX 环境损坏，绝不能静默打入哈希降级向量。 | `FastEmbedEmbedder` 增加 `allow_fallback: bool = True` 参数（亦支持环境变量 `FAIRYREPORT_DISABLE_EMBED_FALLBACK=1` 强制关闭）；`build_generic_pack.py` 显式传入 `FastEmbedEmbedder(allow_fallback=False)` 保持严格 Fail-Fast。 |
| **5** | **双模启动入口与 MCP STDIO 协议安全**<br>`engine/entrypoint.py` | `fairyreport-engine.exe --mcp` 默认通过 `stdout` 传输 MCP JSON-RPC 消息。注意官方 `onnxruntime.preload_dlls()` 内部在异常时会直接 `print()` 到 `stdout`，若直接调用会污染并打断 MCP STDIO 握手！ | 严禁调用 `onnxruntime.preload_dlls()`；自行实现零 `stdout` 输出的 `preload_windows_ort_dlls()`（所有诊断仅走 `logging`），在 `entrypoint.py` 启动最早期与 `FastEmbedEmbedder._ensure_model()` 双重幂等调用；并用全局列表持久持有 `os.add_dll_directory()` 返回句柄，防止被 Python GC 提前回收。 |
| **6** | **PyInstaller 独立引擎打包脚本**<br>`scripts/build_engine.py` | 构建机若 `System32\msvcp140.dll` 过旧或子目录未就近放置运行库，产物分发后仍可能在目标机回退加载旧版系统运行库。 | 1. 构建期通过 Windows `version.dll` API 校验 `System32\msvcp140.dll` 版本必须 `>= 14.40`，不达标直接阻断打包；<br>2. 将经校验的 `vcruntime140*.dll` 与 `msvcp140*.dll` 同时通过 `--add-binary` 注入打包根目录 `.` 与 `onnxruntime/capi` 同级目录，命中 Windows 最高优先级 `LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR`。 |
| **7** | **前端错误提示与既有异常测试契约**<br>`materials/router.py`、`Step1Project.vue`、`test_materials.py` | `test_materials.py` 断言普通运行时异常（如 `ONNX runtime error: model corrupted`）返回 `摄取失败: <原消息>`；前端 `Step1Project.vue` 直接展示 `IngestResult.error`。 | 在 `router.py` 新增 `_format_ingest_error()`：仅对未被兜底的原生 DLL 初始化失败特征（`onnxruntime_pybind11_state`、`DLL load failed`、`WinError 1114`、`动态链接库(DLL)初始化例程失败`）转译为附带 `vc_redist.x64.exe` 官方地址的中文排障指引；其余异常保持 `摄取失败: {e}` 格式不变。 |
| **8** | **用户手册与版本一致性门禁**<br>`docs/USER_GUIDE.md`、`scripts/check_guides.py` | `check_guides.py` 会扫描 `USER_GUIDE.md` 和 `BEGINNER_GUIDE.md` 中所有 `v\d+\.\d+\.\d+`，一旦出现非当前 `desktop/package.json` 版本号的字符串即判定失败。 | 在 `docs/USER_GUIDE.md` 新增 FAQ 条目时遵循 Obsidian Markdown 兼容规范，不引入任何其他 `vX.Y.Z` 版本字符串，修改后执行 `python scripts/check_guides.py` 与 `export_user_guide_docx.py` 校验。 |

---

## 四、根治方案实施清单

### 第 1 层：构建与启动层加固（消除 VC++ 运行库版本冲突与抢占）
1. **`scripts/build_engine.py`**：
   - 新增 `_get_pe_file_version()` 读取 `C:\Windows\System32\msvcp140.dll` 文件版本，强制校验 `>= (14, 40)`；
   - 扩充 `PATH` 污染目录过滤词表，并将 `System32` 下的 `vcruntime140.dll`、`vcruntime140_1.dll`、`msvcp140.dll`、`msvcp140_1.dll`（以及存在的 `msvcp140_atomic_wait.dll`）显式通过 `--add-binary` 双写至 `.` 和 `onnxruntime/capi`。
2. **`engine/app/embedding.py` & `engine/entrypoint.py`**：
   - 实现静默幂等函数 `preload_windows_ort_dlls()`：在 Windows 下持久注册 `_MEIPASS` 与 `onnxruntime/capi` 的 `os.add_dll_directory` 句柄，并按依赖拓扑顺序（`vcruntime140` ➔ `vcruntime140_1` ➔ `msvcp140` ➔ `msvcp140_1` ➔ `msvcp140_atomic_wait` ➔ `onnxruntime_providers_shared` ➔ `onnxruntime`）通过 `ctypes.WinDLL` 预加载；
   - 在 `engine/entrypoint.py:dispatch()` 分发前第一时间调用，抢在延迟模块导入前锁定包内新版运行库。

### 第 2 层：引擎韧性降级层（消除无 `AVX2` 云桌面与极端内网阻断）
1. **`LexicalHashEmbedder`（纯 Python 标准库实现，零外部依赖、零 DLL、`dim = 384`）**：
   - 文本归一化后提取中文单字/双字/三字 N-gram（权重 `0.4 / 1.2 / 1.5`）及英文/数字/工程代号词元（权重 `1.3`）；
   - 使用 `blake2b` 确定性双哈希映射至 384 维桶位与 $\pm 1$ 符号位（Weinberger Signed Feature Hashing），叠加 $1 + \ln(\text{tf})$ 子线性词频抑制高频虚词，最终执行严格 L2 单位向量归一化（空文本回退确定性单位基向量）。
2. **`FastEmbedEmbedder` 无感自动降级**：
   - 当 `allow_fallback=True`（默认开启，且未设置 `FAIRYREPORT_DISABLE_EMBED_FALLBACK=1`）时，若加载 `fastembed` / `onnxruntime` 抛出原生动态库加载失败或 ONNX Session 初始化失败（排除 `fastembed` 包本身未安装的 `ModuleNotFoundError`），自动切换至内部 `LexicalHashEmbedder`，标记 `is_degraded = True` 与 `embed_mode = "lexical_hash"`，并输出单次结构化 `WARNING` 日志指导可选修复步骤。
3. **跨向量库空间保护（`vectorstore.py`、`rag.py`、`generic/store.py`、`build_generic_pack.py`）**：
   - `ProjectVectorStore.upsert` 支持透传写入 `embed_mode` 元数据；
   - `query_rag` 项目库检索自动对齐集合 `embed_mode`；当 `embedder.is_degraded` 为真时跳过 `generic_kb` 跨空间查询；
   - `build_generic_pack.py` 传入 `FastEmbedEmbedder(allow_fallback=False)` 严守离线制包质量。

### 第 3 层：报错可解释性与用户文档同步
1. **`engine/app/materials/router.py`**：新增 `_format_ingest_error()` 对原生动态库初始化异常输出清晰的 VC++ 运行库安装与排障提示。
2. **`docs/USER_GUIDE.md`**：在「七、常见问题排查（FAQ）」新增 `Q4：导入 Word/Excel/PDF 资料时提示 "onnxruntime_pybind11_state: 动态链接库(DLL)初始化例程失败" 怎么办？` 排障条目，并运行 `scripts/check_guides.py` 校验通过。

---

## 五、验证计划

1. **新增目标单元测试**：
   - `test_embedding.py`：
     - 验证 `LexicalHashEmbedder` 输出 384 维 L2 单位向量，且工程同主题文本余弦相似度显著高于无关文本；
     - 验证 `FastEmbedEmbedder` 遇到 `ImportError("DLL load failed while importing onnxruntime_pybind11_state...")` 或 `OSError("[WinError 1114]...")` 时自动无损降级为 `LexicalHashEmbedder` 并正常完成 `encode()`；
     - 验证 `FastEmbedEmbedder(allow_fallback=False)`（用于 `build_generic_pack.py`）以及 `fastembed` 未安装（`ModuleNotFoundError(name="fastembed")`）时保持严格报错不误吞异常；
     - 验证 `preload_windows_ort_dlls()` 在模拟冻结目录 `_MEIPASS` 下幂等安全、不向 `stdout` 输出任何内容。
   - `test_materials.py`：
     - 验证模拟 `onnxruntime_pybind11_state` `WinError 1114` 场景下，端到端摄取 `.docx` 仍能通过自动降级成功入库（`status == "ok"`，`chunk_count > 0`），且当强制关闭降级抛出 DLL 错误时，返回包含 `vc_redist.x64.exe` 指引的中文错误消息。
   - `test_writing_unit.py` / `test_embedding.py`：
     - 验证 `query_rag` 在降级模式下能正常检索项目底稿库 `【源:...】`，同时安全跳过 `generic_kb` 神经网络向量库避免跨空间误召回，并验证项目集合 `embed_mode="lexical_hash"` 跨期检索自动对齐。
2. **全量门禁回归**：
   - 执行 `python scripts/check_guides.py`；
   - 执行 `powershell -NoProfile -File scripts\verify.ps1`（覆盖前端单测、TypeScript 类型检查、Vite 生产构建、后端 Pytest 全量单测、Tauri Rust 编译检查 5 大门禁）。
