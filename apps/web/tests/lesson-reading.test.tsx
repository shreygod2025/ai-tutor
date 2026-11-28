import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LessonReading, lessonReading, readingParagraphs, validReadingFocus } from "@/components/tutor/LessonReading";
import { ActiveQuestion } from "@/components/tutor/ActiveQuestion";
import { useTutorSessionStore } from "@/store/useTutorSessionStore";

const sources = [{ id: "P01", title: "Cooling cities", text: "Paragraph A\nDark roofs store heat.\n\nParagraph B\nTrees provide shade." }];
describe("reading alongside tutor notes", () => {
  it("displays full approved paragraphs without a disclosure click and escapes markup", () => {
    const html = renderToStaticMarkup(<LessonReading sources={[...sources, { id: "extra", title: "Example", text: "<script>unsafe()</script>" }]} />);
    expect(html).toContain('aria-label="Reading"');
    expect(html).toContain("Dark roofs store heat.");
    expect(html).toContain("Trees provide shade.");
    expect(html).toContain("<h3>Paragraph A</h3>");
    expect(html).not.toContain("<details");
    expect(html).toContain("&lt;script&gt;");
  });
  it("retains words and paragraph labels while allowing PDF lines to reflow", () => {
    expect(readingParagraphs("Read this.\nParagraph A\nDark roofs and\nroads store heat.\nParagraph B\nTrees help."))
      .toEqual([{ text: "Read this." }, { label: "Paragraph A", text: "Dark roofs and\nroads store heat." }, { label: "Paragraph B", text: "Trees help." }]);
  });
  it("keeps a question-specific passage and avoids repeating its sources", () => {
    expect(lessonReading(sources, sources[0].text)).toEqual(sources);
    const combined = `${sources[0].title}\n${sources[0].text}`;
    expect(lessonReading(sources, combined)).toEqual(sources);
    expect(lessonReading(sources, combined + "\nAdditional approved context.")[0].text).toContain("Additional approved context.");
    expect(lessonReading(sources, "A distinct question extract.")).toHaveLength(2);
  });
  it("clears previous reading and question on step change", () => {
    const store = useTutorSessionStore.getState();
    store.resetSession();
    store.setCursor({ unitId: "U", stepId: "S1", checkpoint: "enter", readingSources: sources });
    expect(useTutorSessionStore.getState().cursor?.readingSources).toEqual(sources);
    store.setCursor({ unitId: "U", stepId: "S2", checkpoint: "enter", readingSources: [] });
    expect(useTutorSessionStore.getState().cursor?.readingSources).toEqual([]);
    store.resetSession();
  });
  it("opens standalone question passages and avoids duplication when the reading area owns them", () => {
    const props = { question: { quizId: "Q", stepId: "S", prompt: "What stores heat?", options: [], passage: sources[0].text }, disabled: false, onAnswer: async () => true };
    expect(renderToStaticMarkup(<ActiveQuestion {...props} />)).toContain("<details open=");
    expect(renderToStaticMarkup(<ActiveQuestion {...props} passageInReadingArea />)).not.toContain(sources[0].text);
  });
});


describe("exact source presentation", () => {
  const id = "10000000-0000-4000-8000-000000000001";
  const source = { id: "P", title: "Example", text: "😀 हिन्दी heat and heat." };
  const focus = { id, sourceId: "P", startOffset: 17, endOffset: 21, quote: "heat" };
  it("highlights the requested occurrence without dropping original text, with Unicode offsets", () => {
    const startOffset = Array.from(source.text.slice(0, source.text.lastIndexOf("heat"))).length;
    const exact = { ...focus, startOffset, endOffset: startOffset + Array.from("heat").length };
    expect(validReadingFocus([source], exact)).toBe(true);
    const html = renderToStaticMarkup(<LessonReading sources={[source]} presentation={exact} />);
    expect(html).toContain('😀 हिन्दी heat and <mark data-presentation-target="true">heat</mark>.');
  });
  it("rejects stale IDs, mismatched quotes and partial unquoted focus", () => {
    expect(validReadingFocus([source], { ...focus, sourceId: "private-key" })).toBe(false);
    expect(validReadingFocus([source], { ...focus, quote: "invented" })).toBe(false);
    expect(validReadingFocus([source], { ...focus, quote: undefined })).toBe(false);
    const html = renderToStaticMarkup(<LessonReading sources={[source]} presentation={focus} />);
    expect(html).toContain(source.text);
    expect(html).not.toContain("<mark");
  });
});
