import { describe, expect, it, vi } from "vitest";
import { htmlToMarkdown, markdownToHtml } from "../lib/markdown";
import * as engineApi from "../lib/engineApi";

vi.mock("@tauri-apps/plugin-http", () => ({
  fetch: vi.fn(),
}));

import { fetch as pluginFetch } from "@tauri-apps/plugin-http";
const mockFetch = pluginFetch as unknown as ReturnType<typeof vi.fn>;

describe("Wave 2 markdown round-trip & strict SSE data integrity", () => {
  it("preserves Mermaid blocks across repeated round-trips without duplicating or leaking toolbar text", () => {
    const md = [
      "前文段落。",
      "",
      "```mermaid",
      "flowchart TD",
      "  A[开工准备] --> B[主体施工]",
      "```",
      "",
      "后文段落。",
    ].join("\n");

    const rt1 = htmlToMarkdown(markdownToHtml(md));
    const rt2 = htmlToMarkdown(markdownToHtml(rt1));

    expect(rt1).not.toContain("矢量拓扑");
    expect(rt1).not.toContain("复制代码");
    expect((rt1.match(/```mermaid/g) || []).length).toBe(1);
    expect(rt2).toBe(rt1);
  });

  it("preserves underscore filenames in inline ref tags and variable names", () => {
    const md = "参考资料【源:my_file_v2_final.pdf】以及变量 foo_bar_baz";
    const html = markdownToHtml(md);
    expect(html).toContain('data-ref-title="my_file_v2_final.pdf"');
    expect(html).not.toContain("<em>file</em>");
    expect(html).not.toContain("<em>bar</em>");

    const rt = htmlToMarkdown(html);
    expect(rt).toContain("【源:my_file_v2_final.pdf】");
    expect(rt).toContain("foo_bar_baz");
  });

  it("preserves generics in fenced/inline code blocks and literal HTML entities", () => {
    const codeMd = "```ts\nfunction id<T>(x: T): Array<T> { return [x]; }\n```";
    const rtCode = htmlToMarkdown(markdownToHtml(codeMd));
    expect(rtCode).toContain("function id<T>(x: T): Array<T>");

    const entMd = "展示字面量 &lt;tag&gt; 内容与行内代码 `<div/>`";
    const rtEnt = htmlToMarkdown(markdownToHtml(entMd));
    expect(rtEnt).toContain("&lt;tag&gt;");
    expect(rtEnt).toContain("`<div/>`");
  });

  it("strips unwritten chapter placeholder div so UI guidance never persists as prose", () => {
    const html =
      '<div class="unwritten-chapter-placeholder"><div class="unwritten-title">第 1 章暂未生成</div><div class="unwritten-desc">引导文案</div></div><p>用户真实输入</p>';
    const md = htmlToMarkdown(html);
    expect(md).toBe("用户真实输入");
  });

  it("rejects truncated SSE review/revise streams instead of faking score 85 or wiping chapter", async () => {
    mockFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      text: async () => 'data: {"type":"stage","stage":"init","message":"start"}\n\n',
    });

    await expect(
      engineApi.streamChapterReview("http://127.0.0.1:8001", {
        chapter_text: "正文",
        llm_config: { api_key: "k", base_url: "https://api.example.com", model: "m" },
      }),
    ).rejects.toThrow(/未能解析出结构化诊断结论|未返回有效结果/);

    mockFetch.mockResolvedValueOnce({
      ok: true,
      status: 200,
      text: async () => 'data: {"type":"stage","stage":"locate","message":"ok"}\n\n',
    });

    await expect(
      engineApi.reviseChapterStream("http://127.0.0.1:8001", {
        chapter_text: "原始章节正文",
        instruction: "润色",
        llm_config: { api_key: "k", base_url: "https://api.example.com", model: "m" },
      }),
    ).rejects.toThrow(/意外中断|空内容/);
  });

  it("formats FastAPI 422 array detail without [object Object]", async () => {
    mockFetch.mockResolvedValueOnce({
      ok: false,
      status: 422,
      json: async () => ({
        detail: [{ loc: ["body", "name"], msg: "String should have at least 1 character" }],
      }),
    });

    await expect(engineApi.createProject("http://127.0.0.1:8001", "")).rejects.toThrow(
      /body\.name: String should have at least 1 character/,
    );
  });
});
