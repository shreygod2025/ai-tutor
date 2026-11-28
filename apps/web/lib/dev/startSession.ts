/**
 * The home page's way to start a lesson: upload the PDF, park the boot payload, return
 * the session id. The caller navigates.
 */
import { LIMITS } from "@tutor/contracts";

import { sessionBootStorageKey } from "@/components/tutor/SessionProvider";
import type { TutorPrefs } from "@/lib/prefs";

/** Just enough of `Storage` to park the boot payload. Injectable for tests. */
export interface BootPayloadSink {
  setItem(key: string, value: string): void;
}

export interface StartSessionDeps {
  fetchImpl?: typeof fetch;
  /** Defaults to `window.sessionStorage`. */
  storage?: BootPayloadSink | null;
}

export class StartSessionError extends Error {
  constructor(
    readonly step: "initialize",
    message: string,
  ) {
    super(message);
    this.name = "StartSessionError";
  }
}

/**
 * Never surface a raw response body to the student. A failing route answers with
 * a JSON error envelope (`{"code":"persistence_unavailable",…}`), and rendering
 * that verbatim puts an internal error code on a projector.
 *
 * The ONE thing taken out of such an envelope is a `message`, and only when the
 * route wrote one for a person to read. The lesson-plan lane depends on it: an
 * uploader whose PDF is a scan needs to hear "this PDF has no readable text",
 * not "the lesson could not be started", and that sentence is the route's own
 * copy rather than an exception. `code` is never shown, a non-string `message`
 * is ignored, and anything that still looks like machine output — an error
 * class name, a stack, a code word — falls back. Everything else is unchanged.
 */
async function failureText(response: Response, fallback: string): Promise<string> {
  const text = await response.text().catch(() => "");
  const trimmed = text.trim();
  if (trimmed === "") return fallback;
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    return readableMessage(trimmed) ?? fallback;
  }
  return trimmed;
}

/** The longest error message the picker will render. Past this it is not copy. */
const MAX_MESSAGE_CHARS = 200;

/** A route's own plain-English `message`, or null when the body carries none. */
function readableMessage(body: string): string | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null) return null;
  const message = (parsed as { message?: unknown }).message;
  if (typeof message !== "string") return null;
  const trimmed = message.trim();
  if (!trimmed || trimmed.length > MAX_MESSAGE_CHARS) return null;
  // A sentence, not an identifier: reject snake_case codes, stack frames and
  // anything that reads as a symbol rather than as something said to a person.
  if (!/\s/.test(trimmed) || /^[a-z0-9_]+$/.test(trimmed)) return null;
  if (/[\r\n\t]/.test(trimmed)) return null;
  return trimmed;
}

/**
 * The lesson the picker is about to start: a lesson-plan PDF, with the recordings and
 * images it links when the uploader has them as files, or a demo lesson.
 */
export type LessonChoice =
  | { kind: "upload"; file: File; media?: File[] }
  /** A lesson of the demo catalogue, by its id: the server reads its PDF. */
  | { kind: "demo"; id: string };

export interface LessonStartOptions {
  preferences: Pick<TutorPrefs, "llmProvider" | "rumikVoice">;
  learnerName?: string;
  durationMinutes?: number;
}

/**
 * The route answers with the initialize payload itself; the boot data is parked here
 * under the session id and `/session/<id>` reads it back.
 */
async function brokeredStart(
  path: string,
  init: RequestInit,
  deps: StartSessionDeps,
): Promise<{ sessionId: string }> {
  const response = await (deps.fetchImpl ?? fetch)(path, {
    method: "POST",
    credentials: "same-origin",
    ...init,
  });
  if (!response.ok) {
    throw new StartSessionError(
      "initialize",
      await failureText(response, "the lesson could not be started"),
    );
  }
  const session = (await response.json()) as { sessionId: string };
  const storage =
    deps.storage !== undefined
      ? deps.storage
      : typeof window === "undefined"
        ? null
        : window.sessionStorage;
  storage?.setItem(sessionBootStorageKey(session.sessionId), JSON.stringify(session));
  return { sessionId: session.sessionId };
}

/** Start the lesson the picker selected. */
export async function startLesson(
  choice: LessonChoice,
  options: LessonStartOptions,
  deps: StartSessionDeps = {},
): Promise<{ sessionId: string }> {
  const common = {
    preferences: options.preferences,
    ...(options.learnerName?.trim() ? { learnerName: options.learnerName.trim() } : {}),
    ...(options.durationMinutes ? { durationMinutes: options.durationMinutes } : {}),
  };
  // multipart, because the PDF's bytes are the request. Every other field
  // rides alongside it as a form field rather than as a second request.
  const form = new FormData();
  if (choice.kind === "demo") {
    // A demo lesson is named, never sent: the server has its PDF.
    form.set("demoLesson", choice.id);
  } else {
    form.set("file", choice.file);
    // The recordings and images the PDF links, when the uploader has them as files.
    for (const item of choice.media ?? []) form.append("media", item);
  }
  form.set("options", JSON.stringify(common));
  return brokeredStart(LIMITS.paths.devLessonPlanUpload, { body: form }, deps);
}
