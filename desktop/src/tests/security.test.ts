import { describe, expect, it } from "vitest";
import { highlightIssuesInHtml, markdownToHtml } from "../lib/markdown";
import { isSafeHttpUrl } from "../lib/uiHelpers";

describe("Wave 1 frontend security hardening", () => {
  it("blocks XSS attribute breakout in Mermaid style and classDef", () => {
    const md = [
      "```mermaid",
      "flowchart TD",
      "  A[开工] --> B[竣工]",
      '  style A fill:red"/><img/src=x/onerror=alert(1)><rect/x="',
      '  classDef bad stroke:blue"/><script>alert(2)</script>',
      "  class B bad",
      "```",
    ].join("\n");
    const html = markdownToHtml(md);
    const svgMatch = html.match(/<svg[\s\S]*?<\/svg>/i);
    expect(svgMatch).toBeTruthy();
    const svg = svgMatch![0];
    expect(html).not.toMatch(/<img\b/i);
    expect(html).not.toMatch(/<script\b/i);
    expect(svg).not.toMatch(/onerror\s*=/i);
    expect(svg).not.toMatch(/onmouseover\s*=/i);
  });

  it("sanitizes severity/chapterSeq and avoids $-pattern corruption in highlightIssuesInHtml", () => {
    const html = highlightIssuesInHtml(
      "<p>总投资为 $$100 万元，需进一步核实。</p>",
      [
        {
          id: 'ISS-"1',
          severity: 'error" onmouseover="alert(1)',
          category: "数据",
          message: "金额核验",
          quote: "$$100 万元",
          chapterSeq: '1" onclick="alert(2)' as unknown as number,
        } as any,
      ],
      1,
    );
    expect(html).toContain("severity-warning");
    expect(html).toContain('data-chapter-seq="1"');
    expect(html).not.toContain("onmouseover");
    expect(html).not.toContain("onclick");
    expect(html).toContain("$$100 万元");
  });

  it("allows only http/https protocols in isSafeHttpUrl", () => {
    expect(isSafeHttpUrl("https://www.ndrc.gov.cn/xxgk/")).toBe(true);
    expect(isSafeHttpUrl("http://127.0.0.1:8001/export/download/a.docx")).toBe(true);
    expect(isSafeHttpUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeHttpUrl("file:///C:/Windows/win.ini")).toBe(false);
    expect(isSafeHttpUrl("ms-msdt:/id")).toBe(false);
    expect(isSafeHttpUrl("")).toBe(false);
  });
});
