/**
 * An upload carries the student's own words as its request.
 *
 * `environment: "node"` means React effects never run, so the draft hand-off is
 * checked through the pure `uploadRequest` and the composer's markup.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { ChatComposer, UPLOAD_DEFAULT_REQUEST, uploadRequest } from "@/components/tutor/ChatComposer";

describe("uploadRequest", () => {
  it("uses what the student typed", () => {
    expect(uploadRequest("  solve question 3  ")).toBe("solve question 3");
  });

  it("falls back to a plain request when nothing was typed", () => {
    expect(uploadRequest("   ")).toBe(UPLOAD_DEFAULT_REQUEST);
    expect(uploadRequest(undefined)).toBe(UPLOAD_DEFAULT_REQUEST);
  });

  it("caps the words like any sent line", () => {
    const cap = LIMITS.session.slides.maxStudentTextChars;
    expect(uploadRequest("x".repeat(cap + 20))).toHaveLength(cap);
  });
});

describe("ChatComposer", () => {
  it("renders the attach control beside the field", () => {
    const markup = renderToStaticMarkup(
      <ChatComposer onSend={() => undefined} draftRef={{ current: null }} attachSlot={<button>attach</button>} />,
    );
    expect(markup).toContain("composer__attach");
    expect(markup).toContain("Message to your tutor");
  });
});
