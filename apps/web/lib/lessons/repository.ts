/**
 * Prepared lessons: documents, the preparation of each PDF version, immutable plans, and
 * the plan each topic and each session is taught from.
 *
 * - `documents`: one reading of a published PDF (its stored bytes, the reader, the
 *   DocumentIR, the publication report) and its state: draft, approved or withdrawn.
 * - `lessons`: the preparation of one PDF version, keyed by tenant, the publisher's
 *   `lessonId` (TCY's topic) and the SHA-256 of the bytes. One worker prepares it at a
 *   time under a lease; its status is that preparation's, and a re-read or a re-plan sets
 *   it preparing again without touching what learners are taught.
 * - `lesson_plans`: what a learner is taught, written once when a preparation completes
 *   and never changed.
 * - `topic_current`: the plan a new learner of a topic is taught. It moves to a newer plan
 *   only when that plan is ready and its document approved, and only forward: a plan of
 *   an older publication never displaces a newer one's.
 * - `session_lessons.plan_id`: the plan a session is pinned to, so a learner mid-lesson,
 *   their recovery and their notes keep the exact plan they started on.
 *
 * A plan is taught only in the shape the worker teaches (`LIMITS.lesson.blueprintSchemaVersion`,
 * `teachablePlan`). A plan of another shape is kept, for the notes of the sessions taught it,
 * and taught to nobody new: its version is planned again, and a session pinned to it is
 * pinned to the new plan once that is ready.
 */
import { createHash, randomUUID } from "node:crypto";

import { LIMITS } from "@tutor/contracts";

import { isDatabaseConfigured, query } from "@/lib/db/client";
import type { DocumentIR, PublicationReport } from "@/lib/lessonPlan/documentIr";

const PREPARE = LIMITS.lesson.prepare;
const [PREPARING, READY, FAILED] = LIMITS.enums.lessonStatus;
const [DRAFT, APPROVED, WITHDRAWN] = LIMITS.enums.documentState;
/** The plan shape the worker teaches, as SQL reads it from a blueprint (`->>'schemaVersion'`). */
const SCHEMA = String(LIMITS.lesson.blueprintSchemaVersion);

/**
 * Why a version that has only plans of another shape is not taught, when it could not be
 * planned again. Learners are told it in their own words (`learnerStatus.ts`).
 */
export const OUTDATED_PLAN_ERROR =
  "this lesson's plan was made for an earlier version of the tutor and has not been made again; publish the PDF again to prepare it";

/** Whether a plan has the shape the worker teaches. Any other is taught to nobody new. */
export function teachablePlan(blueprint: unknown): boolean {
  return (
    typeof blueprint === "object" &&
    blueprint !== null &&
    (blueprint as { schemaVersion?: unknown }).schemaVersion === LIMITS.lesson.blueprintSchemaVersion
  );
}

/**
 * Whether a plan was made with something standing in for what a failed compile call would
 * have given (a target taught from its own blocks, a review or a welcome not had): the
 * compiler marks it `usage.degraded`. It is taught like any other; the operator's
 * pre-warm plans it again.
 */
export function degradedPlan(blueprint: unknown): boolean {
  const usage = (blueprint as { usage?: { degraded?: unknown } } | null)?.usage;
  return usage?.degraded === true;
}

/** Why the pre-warm plans a topic's current plan again (`LIMITS.enums.replanReason`). */
export type ReplanReason = (typeof LIMITS.enums.replanReason)[number];
const [SHAPE, DEGRADED, COMPILER] = LIMITS.enums.replanReason;

/**
 * Why the pre-warm plans this current plan again, or null when it does not: a shape the
 * worker no longer teaches, else a degraded plan, else, when `compiler` asks for it, a
 * compiler other than the one in force (`LIMITS.lesson.compilerVersion`).
 */
export function replanReason(
  plan: Pick<PlanRow, "blueprint" | "compiler_version">,
  compiler = false,
): ReplanReason | null {
  if (!teachablePlan(plan.blueprint)) return SHAPE;
  if (degradedPlan(plan.blueprint)) return DEGRADED;
  if (compiler && plan.compiler_version !== LIMITS.lesson.compilerVersion) return COMPILER;
  return null;
}

/** The same test in SQL, on the blueprint column of `alias`. */
function degraded(alias: string): string {
  return `COALESCE((${alias}.blueprint->'usage'->'degraded')='true'::jsonb,false)`;
}

/** The same test in SQL, on the blueprint column of `alias`, with `param` bound to `SCHEMA`. */
function teachable(alias: string, param: string): string {
  return `COALESCE((${alias}.blueprint->>'schemaVersion')=${param},false)`;
}

export type DocumentState = (typeof LIMITS.enums.documentState)[number];

/** A recording or an image the document links to, with its stored copy. */
export interface LessonMedia {
  id: string;
  kind: (typeof LIMITS.enums.mediaKind)[number];
  assetId: string;
  title: string;
  /** For the tutor only: a recording's words, or what an image shows. Filled at prepare. */
  about: string;
  mimeType: string;
  sha256: string;
}

/** A picture the document has that is not stored with the lesson, and why. */
export interface LessonOmission {
  id: string;
  reason: string;
}

/** One page of the document, as the worker's lesson source reads it. */
export interface LessonPage {
  id: string;
  title: string;
  text: string;
  media?: LessonMedia[];
  /** Pictures drawn on this page that publication left out: the prepare result lists them. */
  omitted?: LessonOmission[];
}

export interface LessonRow {
  tenant_id: string;
  lesson_id: string;
  version: string;
  title: string;
  /** TCY's category, as published: its primary key and its name, both text. */
  category_id: string;
  category_name: string;
  locale: string;
  source_url: string | null;
  status: (typeof LIMITS.enums.lessonStatus)[number];
  sources: LessonPage[];
  /** The plan this preparation last produced; what learners are taught is in `lesson_plans`. */
  blueprint: unknown | null;
  error: string | null;
  lease_owner: string | null;
  attempt_count: number;
  /** The reader that turned the PDF into `sources`; '' before it was recorded. */
  extractor_version: string;
  /** The reading `sources` came from; null for a version read before documents were kept. */
  document_id: string | null;
  /** Preparations for `target_compiler_version` that failed: a failed re-plan's retries. */
  failures: number;
}

export interface DocumentRow {
  id: string;
  tenant_id: string;
  topic_id: string;
  pdf_sha256: string;
  pdf_key: string | null;
  reader_version: string;
  ir: DocumentIR;
  report: PublicationReport;
  state: DocumentState;
}

/** A plan as learners are taught it: the plan and the pages it was compiled from. */
export interface PlanRow {
  id: string;
  tenant_id: string;
  topic_id: string;
  version: string;
  document_id: string | null;
  compiler_version: string;
  title: string;
  locale: string;
  sources: LessonPage[];
  blueprint: unknown;
}

/** What a worker or a session is handed to teach or to prepare. */
export interface TeachLesson {
  lesson_id: string;
  version: string;
  title: string;
  locale: string;
  sources: LessonPage[];
  blueprint: unknown | null;
  /** The reading the pages came from, for a worker that plans from blocks. */
  ir: DocumentIR | null;
}

const COLUMNS =
  "tenant_id,lesson_id,version,title,category_id,category_name,locale,source_url,status,sources,blueprint,error,lease_owner,attempt_count,extractor_version,document_id,failures";
const DOCUMENT_COLUMNS = "id,tenant_id,topic_id,pdf_sha256,pdf_key,reader_version,ir,report,state";
const PLAN_COLUMNS =
  "id,tenant_id,topic_id,version,document_id,compiler_version,title,locale,sources,blueprint";

function rows<T>(result: T[] | undefined): T[] {
  if (!result) throw new Error("lesson persistence unavailable");
  return result;
}

function hashedTenant(tenantId: string): string {
  return createHash("sha256").update(tenantId).digest("hex");
}

/** Where a lesson's linked file is stored. The tenant is hashed: it is not a key token. */
export function lessonAssetStorageKey(tenantId: string, version: string, assetId: string): string {
  return LIMITS.paths.lessonAssetKey
    .replace("{tenantId}", hashedTenant(tenantId))
    .replace("{version}", version)
    .replace("{assetId}", assetId);
}

/** Where a lesson's PDF bytes are kept, so a better reader can read them again. */
export function lessonPdfStorageKey(tenantId: string, version: string): string {
  return LIMITS.paths.lessonPdfKey
    .replace("{tenantId}", hashedTenant(tenantId))
    .replace("{version}", version);
}

/** Whether this tenant's published documents wait for a reviewer's approval. */
export function signsOff(tenantId: string): boolean {
  return (LIMITS.lesson.publication.signOffTenants as readonly string[]).includes(tenantId);
}

export async function findLesson(
  tenantId: string,
  lessonId: string,
  version: string,
): Promise<LessonRow | null> {
  const found = rows(
    await query<LessonRow>(
      `SELECT ${COLUMNS} FROM lessons WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3`,
      [tenantId, lessonId, version],
    ),
  );
  return found[0] ?? null;
}

/** The most recently published version of a lesson. */
export async function latestLesson(tenantId: string, lessonId: string): Promise<LessonRow | null> {
  const found = rows(
    await query<LessonRow>(
      `SELECT ${COLUMNS} FROM lessons WHERE tenant_id=$1 AND lesson_id=$2 ORDER BY created_at DESC LIMIT 1`,
      [tenantId, lessonId],
    ),
  );
  return found[0] ?? null;
}

/** The reading a version's preparation works from: its own, else the newest of those bytes. */
export async function findDocument(
  tenantId: string,
  topicId: string,
  version: string,
  documentId: string | null = null,
): Promise<DocumentRow | null> {
  const found = rows(
    await query<DocumentRow>(
      `SELECT ${DOCUMENT_COLUMNS} FROM documents WHERE tenant_id=$1 AND topic_id=$2 AND pdf_sha256=$3
       ORDER BY (id::text=$4) DESC, created_at DESC LIMIT 1`,
      [tenantId, topicId, version, documentId ?? ""],
    ),
  );
  return found[0] ?? null;
}

/**
 * Record one reading of a published PDF. The same bytes read by the same reader are one
 * document; publishing it again after it was withdrawn puts it back in `state`.
 */
export async function upsertDocument(input: {
  tenantId: string;
  topicId: string;
  version: string;
  pdfKey: string;
  ir: DocumentIR;
  state: DocumentState;
}): Promise<DocumentRow> {
  const ir = JSON.stringify(input.ir);
  const found = rows(
    await query<DocumentRow>(
      `INSERT INTO documents(id,tenant_id,topic_id,pdf_sha256,pdf_key,reader_version,ir,ir_sha256,report,state)
       VALUES($1,$2,$3,$4,$5,$6,$7::jsonb,$8,$9::jsonb,$10)
       ON CONFLICT (tenant_id,topic_id,pdf_sha256,reader_version) DO UPDATE
         SET state=CASE WHEN documents.state=$11 THEN EXCLUDED.state ELSE documents.state END,
             pdf_key=COALESCE(documents.pdf_key,EXCLUDED.pdf_key),updated_at=now()
       RETURNING ${DOCUMENT_COLUMNS}`,
      [
        randomUUID(),
        input.tenantId,
        input.topicId,
        input.version,
        input.pdfKey,
        LIMITS.lesson.extractorVersion,
        ir,
        createHash("sha256").update(ir).digest("hex"),
        JSON.stringify(input.ir.report),
        input.state,
        WITHDRAWN,
      ],
    ),
  );
  return found[0];
}

/** A topic's current plan, with its version's preparation row and its document. */
export interface TopicPlan {
  plan: PlanRow;
  lesson: LessonRow;
  document: DocumentRow | null;
}

/**
 * The plan a new learner of the topic is taught, with its preparation row and document.
 * Null when the topic has no plan learners may be taught: never prepared, withdrawn,
 * waiting for approval, or a plan of a shape the worker no longer teaches (`topicPlan`
 * finds that one, so it can be planned again).
 */
export async function currentPlan(tenantId: string, topicId: string): Promise<TopicPlan | null> {
  const current = await topicPlan(tenantId, topicId);
  return current && teachablePlan(current.plan.blueprint) ? current : null;
}

/**
 * The topic's current plan whatever its shape: what is planned again when the reader, the
 * compiler or the plan's shape has moved. Null when the topic has none learners may be
 * taught: never prepared, withdrawn, or waiting for approval.
 */
export async function topicPlan(tenantId: string, topicId: string): Promise<TopicPlan | null> {
  const found = rows(
    await query<TopicPlan>(
      `SELECT to_jsonb(p) - 'warnings' - 'created_at' - 'ir_sha256' AS plan,
              (SELECT to_jsonb(x) FROM (SELECT ${COLUMNS} FROM lessons l
                 WHERE l.tenant_id=p.tenant_id AND l.lesson_id=p.topic_id AND l.version=p.version) x) AS lesson,
              (SELECT to_jsonb(y) FROM (SELECT ${DOCUMENT_COLUMNS} FROM documents d WHERE d.id=t.document_id) y) AS document
       FROM topic_current t JOIN lesson_plans p ON p.id=t.plan_id
       WHERE t.tenant_id=$1 AND t.topic_id=$2`,
      [tenantId, topicId],
    ),
  );
  const current = found[0];
  if (!current?.lesson) return null;
  if (current.document && current.document.state !== APPROVED) return null;
  return current;
}

/**
 * A version still preparing the topic's first plan learners may be taught, for a launch
 * that finds no current plan: the newest published version that is preparing and whose
 * document may be taught, of a topic with no plan of the shape the worker teaches. Its
 * first session prepares it, so a lost prepare job heals itself. A topic whose plans all
 * have another shape is one: its current plan is being made again. A topic that had plans
 * and has no current one was withdrawn, and is none.
 */
export async function preparingLesson(
  tenantId: string,
  lessonId: string,
): Promise<LessonRow | null> {
  const found = rows(
    await query<LessonRow>(
      `SELECT ${COLUMNS.split(",")
        .map((column) => `l.${column}`)
        .join(",")} FROM lessons l
       LEFT JOIN documents d ON d.id=l.document_id
       WHERE l.tenant_id=$1 AND l.lesson_id=$2 AND l.status=$3 AND (d.id IS NULL OR d.state=$4)
         AND NOT EXISTS (SELECT 1 FROM lesson_plans p WHERE p.tenant_id=l.tenant_id AND p.topic_id=l.lesson_id
                         AND ${teachable("p", "$5")})
         AND (EXISTS (SELECT 1 FROM topic_current t WHERE t.tenant_id=l.tenant_id AND t.topic_id=l.lesson_id)
              OR NOT EXISTS (SELECT 1 FROM lesson_plans p WHERE p.tenant_id=l.tenant_id AND p.topic_id=l.lesson_id))
       ORDER BY l.created_at DESC LIMIT 1`,
      [tenantId, lessonId, PREPARING, APPROVED, SCHEMA],
    ),
  );
  return found[0] ?? null;
}

/** Publishing bytes that are already stored makes that version the newest again. */
export async function republishLesson(
  tenantId: string,
  lessonId: string,
  version: string,
): Promise<void> {
  rows(
    await query(
      `UPDATE lessons SET created_at=now() WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3
       RETURNING version`,
      [tenantId, lessonId, version],
    ),
  );
}

/**
 * True, at most once per lease period, for a lesson that is `preparing` with nobody
 * preparing it: the prepare job was lost, and the caller should ask for another.
 */
export async function takeStalledPrepare(
  tenantId: string,
  lessonId: string,
  version: string,
): Promise<boolean> {
  const taken = rows(
    await query(
      `UPDATE lessons SET updated_at=now()
       WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3 AND status=$4
         AND (lease_expires_at IS NULL OR lease_expires_at<now())
         AND updated_at<now()-make_interval(secs => $5)
       RETURNING version`,
      [tenantId, lessonId, version, PREPARING, PREPARE.leaseSeconds],
    ),
  );
  return taken.length > 0;
}

/** Insert a new version. Returns null when another request registered it first. */
export async function insertLesson(lesson: {
  tenantId: string;
  lessonId: string;
  version: string;
  title: string;
  categoryId: string;
  categoryName: string;
  locale: string;
  sourceUrl: string | null;
  sources: LessonPage[];
  documentId?: string | null;
}): Promise<LessonRow | null> {
  const inserted = rows(
    await query<LessonRow>(
      `INSERT INTO lessons(tenant_id,lesson_id,version,title,category_id,category_name,locale,source_url,sources,
         extractor_version,document_id,target_compiler_version)
       VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10,$11,$12) ON CONFLICT DO NOTHING RETURNING ${COLUMNS}`,
      [
        lesson.tenantId,
        lesson.lessonId,
        lesson.version,
        lesson.title,
        lesson.categoryId,
        lesson.categoryName,
        lesson.locale,
        lesson.sourceUrl,
        JSON.stringify(lesson.sources),
        LIMITS.lesson.extractorVersion,
        lesson.documentId ?? null,
        LIMITS.lesson.compilerVersion,
      ],
    ),
  );
  return inserted[0] ?? null;
}

/**
 * The same bytes read again by the reader in force: new pages from the new reading, and
 * the version prepared again. Learners keep the plan they are taught until the new one is
 * ready. `published` when a publisher sent the bytes (the version becomes the newest and
 * takes their title); a re-read of stored bytes changes neither. Null when this reader
 * already read the row (another request got there first).
 */
export async function rereadLesson(lesson: {
  tenantId: string;
  lessonId: string;
  version: string;
  title: string | null;
  sources: LessonPage[];
  documentId: string;
  published: boolean;
}): Promise<LessonRow | null> {
  const updated = rows(
    await query<LessonRow>(
      `UPDATE lessons SET title=COALESCE($4,title),sources=$5::jsonb,extractor_version=$6,status=$7,document_id=$8,
         target_compiler_version=$9,failures=0,error=NULL,lease_owner=NULL,lease_expires_at=NULL,updated_at=now(),
         created_at=CASE WHEN $10 THEN now() ELSE created_at END
       WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3 AND extractor_version<>$6 RETURNING ${COLUMNS}`,
      [
        lesson.tenantId,
        lesson.lessonId,
        lesson.version,
        lesson.title,
        JSON.stringify(lesson.sources),
        LIMITS.lesson.extractorVersion,
        PREPARING,
        lesson.documentId,
        LIMITS.lesson.compilerVersion,
        lesson.published,
      ],
    ),
  );
  return updated[0] ?? null;
}

/** When a re-plan may start. */
export interface ReplanOptions {
  /**
   * A learner is waiting on it (a launch, or a session's claim, of a version with no plan
   * the worker teaches): a failed re-plan is tried again now, without waiting
   * `replanRetrySeconds`, while attempts remain.
   */
  now?: boolean;
  /**
   * The operator's pre-warm asks for it (a degraded current plan): planned again although
   * the compiler has not moved, as long as it is not already being prepared.
   */
  force?: boolean;
}

/**
 * Prepare a version again under the compiler in force, from the pages it has, while its
 * current plan is still taught. Once per compiler, and again after it failed: once
 * `replanRetrySeconds` have passed since (at once with `now`), until `replanAttempts`
 * preparations for this compiler have failed (publishing the PDF again starts the count
 * again). Null when there is nothing to do.
 */
export async function replanLesson(
  tenantId: string,
  lessonId: string,
  version: string,
  options: ReplanOptions = {},
): Promise<LessonRow | null> {
  const updated = rows(
    await query<LessonRow>(
      `UPDATE lessons SET status=$4,target_compiler_version=$5,
         failures=CASE WHEN target_compiler_version=$5 AND NOT $10 THEN failures ELSE 0 END,
         error=NULL,lease_owner=NULL,lease_expires_at=NULL,updated_at=now()
       WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3 AND status<>$4
         AND ($10 OR target_compiler_version<>$5
              OR (status=$6 AND failures<$7 AND ($9 OR updated_at<now()-make_interval(secs => $8))))
       RETURNING ${COLUMNS}`,
      [
        tenantId,
        lessonId,
        version,
        PREPARING,
        LIMITS.lesson.compilerVersion,
        FAILED,
        PREPARE.replanAttempts,
        PREPARE.replanRetrySeconds,
        options.now ?? false,
        options.force ?? false,
      ],
    ),
  );
  return updated[0] ?? null;
}

/**
 * Let go of a lease whose holder's result was refused (a plan of a shape the worker no
 * longer teaches, from a worker of an earlier release): the version stays `preparing` and
 * the next claimant takes it at once, instead of every claimant waiting for the lease to
 * run out. True when it was this owner's.
 */
export async function releaseLease(
  tenantId: string,
  lessonId: string,
  version: string,
  owner: string,
): Promise<boolean> {
  const released = rows(
    await query(
      `UPDATE lessons SET lease_owner=NULL,lease_expires_at=NULL,updated_at=now()
       WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3 AND lease_owner=$4 AND status=$5
       RETURNING version`,
      [tenantId, lessonId, version, owner, PREPARING],
    ),
  );
  return released.length > 0;
}

/** Publishing a version that failed to prepare puts it back in the queue. */
export async function retryLesson(
  tenantId: string,
  lessonId: string,
  version: string,
): Promise<LessonRow | null> {
  const updated = rows(
    await query<LessonRow>(
      `UPDATE lessons SET status=$4,error=NULL,lease_owner=NULL,lease_expires_at=NULL,target_compiler_version=$6,
         failures=0,updated_at=now(),created_at=now()
       WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3 AND status=$5 RETURNING ${COLUMNS}`,
      [tenantId, lessonId, version, PREPARING, FAILED, LIMITS.lesson.compilerVersion],
    ),
  );
  return updated[0] ?? null;
}

export type LessonClaim =
  | { state: "claimed"; lesson: TeachLesson }
  | { state: "ready"; lesson: TeachLesson }
  | { state: "held" }
  | { state: "failed"; error: string }
  | { state: "missing" };

async function irOf(documentId: string | null): Promise<DocumentIR | null> {
  if (!documentId) return null;
  const found = rows(
    await query<{ ir: DocumentIR }>("SELECT ir FROM documents WHERE id=$1", [documentId]),
  );
  return found[0]?.ir ?? null;
}

async function planLesson(planId: string): Promise<TeachLesson | null> {
  const found = rows(
    await query<PlanRow>(`SELECT ${PLAN_COLUMNS} FROM lesson_plans WHERE id=$1`, [planId]),
  );
  const plan = found[0];
  if (!plan) return null;
  return {
    lesson_id: plan.topic_id,
    version: plan.version,
    title: plan.title,
    locale: plan.locale,
    sources: plan.sources,
    blueprint: plan.blueprint,
    ir: await irOf(plan.document_id),
  };
}

async function rowLesson(lesson: LessonRow): Promise<TeachLesson> {
  return {
    lesson_id: lesson.lesson_id,
    version: lesson.version,
    title: lesson.title,
    locale: lesson.locale,
    sources: lesson.sources,
    blueprint: lesson.blueprint,
    ir: await irOf(lesson.document_id),
  };
}

/** The plans of a PDF version: its newest that may be taught, and whether it has others. */
async function versionPlans(
  tenantId: string,
  lessonId: string,
  version: string,
): Promise<{ teachable: string | null; outdated: boolean }> {
  const found = rows(
    await query<{ id: string; teachable: boolean }>(
      `SELECT id,${teachable("p", "$4")} AS teachable FROM lesson_plans p
       WHERE tenant_id=$1 AND topic_id=$2 AND version=$3 ORDER BY 2 DESC, created_at DESC LIMIT 1`,
      [tenantId, lessonId, version, SCHEMA],
    ),
  );
  const newest = found[0];
  return { teachable: newest?.teachable ? newest.id : null, outdated: newest !== undefined && !newest.teachable };
}

/** The newest plan of a PDF version that may be taught, by id. */
async function newestPlan(
  tenantId: string,
  lessonId: string,
  version: string,
): Promise<string | null> {
  return (await versionPlans(tenantId, lessonId, version)).teachable;
}

/**
 * A PDF version's plans as its status reads them: whether it has one learners may be
 * taught, and whether it has only plans of a shape the worker no longer teaches.
 */
export async function versionPlanState(
  tenantId: string,
  lessonId: string,
  version: string,
): Promise<{ teachable: boolean; outdated: boolean }> {
  const plans = await versionPlans(tenantId, lessonId, version);
  return { teachable: plans.teachable !== null, outdated: plans.outdated };
}

const UUID = /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/iu;

/**
 * The session a claim's owner names: a session's worker claims under its session id; a
 * prepare job's owner is not a uuid and names no session. Compared as a uuid, so the lookup
 * is the primary key's.
 */
function ownerSession(owner: string): string | null {
  return UUID.test(owner) ? owner : null;
}

/**
 * A worker asks for a lesson.
 *
 * A session (its id is the owner, pinned to this version) is taught its pinned plan, or
 * pinned now to the version's newest plan: a learner never waits on a re-plan. A pin to a
 * plan of a shape the worker no longer teaches counts as none. A session whose version
 * has no plan it may be taught, and a prepare job, go to the lease: `claimed` means this
 * owner prepares it, `held` that another worker is, `ready` that there is nothing to do.
 * A version whose plans all have another shape is planned again first, so the lease can
 * be taken. One statement decides the lease, so two workers can never both be told
 * `claimed`. A plan of another shape is never handed out.
 */
export async function claimLesson(
  tenantId: string,
  lessonId: string,
  version: string,
  owner: string,
): Promise<LessonClaim> {
  const plans = await versionPlans(tenantId, lessonId, version);
  const session = rows(
    await query<{ plan_id: string | null; teachable: boolean }>(
      `SELECT s.plan_id,${teachable("p", "$5")} AS teachable
       FROM session_lessons s LEFT JOIN lesson_plans p ON p.id=s.plan_id
       WHERE s.session_id=$1::uuid AND s.tenant_id=$2 AND s.lesson_id=$3 AND s.version=$4`,
      [ownerSession(owner), tenantId, lessonId, version, SCHEMA],
    ),
  )[0];
  if (session) {
    let planId = session.teachable ? session.plan_id : null;
    if (!planId && plans.teachable) planId = await pinPlan(owner, tenantId, lessonId, version, plans.teachable);
    const pinned = planId ? await planLesson(planId) : null;
    if (pinned) return { state: "ready", lesson: pinned };
  }
  if (!plans.teachable && plans.outdated) await replanLesson(tenantId, lessonId, version, { now: true });
  const claimed = rows(
    await query<LessonRow>(
      `UPDATE lessons SET lease_owner=$4,lease_expires_at=now() + ($5 * interval '1 second'),
         attempt_count=attempt_count + CASE WHEN lease_owner=$4 THEN 0 ELSE 1 END,updated_at=now()
       WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3 AND status=$6
         AND (lease_owner IS NULL OR lease_owner=$4 OR lease_expires_at<now())
       RETURNING ${COLUMNS}`,
      [tenantId, lessonId, version, owner, PREPARE.leaseSeconds, PREPARING],
    ),
  );
  if (claimed[0]) return { state: "claimed", lesson: await rowLesson(claimed[0]) };
  const current = await findLesson(tenantId, lessonId, version);
  if (!current) return { state: "missing" };
  if (current.status === READY) {
    const newest = await newestPlan(tenantId, lessonId, version);
    const plan = newest ? await planLesson(newest) : null;
    if (plan) return { state: "ready", lesson: plan };
    if (teachablePlan(current.blueprint)) return { state: "ready", lesson: await rowLesson(current) };
    return { state: "failed", error: OUTDATED_PLAN_ERROR };
  }
  if (current.status === FAILED) return { state: "failed", error: current.error ?? "" };
  return { state: "held" };
}

/**
 * Pin a session to a plan, once: a session with no plan, or pinned to a plan of a shape
 * the worker no longer teaches, is pinned to `planId`; one pinned to a plan it is taught
 * keeps it. Returns the plan it is pinned to.
 */
async function pinPlan(
  owner: string,
  tenantId: string,
  lessonId: string,
  version: string,
  planId: string,
) {
  const pinned = rows(
    await query<{ plan_id: string }>(
      `WITH pinned AS (
         UPDATE session_lessons s SET plan_id=$5
         WHERE s.session_id=$1::uuid AND s.tenant_id=$2 AND s.lesson_id=$3 AND s.version=$4
           AND NOT EXISTS (SELECT 1 FROM lesson_plans p WHERE p.id=s.plan_id AND ${teachable("p", "$6")})
         RETURNING plan_id
       )
       SELECT plan_id FROM pinned
       UNION ALL
       SELECT plan_id FROM session_lessons
       WHERE session_id=$1::uuid AND tenant_id=$2 AND lesson_id=$3 AND version=$4 AND NOT EXISTS (SELECT 1 FROM pinned)`,
      [ownerSession(owner), tenantId, lessonId, version, planId, SCHEMA],
    ),
  );
  return pinned[0]?.plan_id ?? planId;
}

/**
 * Make a plan the topic's current one, when it may be: of the shape the worker teaches,
 * its document approved (a version read before documents were kept may only replace a
 * current plan, never revive a topic that was withdrawn), and never over a plan of a more
 * recently published version.
 */
async function promotePlan(planId: string): Promise<boolean> {
  const promoted = rows(
    await query<{ plan_id: string }>(
      `WITH candidate AS (
         SELECT p.id,p.tenant_id,p.topic_id,p.document_id,l.created_at AS published
         FROM lesson_plans p
         JOIN lessons l ON l.tenant_id=p.tenant_id AND l.lesson_id=p.topic_id AND l.version=p.version
         LEFT JOIN documents d ON d.id=p.document_id
         WHERE p.id=$1 AND ${teachable("p", "$3")} AND (d.state=$2 OR (p.document_id IS NULL AND EXISTS (
           SELECT 1 FROM topic_current t WHERE t.tenant_id=p.tenant_id AND t.topic_id=p.topic_id)))
       )
       INSERT INTO topic_current(tenant_id,topic_id,document_id,plan_id)
       SELECT tenant_id,topic_id,document_id,id FROM candidate
       ON CONFLICT (tenant_id,topic_id) DO UPDATE
         SET document_id=EXCLUDED.document_id,plan_id=EXCLUDED.plan_id,updated_at=now()
         WHERE (SELECT l.created_at FROM lesson_plans p
                JOIN lessons l ON l.tenant_id=p.tenant_id AND l.lesson_id=p.topic_id AND l.version=p.version
                WHERE p.id=topic_current.plan_id) <= (SELECT published FROM candidate)
       RETURNING plan_id`,
      [planId, APPROVED, SCHEMA],
    ),
  );
  return promoted.length > 0;
}

/**
 * The lease holder's result. False when the lease was lost or the lesson is not pending.
 *
 * Ready: the plan is written once into `lesson_plans`, the session that prepared it is
 * pinned to it, and the topic moves to it when it may. Failed: the version says why, the
 * failure is counted against the compiler it was for (`replanLesson` retries), and
 * whatever plan the topic is taught stays.
 */
export async function completeLesson(input: {
  tenantId: string;
  lessonId: string;
  version: string;
  owner: string;
  status: typeof READY | typeof FAILED;
  blueprint?: unknown;
  sources?: LessonPage[];
  error?: string;
}): Promise<boolean> {
  const planId = randomUUID();
  const updated = rows(
    await query<{ plan_id: string | null }>(
      `WITH done AS (
         UPDATE lessons SET status=$5,blueprint=CASE WHEN $5=$9 THEN $6::jsonb ELSE blueprint END,
           failures=CASE WHEN $5=$9 THEN 0 ELSE failures+1 END,
           sources=COALESCE($7::jsonb,sources),error=$8,lease_owner=NULL,lease_expires_at=NULL,updated_at=now()
         WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3 AND lease_owner=$4 AND status=$10
         RETURNING tenant_id,lesson_id,version,title,locale,sources,blueprint,status,document_id
       ), plan AS (
         INSERT INTO lesson_plans(id,tenant_id,topic_id,version,document_id,ir_sha256,compiler_version,title,locale,
           sources,blueprint,warnings)
         SELECT $11,d.tenant_id,d.lesson_id,d.version,d.document_id,
           (SELECT ir_sha256 FROM documents WHERE id=d.document_id),
           COALESCE(d.blueprint->>'compilerVersion',''),d.title,d.locale,d.sources,d.blueprint,
           COALESCE(d.blueprint->'usage'->'mediaWarnings','[]'::jsonb)
         FROM done d WHERE d.status=$9
         RETURNING id
       )
       SELECT (SELECT id FROM plan) AS plan_id FROM done`,
      [
        input.tenantId,
        input.lessonId,
        input.version,
        input.owner,
        input.status,
        input.blueprint === undefined ? null : JSON.stringify(input.blueprint),
        input.sources === undefined ? null : JSON.stringify(input.sources),
        input.error ?? null,
        READY,
        PREPARING,
        planId,
      ],
    ),
  );
  if (!updated.length) return false;
  if (updated[0].plan_id) {
    // The session that prepared it is taught exactly this plan.
    await pinPlan(input.owner, input.tenantId, input.lessonId, input.version, updated[0].plan_id);
    await promotePlan(updated[0].plan_id);
  }
  return true;
}

/** Pin a session to the version it started on, and to the plan it is taught when there is one. */
export async function bindSessionLesson(
  sessionId: string,
  tenantId: string,
  lessonId: string,
  version: string,
  planId: string | null = null,
): Promise<void> {
  rows(
    await query(
      `INSERT INTO session_lessons(session_id,tenant_id,lesson_id,version,plan_id) VALUES($1,$2,$3,$4,$5)
       ON CONFLICT DO NOTHING RETURNING session_id`,
      [sessionId, tenantId, lessonId, version, planId],
    ),
  );
}

/**
 * A publisher publishes stored bytes again: a withdrawn document comes back (as a draft
 * for a tenant that signs off), and an approved one's newest plan becomes current.
 */
export async function republishDocument(
  tenantId: string,
  topicId: string,
  version: string,
): Promise<DocumentRow | null> {
  const found = rows(
    await query<DocumentRow>(
      `UPDATE documents SET state=CASE WHEN state=$4 THEN $5 ELSE state END,updated_at=now()
       WHERE id=(SELECT id FROM documents WHERE tenant_id=$1 AND topic_id=$2 AND pdf_sha256=$3
                 ORDER BY created_at DESC LIMIT 1)
       RETURNING ${DOCUMENT_COLUMNS}`,
      [tenantId, topicId, version, WITHDRAWN, signsOff(tenantId) ? DRAFT : APPROVED],
    ),
  );
  const document = found[0] ?? null;
  if (document?.state === APPROVED) {
    const plan = await newestPlan(tenantId, topicId, version);
    if (plan) await promotePlan(plan);
  }
  return document;
}

/**
 * A reviewer approves a topic's document: the newest unless `version` names one. Its
 * newest plan, once ready, becomes the topic's current plan. Null when there is none.
 */
export async function approveDocument(
  tenantId: string,
  topicId: string,
  version?: string,
): Promise<{ document: DocumentRow; lesson: LessonRow | null } | null> {
  const found = rows(
    await query<DocumentRow>(
      `UPDATE documents SET state=$4,updated_at=now()
       WHERE tenant_id=$1 AND topic_id=$2 AND pdf_sha256=COALESCE($3,(
         SELECT l.version FROM lessons l WHERE l.tenant_id=$1 AND l.lesson_id=$2 ORDER BY l.created_at DESC LIMIT 1))
       RETURNING ${DOCUMENT_COLUMNS}`,
      [tenantId, topicId, version ?? null, APPROVED],
    ),
  );
  if (!found.length) return null;
  const approved = found[0].pdf_sha256;
  const plan = await newestPlan(tenantId, topicId, approved);
  if (plan) await promotePlan(plan);
  return { document: found[0], lesson: await findLesson(tenantId, topicId, approved) };
}

/**
 * A publisher withdraws a topic: every document of it is withdrawn and no new learner is
 * taught it. Sessions already running finish on their pinned plan. False when the topic
 * was never published.
 */
export async function withdrawTopic(tenantId: string, topicId: string): Promise<boolean> {
  const lessons = rows(
    await query<{ version: string }>(
      "SELECT version FROM lessons WHERE tenant_id=$1 AND lesson_id=$2 LIMIT 1",
      [tenantId, topicId],
    ),
  );
  if (!lessons.length) return false;
  rows(
    await query(
      `WITH withdrawn AS (
         UPDATE documents SET state=$3,updated_at=now() WHERE tenant_id=$1 AND topic_id=$2 RETURNING id
       )
       DELETE FROM topic_current WHERE tenant_id=$1 AND topic_id=$2 RETURNING plan_id`,
      [tenantId, topicId, WITHDRAWN],
    ),
  );
  return true;
}

function hasAsset(sources: LessonPage[], assetId: string): boolean {
  return sources.some((page) => page.media?.some((item) => item.assetId === assetId));
}

/** What a session is taught: its plan, else its pinned copy from before plans, else its version. */
const SESSION_LESSON = `COALESCE(
  (SELECT to_jsonb(p) || jsonb_build_object('lesson_id',p.topic_id) FROM lesson_plans p WHERE p.id=s.plan_id),
  s.compiled_lesson,
  to_jsonb(l))`;

/** The stored key of a file that belongs to the lesson this session is pinned to. */
export async function sessionLessonAssetKey(
  sessionId: string,
  tenantId: string,
  assetId: string,
): Promise<string | null> {
  if (!isDatabaseConfigured()) return null;
  const found = rows(
    await query<{ version: string; sources: LessonPage[] }>(
      `SELECT s.version,${SESSION_LESSON}->'sources' AS sources
       FROM session_lessons s
       JOIN lessons l ON l.tenant_id=s.tenant_id AND l.lesson_id=s.lesson_id AND l.version=s.version
       WHERE s.session_id=$1 AND s.tenant_id=$2`,
      [sessionId, tenantId],
    ),
  );
  const lesson = found[0];
  if (!lesson || !hasAsset(lesson.sources, assetId)) return null;
  return lessonAssetStorageKey(tenantId, lesson.version, assetId);
}

/** The stored key of a lesson's own file, for the worker that prepares or teaches it. */
export async function lessonAssetKey(
  tenantId: string,
  lessonId: string,
  version: string,
  assetId: string,
): Promise<string | null> {
  const found = rows(
    await query<{ sources: LessonPage[] }>(
      `SELECT sources FROM lessons WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3
       UNION ALL
       SELECT sources FROM lesson_plans WHERE tenant_id=$1 AND topic_id=$2 AND version=$3`,
      [tenantId, lessonId, version],
    ),
  );
  if (!found.some((lesson) => hasAsset(lesson.sources, assetId))) return null;
  return lessonAssetStorageKey(tenantId, version, assetId);
}

/**
 * What a publisher or a launch is told about a topic's lesson, in TCY's names: the newest
 * published version's preparation, its document's state and its publication report.
 *
 * `status` says whether that version can be taught (`plans`, `versionPlanState`).
 * `preparing` while a preparation of it runs, and while its only plans have an earlier
 * shape and the re-plan that failed has attempts left (it is tried again by itself).
 * `ready` when it has a plan learners may be taught, also after a re-plan of it failed: it
 * stays the lesson it was. `failed`, with why, when it has none and none is coming: its
 * preparation failed, its re-plan's `replanAttempts` are spent, or its only plans have an
 * earlier shape and making it again did not start.
 */
export function lessonStatus(
  lesson: LessonRow,
  document: DocumentRow | null,
  plans: { teachable: boolean; outdated: boolean },
) {
  const retrying =
    lesson.status === FAILED && plans.outdated && lesson.failures < PREPARE.replanAttempts;
  const status =
    lesson.status === PREPARING || (!plans.teachable && retrying)
      ? PREPARING
      : plans.teachable
        ? READY
        : FAILED;
  const error = status !== FAILED ? null : lesson.status === FAILED ? lesson.error : OUTDATED_PLAN_ERROR;
  return {
    categoryId: lesson.category_id,
    categoryName: lesson.category_name,
    topicId: lesson.lesson_id,
    topicName: lesson.title,
    version: lesson.version,
    status,
    ...(error ? { error } : {}),
    ...(document ? { state: document.state, report: document.report } : {}),
  };
}

/**
 * A topic whose current plan has a shape the worker no longer teaches, or is degraded, or
 * (asked for) was made by another compiler, and its version's preparation.
 */
export interface OutdatedTopic {
  tenantId: string;
  topicId: string;
  version: string;
  status: (typeof LIMITS.enums.lessonStatus)[number];
  error: string | null;
  /** Preparations of it for the compiler in force that failed. */
  failures: number;
  /** Its current plan is taught but degraded (`degradedPlan`), not of an earlier shape. */
  degraded: boolean;
  /** Why it is listed (`replanReason`); only on a listing asked for with `compiler`. */
  reason?: ReplanReason;
  /** The compiler that made its current plan; only on a listing asked for with `compiler`. */
  compilerVersion?: string;
}

/**
 * Every topic whose current plan has a shape the worker no longer teaches, or is degraded,
 * of one tenant or of all: what the pre-warm plans again (`scripts/prewarm-lessons.mjs`).
 * With `compiler`, also every topic whose current plan a compiler other than
 * `LIMITS.lesson.compilerVersion` made, and each topic says why it is listed and which
 * compiler made its plan. A topic that is withdrawn or waiting for approval is not taught,
 * and not listed. Its version's status is `preparing` while it is being planned again; a
 * topic whose new plan is current and whole (and, with `compiler`, of the compiler in
 * force) leaves the list, and one whose new plan is degraded again stays, `ready`.
 */
export async function outdatedTopics(
  tenantId: string | null = null,
  options: { compiler?: boolean } = {},
): Promise<OutdatedTopic[]> {
  const compiler = options.compiler === true;
  const found = rows(
    await query<OutdatedTopic & { teachable: boolean; compilerVersion: string }>(
      `SELECT t.tenant_id AS "tenantId",t.topic_id AS "topicId",l.version,l.status,l.error,l.failures,
              (${teachable("p", "$1")} AND ${degraded("p")}) AS degraded,
              ${teachable("p", "$1")} AS teachable,p.compiler_version AS "compilerVersion"
       FROM topic_current t
       JOIN lesson_plans p ON p.id=t.plan_id
       JOIN lessons l ON l.tenant_id=p.tenant_id AND l.lesson_id=p.topic_id AND l.version=p.version
       LEFT JOIN documents d ON d.id=t.document_id
       WHERE (NOT ${teachable("p", "$1")} OR ${degraded("p")} OR ($4::boolean AND p.compiler_version<>$5))
         AND (d.id IS NULL OR d.state=$2) AND ($3::text IS NULL OR t.tenant_id=$3)
       ORDER BY t.tenant_id,t.topic_id`,
      [SCHEMA, APPROVED, tenantId, compiler, LIMITS.lesson.compilerVersion],
    ),
  );
  return found.map(({ teachable: whole, compilerVersion, ...topic }): OutdatedTopic =>
    compiler
      ? { ...topic, reason: !whole ? SHAPE : topic.degraded ? DEGRADED : COMPILER, compilerVersion }
      : topic,
  );
}

/** The lesson a session is pinned to, whole: its blueprint is what the notes are built from. */
export async function sessionLesson(
  sessionId: string,
  tenantId: string,
): Promise<LessonRow | null> {
  if (!isDatabaseConfigured()) return null;
  const found = rows(
    await query<{ lesson: LessonRow }>(
      `SELECT ${SESSION_LESSON} AS lesson FROM session_lessons s
       JOIN lessons l ON l.tenant_id=s.tenant_id AND l.lesson_id=s.lesson_id AND l.version=s.version
       WHERE s.session_id=$1 AND s.tenant_id=$2`,
      [sessionId, tenantId],
    ),
  );
  return found[0]?.lesson ?? null;
}
