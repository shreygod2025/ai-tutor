import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it } from "vitest";
import { DataChannelEnvelopeSchema, LIMITS, type DevTraceEnvelope } from "@tutor/contracts";
import { DevTraceLog, DevTracePanel } from "@/components/tutor/DevTracePanel";
import { useDevTraceStore } from "@/store/useDevTraceStore";

const entry = (sequence: number, patch: Partial<DevTraceEnvelope> = {}): DevTraceEnvelope => {
  const parsed = DataChannelEnvelopeSchema.parse({
    kind: "DEV_TRACE", topic: "tutor.control.v1",
    sessionId: "11111111-1111-4111-8111-111111111111", syncEpochUs: String(sequence + 1),
    sequence, category: "extraction", title: `entry ${sequence}`, ...patch,
  });
  if (parsed.kind !== "DEV_TRACE") throw new Error("unreachable");
  return parsed;
};

const store = () => useDevTraceStore.getState();
beforeEach(() => store().clear());

describe("the tutor's reasoning log", () => {
  it("renders nothing, not even its toggle, until the worker publishes an entry", () => {
    expect(renderToStaticMarkup(<DevTracePanel />)).toBe("");
  });

  it("shows a closed toggle with the entry count once the worker has opted in", () => {
    store().apply(entry(0));
    store().apply(entry(1, { category: "turn", title: "Beat teach · segment s1" }));
    const html = renderToStaticMarkup(<DevTraceLog entries={store().entries} onClear={() => {}} />);
    expect(html).toContain('aria-label="Show how the tutor is thinking"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain(">2<");
    expect(html).not.toContain("Beat teach"); // the log itself stays behind the toggle
  });

  it("opened, names what the tutor is referring to now and quotes the paragraphs behind it", () => {
    store().apply(entry(0, { title: "Split into 12 paragraphs" }));
    store().apply(entry(1, {
      category: "turn", title: "Beat teach · segment s1: Not a race", detail: "key idea: steady pace",
      refs: [{ id: "P2", label: "grounded in", text: "<b>Astronomy</b> is a discipline" }],
    }));
    const html = renderToStaticMarkup(<DevTraceLog entries={store().entries} onClear={() => {}} defaultOpen />);
    expect(html).toContain("Referring to now");
    expect(html.indexOf("Referring to now")).toBeLessThan(html.indexOf("Split into 12 paragraphs"));
    expect(html).toContain("<code>P2</code>");
    expect(html).toContain("&lt;b&gt;Astronomy&lt;/b&gt;"); // document text is text, never markup
    expect(html).toContain(">Reasoning<");
    expect(html).toContain(">live<");
  });

  it("ignores the worker's replay of entries it already holds, and keeps order", () => {
    store().apply(entry(0));
    store().apply(entry(1));
    store().apply({ ...entry(0), syncEpochUs: "99" });
    store().apply(entry(2));
    expect(store().entries.map((item) => item.sequence)).toEqual([0, 1, 2]);
    expect(store().entries[0].syncEpochUs).toBe("1");
  });

  it("keeps a restarted worker's new entries even though its sequence starts again", () => {
    store().apply(entry(0, { title: "Beat teach · segment s1" }));
    store().apply(entry(0, { title: "Beat check · segment s3" }));
    expect(store().entries).toHaveLength(2);
  });

  it("is a ring bounded by LIMITS.datachannel.devTrace.maxEntries", () => {
    const max = LIMITS.datachannel.devTrace.maxEntries;
    for (let sequence = 0; sequence < max + 5; sequence += 1) store().apply(entry(sequence));
    expect(store().entries).toHaveLength(max);
    expect(store().entries[0].sequence).toBe(5);
  });
});
