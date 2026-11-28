/**
 * Exact lesson artifacts and prior openers through the real Postgres boundaries.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL` pointing at a migrated database),
 * because it writes rows.
 *
 * Env (the repo `.env` is not read under test): `DB_INTEGRATION`, `DATABASE_URL`, nothing else.
 */
import { randomUUID } from "node:crypto";
import { describe, expect, it } from "vitest";
import { AgentDispatchHandoffSchema, LIMITS } from "@tutor/contracts";
import { changeCheckpoint } from "@/lib/db/checkpoints";
import { query } from "@/lib/db/client";
import { saveSessionContext } from "@/lib/db/sessionContext";
import { insertSessionRecord } from "@/lib/db/sessions";
import {
  bindSessionLesson, claimLesson, completeLesson, insertLesson, replanLesson, sessionLesson,
} from "@/lib/lessons/repository";
import launchFixture from "./fixtures/tcy-demo-handoff.json";

const version = "d".repeat(64);

async function session(tenantId: string, studentId: string, lessonId: string) {
  const sessionId = randomUUID();
  await insertSessionRecord({
    sessionId, tenantId, userId: studentId, lessonPlanId: lessonId,
    mode: LIMITS.enums.mode[0], locale: LIMITS.enums.locale[0],
  });
  const handoff = AgentDispatchHandoffSchema.parse({
    contractVersion: LIMITS.session.launchContractVersion, sessionId, tenantId, studentId,
    launch: { ...launchFixture, student: { id: studentId }, lesson: { lessonId, version } },
  });
  await saveSessionContext(handoff, randomUUID(), "e".repeat(64));
  await bindSessionLesson(sessionId, tenantId, lessonId, version);
  return sessionId;
}

async function priorOpening(tenantId: string, studentId: string, lessonId: string, id: string) {
  const sessionId = await session(tenantId, studentId, lessonId);
  await query(
    `INSERT INTO session_checkpoints(session_id,tenant_id,first_joined_at,checkpoint)
     VALUES($1,$2,clock_timestamp(),$3::jsonb)`,
    [sessionId, tenantId, JSON.stringify({
      kind: "lesson", lesson: { openingSelection: { variantId: id } },
    })],
  );
  return sessionId;
}

describe.skipIf(process.env.DB_INTEGRATION !== "1")("opening persistence", () => {
  it("keeps a running session on its plan while a re-plan makes the next one, and keeps notes aligned", async () => {
    const tenantId = `opening-${randomUUID()}`;
    const lessonId = "reading";
    await insertLesson({
      tenantId, lessonId, version, title: "Reading", categoryId: "english",
      categoryName: "English", locale: "en", sourceUrl: null,
      sources: [{ id: "P1", title: "Reading", text: "Read the passage aloud." }],
    });
    await claimLesson(tenantId, lessonId, version, "prepare-job");
    const schemaVersion = LIMITS.lesson.blueprintSchemaVersion;
    const oldPlan = { schemaVersion, compilerVersion: "previous-compiler", title: "Existing prepared plan" };
    await completeLesson({
      tenantId, lessonId, version, owner: "prepare-job", status: "ready", blueprint: oldPlan,
    });
    const existing = await priorOpening(tenantId, "student", lessonId, "experience");
    // A session with no pin is pinned to the version's newest plan when it first asks.
    const started = await claimLesson(tenantId, lessonId, version, existing);
    expect(started.state === "ready" && started.lesson.blueprint).toEqual(oldPlan);
    // The compiler moves: the version is planned again while that plan is still taught.
    await query("UPDATE lessons SET target_compiler_version='previous-compiler' WHERE tenant_id=$1", [tenantId]);
    expect(await replanLesson(tenantId, lessonId, version)).not.toBeNull();
    expect((await claimLesson(tenantId, lessonId, version, "prepare-job")).state).toBe("claimed");
    const nextPlan = { schemaVersion, compilerVersion: LIMITS.lesson.compilerVersion, title: "Fresh opening bank" };
    expect(await completeLesson({
      tenantId, lessonId, version, owner: "prepare-job", status: "ready", blueprint: nextPlan,
    })).toBe(true);
    const fresh = await session(tenantId, "student", lessonId);
    const taught = await claimLesson(tenantId, lessonId, version, fresh);
    expect(taught.state === "ready" && taught.lesson.blueprint).toEqual(nextPlan);
    const recovered = await claimLesson(tenantId, lessonId, version, existing);
    expect(recovered.state).toBe("ready");
    if (recovered.state === "ready") expect(recovered.lesson.blueprint).toEqual(oldPlan);
    expect((await sessionLesson(existing, tenantId))?.blueprint).toEqual(oldPlan);
    expect((await sessionLesson(fresh, tenantId))?.blueprint).toEqual(nextPlan);
    expect(await sessionLesson(existing, "another-tenant")).toBeNull();
  });

  it("only returns a retained prior opener for this learner, tenant and lesson", async () => {
    const tenantId = `opening-${randomUUID()}`;
    const student = "student";
    const lesson = "reading";
    await priorOpening(tenantId, student, lesson, "experience");
    await priorOpening(tenantId, "different-student", lesson, "wrong-student");
    await priorOpening(`${tenantId}-other`, student, lesson, "wrong-tenant");
    await priorOpening(tenantId, student, "different-lesson", "wrong-lesson");
    const erased = await priorOpening(tenantId, student, lesson, "erased");
    await query("UPDATE sessions SET erased_at=now() WHERE id=$1", [erased]);
    const current = await session(tenantId, student, lesson);
    const operation = {
      tenantId, workerId: randomUUID(), operationId: randomUUID(),
      operation: "claim" as const, expectedRevision: 0,
    };
    const claimed = await changeCheckpoint(current, operation);
    expect(claimed).toMatchObject({ lastOpeningId: "experience" });
    // A response retry reads its saved receipt, even after another session joins.
    await priorOpening(tenantId, student, lesson, "difficulty");
    expect(await changeCheckpoint(current, operation)).toEqual(claimed);
  });
});
