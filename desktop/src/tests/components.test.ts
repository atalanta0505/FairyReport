// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, flushPromises } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import Settings from "../views/Settings.vue";
import DiagnosticLedgerDrawer from "../components/review/DiagnosticLedgerDrawer.vue";
import Step3Writing from "../components/Step3Writing.vue";
import Step5Export from "../components/Step5Export.vue";
import { useSettingsStore } from "../stores/settings";
import { useProjectStore } from "../stores/project";
import { useEngineStore } from "../stores/engine";
import { resetStateCacheForTest } from "../lib/state";
import * as engineApi from "../lib/engineApi";

vi.mock("@tauri-apps/api/core", () => ({
  invoke: vi.fn().mockResolvedValue(""),
}));

vi.mock("@tauri-apps/plugin-http", () => ({
  fetch: vi.fn(),
}));

describe("Vue DOM 组件集成测试 (happy-dom + @vue/test-utils)", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    resetStateCacheForTest();
    localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("Settings.vue：供应商下拉切换、DPAPI 解密告警横幅与联网检索默认关闭开关", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const settingsStore = useSettingsStore();
    vi.spyOn(settingsStore, "load").mockResolvedValue();
    settingsStore.secretDecryptWarning = "检测到跨设备或 Windows 用户变更，请重新输入 API Key";

    const wrapper = mount(Settings, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    // DPAPI 解密失败警告横幅渲染
    expect(wrapper.text()).toContain("检测到跨设备或 Windows 用户变更");

    // 联网检索开关默认关闭
    const checkbox = wrapper.find('input[type="checkbox"]');
    expect(checkbox.exists()).toBe(true);
    expect((checkbox.element as HTMLInputElement).checked).toBe(false);
    await checkbox.setValue(true);
    expect(settingsStore.includeWebSearch).toBe(true);

    // 切换供应商到 Anthropic 自动联动 Base URL
    const providerSelect = wrapper.find("select");
    await providerSelect.setValue("anthropic");
    expect(settingsStore.llmProviderId).toBe("anthropic");
    expect(settingsStore.llmBaseUrl).toContain("anthropic.com");
  });

  it("DiagnosticLedgerDrawer.vue：准确映射 error/warning/suggestion 严重度与 pending 数值状态并含 ARIA", () => {
    const wrapper = mount(DiagnosticLedgerDrawer, {
      props: {
        open: true,
        filterScope: "current",
        activeTab: "issues",
        chapterSeq: 2,
        chapterTitle: "建设规模",
        currentChapterIssues: [
          { id: "1", severity: "error", description: "总投资前后不一致", suggestion: "统一为 1.2 亿元" },
          { id: "2", severity: "warning", description: "缺少消防规范引用", suggestion: "补充 GB 50016" },
          { id: "3", severity: "suggestion", description: "建议增加附表", suggestion: "补充三线表" },
        ],
        allIssues: [],
        allNumericalChecks: [
          { indicator_name: "总投资", mentioned_value: "1.2亿元", reference_value: "1.2亿元", status: "normal" },
          { indicator_name: "工期", mentioned_value: "36个月", reference_value: "24个月", status: "abnormal" },
          { indicator_name: "容积率", mentioned_value: "1.5", reference_value: "待补充", status: "pending" },
        ],
        allDataGaps: [],
        revisingSeq: null,
        revisingIssueId: null,
      },
    });

    const dialog = wrapper.find('[role="dialog"]');
    expect(dialog.exists()).toBe(true);
    expect(dialog.attributes("aria-modal")).toBe("true");

    const text = wrapper.text();
    expect(text).toContain("🔴 严重");
    expect(text).toContain("🟠 警告");
    expect(text).toContain("🔵 建议");

    // 切换至数值校核 Tab 断言 normal / abnormal / pending 区分展示
    const numWrapper = mount(DiagnosticLedgerDrawer, {
      props: {
        ...wrapper.props(),
        activeTab: "numerical",
      },
    });
    expect(numWrapper.text()).toContain("✓ 数值自洽");
    expect(numWrapper.text()).toContain("✕ 数值矛盾");
    expect(numWrapper.text()).toContain("⏳ 待复核");
    expect(numWrapper.find(".num-consistent-pill.is-pending").exists()).toBe(true);
    expect(numWrapper.find(".num-consistent-pill.is-inconsistent").exists()).toBe(true);
  });

  it("Step3Writing.vue：就地编辑触发 300ms 防抖保存时冻结目标章节号，切换章节不会覆盖错章", async () => {
    vi.useFakeTimers();
    const pinia = createPinia();
    setActivePinia(pinia);
    const engineStore = useEngineStore();
    const projectStore = useProjectStore();

    engineStore.baseUrl = "http://127.0.0.1:8001";
    projectStore.currentStep = 3;
    projectStore.currentProject = { name: "示范项目", file_count: 0, chunk_count: 0 } as any;
    projectStore.outlineMd = "# 第一章 概述\n# 第二章 方案";
    projectStore.outlineChapters = [
      { seq: 1, title: "第一章 概述" },
      { seq: 2, title: "第二章 方案" },
    ];
    projectStore.chapters = { 1: "# 第一章 概述\n\n初始正文", 2: "# 第二章 方案\n\n原二章正文" };
    projectStore.selectedChapterSeq = 1;

    vi.spyOn(projectStore, "loadTemplates").mockResolvedValue([]);
    vi.spyOn(projectStore, "loadChapters").mockResolvedValue(projectStore.chapters);
    const saveSpy = vi.spyOn(projectStore, "saveChapter").mockResolvedValue();

    const wrapper = mount(Step3Writing, {
      global: { plugins: [pinia] },
    });
    await flushPromises();

    const canvas = wrapper.find(".rich-rendered-editor");
    expect(canvas.exists()).toBe(true);
    canvas.element.innerHTML = "<h1>第一章 概述</h1><p>用户最新编辑的内容</p>";
    await canvas.trigger("input");

    // 300ms 防抖窗口内立即切换到第 2 章
    projectStore.selectChapter(2);
    vi.advanceTimersByTime(350);
    await flushPromises();

    expect(saveSpy).toHaveBeenCalledTimes(1);
    expect(saveSpy.mock.calls[0][1]).toBe(1); // 仍落盘到第 1 章，而非第 2 章
    expect(saveSpy.mock.calls[0][2]).toContain("用户最新编辑的内容");
    expect(projectStore.chapters[2]).toContain("原二章正文");
  });

  it("Step5Export.vue：切换项目时彻底重置旧核验结果与导出路径，防止跨项目状态串台", async () => {
    const pinia = createPinia();
    setActivePinia(pinia);
    const engineStore = useEngineStore();
    const projectStore = useProjectStore();

    engineStore.baseUrl = "http://127.0.0.1:8001";
    projectStore.currentStep = 5;
    projectStore.currentProject = { name: "项目甲", file_count: 0, chunk_count: 0 } as any;
    projectStore.outlineChapters = [{ seq: 1, title: "第一章 概述" }];
    projectStore.chapters = { 1: "# 第一章 概述\n\n总投资 12000 万元。" };

    const verifySpy = vi.spyOn(engineApi, "verifyContext").mockResolvedValue({
      score: 96,
      is_consistent: true,
      conflicts_count: 0,
      warnings_count: 0,
      passed_count: 1,
      summary: "项目甲自洽性通过",
      items: [],
    });

    const wrapper = mount(Step5Export, {
      global: { plugins: [pinia] },
    });
    await flushPromises();
    expect(verifySpy).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain("项目甲自洽性通过");

    // 切换到暂无正文的项目乙：旧核验结果应被立即清空，不得残留“项目甲自洽性通过”
    projectStore.chapters = {};
    projectStore.currentProject = { name: "项目乙", file_count: 0, chunk_count: 0 } as any;
    await flushPromises();
    expect(wrapper.text()).not.toContain("项目甲自洽性通过");
  });

  it("common.css：Step3/Step4 头部容器具备 border-box、minmax(0, 1fr) 与 flex-wrap，防止右侧操作按钮被边框裁切", async () => {
    const fsSpec = "node:fs";
    const pathSpec = "node:path";
    const fs = (await import(/* @vite-ignore */ fsSpec)) as {
      readFileSync: (p: string, enc: string) => string;
    };
    const path = (await import(/* @vite-ignore */ pathSpec)) as {
      resolve: (...segs: string[]) => string;
    };
    const proc = (globalThis as unknown as { process: { cwd: () => string } }).process;
    const css = fs.readFileSync(path.resolve(proc.cwd(), "src/styles/common.css"), "utf-8");

    const ruleBody = (selector: string): string => {
      const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const m = css.match(new RegExp(`^${escaped}\\s*\\{([\\s\\S]*?)\\}`, "m"));
      return m ? m[1] : "";
    };

    expect(ruleBody(".card-header")).toContain("box-sizing: border-box");
    expect(ruleBody(".btn")).toContain("box-sizing: border-box");
    expect(ruleBody(".writing-layout")).toContain("minmax(0, 1fr)");
    expect(ruleBody(".sidebar-header")).toContain("box-sizing: border-box");
    expect(ruleBody(".editor-header")).toContain("box-sizing: border-box");
    expect(ruleBody(".editor-header")).toContain("flex-wrap: wrap");
    expect(ruleBody(".editor-actions")).toContain("flex-wrap: wrap");
    expect(ruleBody(".editor-actions")).toContain("max-width: 100%");
  });
});
