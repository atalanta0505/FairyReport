<div align="center">

<img src="desktop/src-tauri/icons/icon.png" alt="FairyReport Logo" width="96" />

# FairyReport 🧚‍♂️

**Local-First Structured Consulting & Engineering Report Workbench + Zero-Key MCP Server**  
*Independently Developed Open-Source Project · Shared Freely for the Engineering Consulting Industry (MIT License)*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Tauri 2](https://img.shields.io/badge/Desktop-Tauri_2_%2B_Vue_3-24c8db.svg)](desktop/)
[![FastAPI](https://img.shields.io/badge/Engine-FastAPI_%2B_Python-009688.svg)](engine/)
[![MCP Ready](https://img.shields.io/badge/MCP-Server_Ready-7c3aed.svg)](docs/MCP_GUIDE.md)
[![ModelScope MCP](https://img.shields.io/badge/ModelScope_MCP-FairyReport-624aff.svg)](https://www.modelscope.cn/mcp/servers/atalanta0505/FairyReport)
[![Portable Release](https://img.shields.io/badge/Windows_Portable-v1.7.0-success.svg)](https://fairywords.com/download)

[**简体中文**](README.md) | [**English**](README_EN.md) | [**🌐 Official Website**](https://fairywords.com/) | [**📦 GitHub Releases**](https://github.com/atalanta0505/FairyReport/releases/tag/v1.7.0) | [**📄 Sample Exported DOCX**](examples/demo_energy_storage_feasibility.docx) | [**🧩 ModelScope MCP**](https://www.modelscope.cn/mcp/servers/atalanta0505/FairyReport) | [**🔌 MCP Guide**](docs/MCP_GUIDE.md)

</div>

> [!NOTE]
> **Language Scope**
> - The desktop workbench UI and all 15 built-in consulting report blueprints (Feasibility Study, Project Proposal, Industrial/Park Planning, Technical Assessment, etc.) are currently in **Simplified Chinese**, engineered around Chinese engineering consulting and GB/T formatting conventions.
> - In **MCP Server Mode**, zero extra LLM API keys are required — your host MCP client handles prose generation using its own configured model while FairyReport supplies deterministic blueprints, numerical consistency checks, multi-source retrieval, and publication-grade `.docx` compilation.

---

## ✨ Why FairyReport?

Drafting 30,000–50,000 word consulting, engineering, and investment reports with generic chat LLMs fails in four predictable ways:

1. **Cross-Chapter Numerical Contradictions**: Chapter 1 states *"Total Investment: 120M CNY / Duration: 24 months"* while Chapter 7 states *"Total Investment: 105M CNY / Duration: 3 years"*.
2. **Broken Word Formatting**: Pasting raw Markdown into Word/WPS results in glued headings, plain grid tables instead of formal academic/engineering three-line tables, and unindexed bibliographies.
3. **Structural Drift**: Generic chat agents omit mandatory comparison tables and required sections.
4. **Unverifiable Sources & Privacy Risks**: Uploading internal engineering files to third-party web chats risks leaking commercial data.

**FairyReport** solves this in two modes:
- **A Standalone Local-First Desktop Workbench** (`Tauri 2 + Vue 3 + FastAPI`) with a guided 5-step pipeline;
- **A Zero-LLM-Key Standard MCP Server** (`engine.mcp_server`) compatible with standard MCP desktop clients (such as Cherry Studio, Trae, Qoder, WorkBuddy, or any standard `stdio` / `streamable-http` MCP host).

![Cross-Chapter Numerical Verification & Export Demo](docs/images/demo_highlight.gif)

> 📄 **Preview Output Immediately**: Inspect the real compiled sample [**examples/demo_energy_storage_feasibility.docx**](examples/demo_energy_storage_feasibility.docx) *(synthetic demo data for formatting & verification demonstration only)*.

![Before and After DOCX Formatting Comparison](docs/images/before_after_docx.png)

---

## 🔌 Use as an MCP Server (Zero Extra API Key)

### Option A: Zero-Python Windows Portable Package
Download and extract the Windows portable archive from [GitHub Releases](https://github.com/atalanta0505/FairyReport/releases/tag/v1.7.0), then register `fairyreport-engine.exe` in your MCP client:

```json
{
  "mcpServers": {
    "fairyreport": {
      "command": "D:/Tools/FairyReport/fairyreport-engine.exe",
      "args": ["--mcp"]
    }
  }
}
```

### Option B: Lightweight Core Install from Source (Python 3.10+)
Core MCP capabilities (15 report blueprints, deterministic cross-chapter numerical verification, publication-grade `.docx` compiler, and key-free web retrieval) are decoupled from heavy local vector dependencies (`[rag]`):

```bash
git clone https://github.com/atalanta0505/FairyReport.git
cd FairyReport

# Core lightweight MCP tools (no heavy ONNX/ChromaDB download required)
pip install -e .

# Optional: add local PDF/Word/Excel offline vector indexing support
pip install -e ".[rag]"
```

```json
{
  "mcpServers": {
    "fairyreport": {
      "command": "python",
      "args": ["-m", "engine.mcp_server"],
      "cwd": "/path/to/FairyReport"
    }
  }
}
```

| MCP Tool | Requires Extra LLM Key? | Capability |
| :--- | :---: | :--- |
| `list_report_templates` | **No** | Lists all 15 built-in consulting report templates, word budgets, and topological writing orders |
| `get_report_blueprint` | **No** | Returns the locked section skeleton (`outline_md`), per-chapter word budgets, and three-line table specs |
| `ingest_project_materials` | **No** | Parses and indexes local `.pdf`, `.docx`, `.xlsx`, `.txt`, and `.md` working papers (requires `[rag]` or portable bundle) |
| `retrieve_report_evidence` | **No** | Multi-source retrieval: local project files (`【源:...】`) + opt-in authoritative web search (`【网:...】`, disabled by default for privacy), with extensible local standards KB interface (`【标:...】`) |
| `verify_report_consistency` | **No** | Deterministic cross-chapter numerical consistency checks (Total Investment, Land Area, Floor Area, Duration, FIRR, Revenue) with automatic unit normalization |
| `export_consulting_docx` | **No** | Compiles multi-chapter Markdown into a publication-grade `.docx` (strictly confined to `ENGINE_DATA_DIR/exports/`) with cover page, TOC, three-line tables, unglued native Word headings, and ordered GB/T 7714 `[1][2]` bibliography |
| `draft_chapter_with_engine` | Optional (`.env`) | Offloads ultra-long single-chapter drafting to any configured OpenAI-compatible or Anthropic LLM endpoint (`LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` via `.env` or environment) |

---

## 🖥️ 5-Step Desktop Workbench Tour

*(All UI screenshots use a 100% synthetic energy-storage demo case with mock parameters for functional demonstration only.)*

| Step 1: Local Knowledge Base | Step 2: Blueprint & Skeleton Lock |
| :---: | :---: |
| ![Step 1 Materials](docs/images/step1_materials.png) | ![Step 2 Outline](docs/images/step2_outline.png) |
| Parse & vectorize local PDF, Word, Excel, and TXT documents offline | Choose from 15 structured report blueprints with topological writing order |

| Step 3: Streaming Drafting & Three-Line Tables | Step 4: Expert Review & Surgical Revision |
| :---: | :---: |
| ![Step 3 Writing](docs/images/step3_writing.png) | ![Step 4 Review](docs/images/step4_review.png) |
| Skeleton-locked streaming generation, inline source pills, and three-line tables | Multi-dimensional diagnostics, numerical checks, and targeted paragraph revision |

| Step 5: Cross-Chapter Verification & Publication DOCX Export |
| :---: |
| ![Step 5 Export](docs/images/step5_export.png) |
| Deterministic detection of cross-chapter metric conflicts (`120M` vs `105M` CNY), ordered `[1][2]` bibliography, and one-click `.docx` export |

---

## 💻 Quick Start from Source

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cd desktop && npm install && cd ..

# Start local engine + web workbench
python -m uvicorn engine.app.main:app --host 127.0.0.1 --port 8001
cd desktop && npm run dev

# Or start MCP Server
python -m engine.mcp_server
```

Run the full verification suite:
```powershell
powershell -NoProfile -File scripts\verify.ps1
```

---

## 📄 License

Released under the [MIT License](LICENSE). If FairyReport helps your consulting or Agent workflow, please consider giving the repository a **Star ⭐**!
