# Deploy, and roll back, a release that changes the lesson plan's shape

`tutor` is the command in [README.md](README.md). A release teaches only plans of its own shape, `LIMITS.lesson.blueprintSchemaVersion`. Every plan ever made stays in `lesson_plans` (for the notes of the sessions taught it); a plan of another shape is taught to nobody new, and its topic is planned again. This release teaches shape 3, `BlueprintV3`: per learning target, teaching chunks with check intents the tutor writes each check from, and the document's own questions ([tutor-brain.md](../../reference/tutor-brain.md)). The release before it teaches shape 2, `BlueprintV2`. The steps below are the move from 2 to 3 and the way back. This release adds no migration.

## Why the order matters

- **The web and the worker change together.** The new web hands out only plans of the new shape, and the new worker refuses a plan of the earlier one. While the new web runs beside the earlier worker, a launch of a topic not yet planned again asks a worker to plan it, and the earlier worker may take it: it pays for a compile of the earlier shape, which the web refuses. The web lets go of that preparation at once (the next claimant takes it, and nothing waits for the lease to run out), but the compile is wasted and that learner's start fails. So the two deploy back to back, with no launches between, and nothing is planned again until only the new worker is registered.
- **A lesson running across the deploy starts afresh.** The new worker restores no checkpoint of the earlier shape: its session opens on a fresh lesson. So nothing may be running.
- **Every existing lesson is planned again.** Until it is, its first learner waits on the start card. The pre-warm does that for all of them, once, right after the deploy ([prewarm-lessons.md](prewarm-lessons.md)).

## Before

1. Make sure no lesson is running and no preparation holds a lease. Read-only, replacing `TTL` with `LIMITS.livekit.tokenTtlSeconds` (the window the web counts a lesson as running in):

   ```sql
   BEGIN READ ONLY;
   SELECT count(*) AS running FROM sessions
    WHERE ended_at IS NULL AND started_at > now() - TTL * interval '1 second';
   SELECT count(*) AS preparing_under_lease FROM lessons WHERE lease_expires_at > now();
   ROLLBACK;
   ```

   Both must be `0`. Tell the people who launch lessons not to start one until the last step.
2. Back up Postgres (as in [README.md](README.md#back-up-and-restore); on Railway, `pg_dump -Fc "$DATABASE_DIRECT_URL" > pre-v3-$(date +%F).dump` against the database's public address). The rollback below needs nothing from it, but a backup taken now is the way back from anything else.

## Deploy

3. Deploy the web and the agent worker back to back, the web first. On Compose:

   ```bash
   git pull
   tutor up -d --build web agent
   ```

   On Railway, deploy the web service, then the `tutor-agent` service at once.
4. Wait until the earlier worker is gone and the new one is registered: `tutor logs agent | grep "registered worker"` shows the new image, and `tutor ps agent` shows one container (on Railway, the agent's previous deployment shows as removed). Until then, start nothing.
5. List what the pre-warm would plan again, and how many paid compiles that is:

   ```bash
   tutor exec -e TUTOR_WEB_INTERNAL_URL=http://localhost:3000 web node /app/scripts/prewarm-lessons.mjs --dry-run
   ```

   On Railway, from `railway ssh` on the web service: `TUTOR_WEB_INTERNAL_URL=http://localhost:$PORT npm run lessons:prewarm -- --dry-run`.
6. Run it, without `--dry-run` (with `--limit N` to go in batches), and let it report until every topic is ready or failed ([prewarm-lessons.md](prewarm-lessons.md#do)).
7. Read what the pre-warm named at the end: a topic `degraded again, taught as it is` was made with something standing in for a compile call that failed. It is taught; run the pre-warm again later to plan it again (each run re-plans every degraded current plan, one paid compile each). Then read the plans' warnings: what each new plan was made without (a picture left out, a recording not understood) and what its compiler reported and did not refuse it for (a chunk taught in depth left with no check, a document question asked ungraded). Read-only:

   ```sql
   BEGIN READ ONLY;
   SELECT t.tenant_id, t.topic_id,
          jsonb_array_length(p.warnings) AS media_warnings,
          jsonb_array_length(COALESCE(p.blueprint->'warnings', '[]'::jsonb)) AS plan_warnings
     FROM topic_current t JOIN lesson_plans p ON p.id = t.plan_id
    WHERE jsonb_array_length(p.warnings) > 0
       OR jsonb_array_length(COALESCE(p.blueprint->'warnings', '[]'::jsonb)) > 0;
   ROLLBACK;
   ```

   A topic's own warnings are `SELECT jsonb_array_elements_text(p.blueprint->'warnings')` for its plan. They are about the document, never about a learner.
8. Tell the people who launch lessons they may start again.

## Roll back to the release of shape 2

The earlier release teaches a topic from `topic_current`, and only a plan of shape 2. After this release's pre-warm, `topic_current` points at plans of shape 3, each version's `lessons` row holds one, and a version whose re-plan failed is `failed`. Left so, the earlier release plans every topic again on its first launch (a paid compile while the learner waits), and refuses that launch while the re-plan runs: it prepares on a launch only a topic that has no plan it teaches, and each of these still has its plan of shape 2. Every plan of shape 2 is still in `lesson_plans`, so `scripts/rollback-plans.mjs` makes it current again first.

1. Stop launches, and run the read-only check in [Before](#before): both counts must be `0`.
2. Read the earlier release's shape and compiler version from its own limits, then, from the web service of this release (it carries the script), run the script as a dry run. It prints counts only:

   ```bash
   git show <that release>:packages/contracts/limits.json | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{const l=JSON.parse(s).lesson;console.log(l.blueprintSchemaVersion,l.compilerVersion)})'
   tutor exec web node /app/scripts/rollback-plans.mjs --to-schema 2 --to-compiler <that version>
   ```

   On Railway: `railway ssh` on the web service, then `npm run lessons:rollback-plans -- --to-schema 2 --to-compiler <that version>`.

   | It prints | Meaning |
   |---|---|
   | versions to restore from their plan of shape 2 | Versions that have a plan of shape 2 and whose row holds a plan of another shape, or is `failed` or `preparing`, or whose topic is current on a plan of another shape: each row gets that plan's blueprint, pages and title back and is `ready` |
   | taught as they are by that release | The plan chosen was made by that release's compiler: taught with no compile |
   | planned again by that release's own rule | The newest plan of shape 2 was made by another compiler: it is taught, and that release plans it again in its shadow, as it would have without this release |
   | versions with no plan of shape 2 | First prepared by this release, or never prepared in shape 2: that release prepares them on their first launch, or its pre-warm does (step 5) |
   | topics current on a plan of another shape; made current on their version's plan of shape 2 | The topics the earlier release would plan again, and how many of them go back to their plan of shape 2. One whose plan's document is no longer approved is left |
   | sessions pinned to a plan of another shape | Their notes under that release show each part's goal and its tasks, not the chunks' teaching or the checks asked, since it does not read shape 3; they read whole again when this release is deployed again. A session cannot carry on across the rollback, which is why none may be running |

3. Apply it: the same command with `--apply`. It refuses while a lesson is running or a preparation holds a lease. A second dry run then shows nothing to restore.
4. Deploy the earlier release's web and agent, back to back. The tables and columns are the same.
5. If the dry run counted versions with no plan of shape 2, run that release's pre-warm for them, `--dry-run` first ([prewarm-lessons.md](prewarm-lessons.md)): each is a paid compile, as its first preparation would be.
6. If this release is deployed again later, `lesson_plans` still holds its plans. Right after that deploy, before any launch, run the same script with `--to-schema 3 --to-compiler <this release's compiler version>`: each topic whose version has a plan of shape 3 is made current on it and taught with no compile (the script cleared each row's `target_compiler_version` and failures, so a re-plan's attempts start afresh). The pre-warm then plans only the rest.

## Roll back to a release of shape 1

A release of segment-shaped plans (6c2ea62 and earlier) reads only a version's `lessons` row and never `topic_current`: it would wipe a plan of another shape and compile again on the first launch, and refuse a `failed` version although its plan of shape 1 is intact. The same script, with `--to-schema 1 --to-compiler <that release's compiler version>`, puts each version's plan of shape 1 back on its row, `ready`, and leaves `topic_current` alone; the steps are those above. When the newer release is deployed again, `topic_current` still names its plans, and each topic is taught its plan again.
