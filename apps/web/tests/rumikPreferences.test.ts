import { expect, it } from "vitest";
import { LIMITS, SessionPreferencesSchema } from "@tutor/contracts";

import { DEFAULT_PREFS, EXPERT_PROVIDER, readPrefs, withVoice, writePrefs } from "@/lib/prefs";

it("carries the chosen Rumik speaker through storage and the launch contract", () => {
  let raw = "";
  const storage = { getItem: () => raw || null, setItem: (_key: string, value: string) => { raw = value; } };
  const chosen = withVoice(DEFAULT_PREFS, LIMITS.enums.rumikVoice[1]);
  writePrefs(chosen, storage);
  expect(readPrefs(storage)).toEqual(chosen);
  expect(chosen.llmProvider).toBe(EXPERT_PROVIDER);
  expect(SessionPreferencesSchema.parse(chosen).rumikVoice).toBe(chosen.rumikVoice);
  // No speaker on the launch means the configured one; an unknown speaker is refused.
  expect(SessionPreferencesSchema.parse(DEFAULT_PREFS).rumikVoice).toBeUndefined();
  expect(() => SessionPreferencesSchema.parse({ ...chosen, rumikVoice: "unknown" })).toThrow();
});

it("discards an invalid saved Rumik speaker", () => {
  const saved = { ...DEFAULT_PREFS, rumikVoice: "unknown" };
  expect(readPrefs({ getItem: () => JSON.stringify(saved), setItem() {} }).rumikVoice).toBeUndefined();
});
