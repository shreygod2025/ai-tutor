import { describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";
import {
  DEFAULT_PREFS,
  DEFAULT_SPEAKER,
  EXPERT_PROVIDER,
  MODEL_BLURB,
  MODEL_LABEL,
  OFFERED_LLM_PROVIDERS,
  PREFS_STORAGE_KEY,
  RUMIK_VOICES,
  readPrefs,
  selectedVoice,
  selectedVoiceLabel,
  withVoice,
  writePrefs,
} from "@/lib/prefs";

class MemoryStorage {
  readonly items = new Map<string, string>();
  getItem(key: string) {
    return this.items.get(key) ?? null;
  }
  setItem(key: string, value: string) {
    this.items.set(key, value);
  }
}

describe("ADR-028 tutor preferences", () => {
  it("defaults to Expert and leaves the speaker to the configured one", () => {
    expect(EXPERT_PROVIDER).toBe("anthropic");
    expect(LIMITS.enums.llmProvider).toContain(EXPERT_PROVIDER);
    expect(DEFAULT_PREFS).toEqual({ llmProvider: EXPERT_PROVIDER });
    expect(MODEL_LABEL[DEFAULT_PREFS.llmProvider]).toBe("Expert");
    expect(DEFAULT_SPEAKER).toBe(LIMITS.session.providers.speechOut.speaker);
    expect(selectedVoice(DEFAULT_PREFS)).toBe(DEFAULT_SPEAKER);
    expect(readPrefs(null)).toEqual(DEFAULT_PREFS);
    expect(PREFS_STORAGE_KEY).toBe("shiftora.prefs");
  });

  it("offers every model session.providers offers, Expert first, and every Rumik speaker", () => {
    expect([...OFFERED_LLM_PROVIDERS].sort()).toEqual([...LIMITS.enums.llmProvider].sort());
    expect(OFFERED_LLM_PROVIDERS[0]).toBe(EXPERT_PROVIDER);
    expect(RUMIK_VOICES).toEqual(LIMITS.enums.rumikVoice);
    expect(RUMIK_VOICES).toContain(DEFAULT_SPEAKER);
  });

  it("names the models Expert and Fast, never by vendor, and shows no price", () => {
    expect(MODEL_LABEL).toEqual({ anthropic: "Expert", deepseek: "Fast" });
    for (const provider of LIMITS.enums.llmProvider) {
      const shown = `${MODEL_LABEL[provider]} ${MODEL_BLURB[provider]}`;
      expect(shown).not.toMatch(/claude|anthropic|deepseek|haiku|sonnet|opus|\$|₹|token/i);
    }
  });

  it("round-trips a choice through storage under tutor.prefs", () => {
    const storage = new MemoryStorage();
    const choice = withVoice(DEFAULT_PREFS, LIMITS.enums.rumikVoice[2]);
    writePrefs(choice, storage);
    expect(JSON.parse(storage.getItem(PREFS_STORAGE_KEY) ?? "{}")).toEqual(choice);
    expect(readPrefs(storage)).toEqual(choice);
    expect(selectedVoice(readPrefs(storage))).toBe(LIMITS.enums.rumikVoice[2]);
  });

  it("falls back per field when a stored value is off the enum list", () => {
    const storage = new MemoryStorage();
    storage.setItem(
      PREFS_STORAGE_KEY,
      JSON.stringify({ llmProvider: "claude", rumikVoice: LIMITS.enums.rumikVoice[1] }),
    );
    expect(readPrefs(storage)).toEqual({
      llmProvider: DEFAULT_PREFS.llmProvider,
      rumikVoice: LIMITS.enums.rumikVoice[1],
    });
    storage.setItem(PREFS_STORAGE_KEY, "{not json");
    expect(readPrefs(storage)).toEqual(DEFAULT_PREFS);
  });

  it("drops a stored Sarvam voice, a retired speaker and a stale gender field", () => {
    const storage = new MemoryStorage();
    storage.setItem(
      PREFS_STORAGE_KEY,
      JSON.stringify({
        llmProvider: DEFAULT_PREFS.llmProvider,
        gender: "male",
        voice: "shruti",
        rumikVoice: "shubh",
      }),
    );
    expect(readPrefs(storage)).toEqual(DEFAULT_PREFS);
    expect(Object.keys(readPrefs(storage))).toEqual(["llmProvider"]);
  });

  it("does not touch window at import time and survives a throwing storage", () => {
    expect(typeof window).toBe("undefined");
    const broken = {
      getItem() {
        throw new Error("SecurityError");
      },
      setItem() {
        throw new Error("QuotaExceededError");
      },
    };
    expect(readPrefs(broken)).toEqual(DEFAULT_PREFS);
    expect(() => writePrefs(DEFAULT_PREFS, broken)).not.toThrow();
  });

  it("labels a speaker by its capitalised name, never the voice vendor's, and refuses an unknown one", () => {
    const cap = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);
    const chosen = withVoice(DEFAULT_PREFS, LIMITS.enums.rumikVoice[1]);
    expect(selectedVoiceLabel(chosen)).toBe(cap(LIMITS.enums.rumikVoice[1]));
    expect(selectedVoiceLabel(DEFAULT_PREFS)).toBe(cap(DEFAULT_SPEAKER));
    expect(selectedVoiceLabel(chosen)).not.toMatch(/rumik|mulberry/i);
    expect(() => withVoice(DEFAULT_PREFS, "shruti")).toThrow();
  });
});
