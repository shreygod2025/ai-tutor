/**
 * ADR-028: the student's model and speaker choice, kept in the browser.
 *
 * Chosen on the home page and shown, read-only, in the lesson's top bar; sent as
 * `preferences` in the initialize body so the worker builds its model and speaker from
 * it. What can be chosen is what `LIMITS.session.providers` offers: the two tutor
 * models (`enums.llmProvider`), which the learner knows by Shiftora's names, Expert and
 * Fast, and the speakers (`enums.rumikVoice`), known by their names. No vendor's name
 * and no price is shown to a learner. Nothing here touches `window` at import time —
 * the module is imported by server-rendered client components, and `readPrefs()` is
 * only called from effects and handlers.
 */
import {
  LIMITS,
  llmProviderSchema,
  rumikVoiceSchema,
  type LlmProvider,
  type RumikVoice,
} from "@tutor/contracts";

export type TutorPrefs = {
  llmProvider: LlmProvider;
  /** The Rumik speaker; absent means the configured one (`DEFAULT_SPEAKER`). */
  rumikVoice?: RumikVoice;
};

/**
 * The localStorage key. Shiftora's own: a choice saved under the earlier key was made when
 * Fast was the default, and would otherwise keep a returning learner off Expert.
 */
export const PREFS_STORAGE_KEY = "shiftora.prefs";

const SPEECH_OUT = LIMITS.session.providers.speechOut;

/**
 * Expert: the stronger tutor model (Claude Sonnet), the one a lesson runs on unless the
 * learner picks Fast (DeepSeek). Typed as a member of `enums.llmProvider`, so a renamed
 * member is a compile error here.
 */
export const EXPERT_PROVIDER: LlmProvider = "anthropic";

/** Shiftora's names for the tutor models, as the learner sees them: never a vendor's. */
export const MODEL_LABEL: Readonly<Record<LlmProvider, string>> = Object.freeze({
  anthropic: "Expert",
  deepseek: "Fast",
});

/** What each model is for, in a few words under its name on the home page. */
export const MODEL_BLURB: Readonly<Record<LlmProvider, string>> = Object.freeze({
  anthropic: "Deeper explanations",
  deepseek: "Quicker replies",
});

/** The models a learner may pick: every `enums.llmProvider` member, Expert first. */
export const OFFERED_LLM_PROVIDERS: readonly LlmProvider[] = [
  EXPERT_PROVIDER,
  ...LIMITS.enums.llmProvider.filter((provider) => provider !== EXPERT_PROVIDER),
];

/** Every speaker the voice offers, in shared-contract order. */
export const RUMIK_VOICES: readonly RumikVoice[] = LIMITS.enums.rumikVoice;

/** The configured speaker (`session.providers.speechOut.speaker`). */
export const DEFAULT_SPEAKER: RumikVoice = rumikVoiceSchema.parse(SPEECH_OUT.speaker);

/**
 * Expert, whatever the worker's own default (`session.providers.llm.provider`): the home
 * page sends the model with every lesson it starts. The speaker is left unset, which the
 * worker reads as the configured one.
 */
export const DEFAULT_PREFS: Readonly<TutorPrefs> = Object.freeze({
  llmProvider: EXPERT_PROVIDER,
});

/** Just enough of `Storage` for these two functions. Injectable for tests and SSR. */
export interface PrefsStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

function defaultStorage(): PrefsStorage | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage;
  } catch {
    // Storage access can throw (privacy mode, blocked site data). Defaults then.
    return null;
  }
}

/** Every field is validated against the enum list, so a stale or edited value falls back per field. */
export function readPrefs(storage: PrefsStorage | null = defaultStorage()): TutorPrefs {
  if (storage === null) return { ...DEFAULT_PREFS };
  let raw: string | null;
  try {
    raw = storage.getItem(PREFS_STORAGE_KEY);
  } catch {
    return { ...DEFAULT_PREFS };
  }
  if (raw === null) return { ...DEFAULT_PREFS };
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { ...DEFAULT_PREFS };
  }
  const candidate = (parsed ?? {}) as Record<string, unknown>;
  const provider = llmProviderSchema.safeParse(candidate.llmProvider);
  // A speaker off the list (a retired one, a typo) falls back to the configured speaker.
  const speaker = rumikVoiceSchema.safeParse(candidate.rumikVoice);
  return {
    llmProvider: provider.success ? provider.data : DEFAULT_PREFS.llmProvider,
    ...(speaker.success ? { rumikVoice: speaker.data } : {}),
  };
}

/** Persist a choice. Silently a no-op when storage is unavailable. */
export function writePrefs(
  prefs: TutorPrefs,
  storage: PrefsStorage | null = defaultStorage(),
): void {
  if (storage === null) return;
  try {
    storage.setItem(PREFS_STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // Quota or privacy mode: the session still starts with the in-memory choice.
  }
}

function capitalize(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1);
}

/** The speaker a session with these preferences speaks with. */
export function selectedVoice(prefs: TutorPrefs): RumikVoice {
  return prefs.rumikVoice ?? DEFAULT_SPEAKER;
}

/** A readable name for the lesson's top bar and the picker: the speaker's, capitalised. */
export function selectedVoiceLabel(prefs: TutorPrefs): string {
  return capitalize(selectedVoice(prefs));
}

/** The same preferences with `voice` as the speaker; an unknown name is a thrown error. */
export function withVoice(prefs: TutorPrefs, voice: string): TutorPrefs {
  return { ...prefs, rumikVoice: rumikVoiceSchema.parse(voice) };
}
