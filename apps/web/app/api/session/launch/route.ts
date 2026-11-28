import { NextResponse } from "next/server";
import { LessonLaunchSchema, LIMITS } from "@tutor/contracts";
import { POST as initialize } from "../initialize/route";
import { readBoundedText,serviceFailure } from "@/lib/lessons/http";

/** TCY submits a top-level HTTPS form; credentials never enter a URL or localStorage. */
export async function POST(request: Request) {
  let raw:string;
  try {raw=await readBoundedText(request,LIMITS.upload.maxBytes);}catch(error){return serviceFailure(error);}
  if (Buffer.byteLength(raw, "utf8") > LIMITS.upload.maxBytes) {
    return NextResponse.json({ code: "request_too_large" }, { status: 413 });
  }
  const fields = new URLSearchParams(raw);
  let launch: unknown;
  try { launch = JSON.parse(fields.get("launch") ?? ""); }
  catch { return NextResponse.json({ code: "malformed_request" }, { status: 400 }); }
  // The form carries a signed lesson launch: `{ contractVersion, lessonId, student, ... }`.
  if (!LessonLaunchSchema.safeParse(launch).success) return NextResponse.json({ code: "malformed_request" }, { status: 400 });
  const result = await initialize(new Request(new URL(LIMITS.paths.sessionInitialize, request.url), {
    method: "POST",
    headers: { "content-type": "application/json", "x-forwarded-for": request.headers.get("x-forwarded-for") ?? "unknown" },
    body: JSON.stringify({ platformToken: fields.get("platformToken"), launch }),
  }));
  if (!result.ok) return result;
  const body = await result.json();
  const response = NextResponse.redirect(new URL(LIMITS.paths.sessionPage.replace("{sessionId}", body.sessionId), request.url), 303);
  for (const cookie of result.cookies.getAll()) response.cookies.set(cookie);
  response.headers.set("Cache-Control", "no-store");
  return response;
}
