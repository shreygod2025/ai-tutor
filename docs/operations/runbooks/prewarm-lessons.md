# Plan existing lessons again after the plan's shape or its compiler changes

`tutor` is the command in [README.md](README.md).

## When

Once, right after deploying a release whose lesson plan has a new shape (`LIMITS.lesson.blueprintSchemaVersion` changed). The release of shape 3 (`BlueprintV3`: teaching chunks, check intents and the document's own questions) is one: with `blueprintSchemaVersion` 3, every plan of shape 2 is unteachable, and the pre-warm lists and plans again every topic current on one. Its whole procedure, the pre-warm a step of it, and the way back are [release-lesson-plans.md](release-lesson-plans.md). After a rollback, the release rolled back to runs its own pre-warm for the topics it has no plan of its shape for; after deploying this release again, `scripts/rollback-plans.mjs --to-schema 3` first makes its kept plans current, so the pre-warm plans only the rest.

With `--compiler`, also right after deploying a release whose compiler changed (`LIMITS.lesson.compilerVersion`) when that release wants every topic taught its compiler's plan before anyone launches it. Without the flag, a compiler change alone lists nothing.

## What learners see without it

A topic whose current plan has an earlier shape is taught to nobody until it is planned again. The first learner to open it starts that re-plan and waits on the start card ("Preparing your lesson") while it runs, a minute or more; a publisher's status poll says `preparing` meanwhile. Nothing breaks, but every existing topic costs its first learner that wait. The pre-warm does the waiting instead.

A session pinned to an earlier-shape plan (one that was running across the upgrade) is moved to the new plan when its worker next asks for the lesson, and starts that lesson afresh: the worker restores no checkpoint of the earlier shape. Its downloaded notes then follow the new plan.

A topic whose current plan another compiler made is taught that plan. Its first launch starts its re-plan in the background, and that learner, and every one who launches it before the new plan is ready, is taught the plan the other compiler made. The pre-warm with `--compiler` lists every such topic beside the earlier-shape and degraded ones and plans it again, so the new plan is current before anyone launches it.

A plan can also come out **degraded**: a compile call failed after its retries and something stood in for what it would have given (a target taught from its own blocks, a review or a welcome not had; the plan's `usage.degraded` and `usage.degradedBy`). It is taught as it is. The pre-warm lists every topic whose current plan is degraded, beside the earlier-shape ones, and plans it again on each run that finds it; a topic whose new plan is degraded again is named at the end and stays taught.

## What it costs

Each re-plan is one compile the agent worker pays for, at the model rates in `LIMITS.cost`. The command prints how many it will start before it starts any. With `--compiler`, every topic whose current plan another compiler made is one compile more: after a compiler change, that is every topic not planned since. The count is of the listed topics not already being made; one whose attempts are spent, or whose re-plan for the compiler in force is already made, is counted and then reported `not started`, and costs nothing. A re-plan that fails is tried again by itself: by status polls and the pre-warm once `LIMITS.lesson.prepare.replanRetrySeconds` have passed, and at once by a learner who opens it, until `LIMITS.lesson.prepare.replanAttempts` attempts have failed; each attempt is another compile. Until then its status says `preparing`.

## Do

The command is `npm run lessons:prewarm` (`make lessons-prewarm ARGS="..."`), `node scripts/prewarm-lessons.mjs` in the web image. It talks to the web app's internal route `GET`/`POST /api/internal/lessons/replan` with the worker's secret, so run it where the web app is reachable on its internal address, with `TUTOR_WEB_INTERNAL_URL` and `WORKER_SHARED_SECRET` set. The worker must be running: it does the compiles. With `--compiler`, it must be this release's worker, and the only one registered (as in [release-lesson-plans.md](release-lesson-plans.md#deploy), step 4): a re-plan a worker of another release takes is compiled, and paid for, by that release's compiler, made current, and then not planned again for this compiler by a launch, a publish of the same PDF or the pre-warm.

| Flag | Does |
|---|---|
| `--dry-run` | Lists every topic it would plan again and how many compiles that is; starts nothing |
| `--compiler` | Also lists, and plans again, every topic whose current plan a compiler other than `LIMITS.lesson.compilerVersion` made. Use it after a release that changes the compiler and wants every topic planned again before it is launched. Each such topic is one paid compile |
| `--limit N` | Starts at most `N` re-plans. Run it again for the next `N` |
| `--tenant ID` | Only that tenant's topics. Production's uploads are all under `LIMITS.lesson.bench.tenantId` |

1. After the upgrade is up and healthy, list what it would do:

   ```bash
   tutor exec -e TUTOR_WEB_INTERNAL_URL=http://localhost:3000 web node /app/scripts/prewarm-lessons.mjs --dry-run
   ```

   On the Railway deployment, from a shell on the web service (`railway ssh`, service `web`):

   ```bash
   TUTOR_WEB_INTERNAL_URL=http://localhost:$PORT npm run lessons:prewarm -- --dry-run
   ```

   It prints `N topic(s) have a plan of an earlier shape`, one line per topic (tenant, topic, version, status), and `this run starts M re-plan(s), each a compile the worker pays for`.

   After a compiler change, add `--compiler` to the command (`node /app/scripts/prewarm-lessons.mjs --compiler --dry-run`; on Railway `npm run lessons:prewarm -- --compiler --dry-run`). The first line then also counts `C a plan made by a compiler other than the worker's (compilerVersion ...)`, each topic's line ends with why it is listed (`shape`, `degraded`, or `compiler` and the compiler that made its plan), and the count says how many of each it starts: `this run starts M re-plan(s), each a compile the worker pays for (S shape, D degraded, C compiler)`. A plan of an earlier shape is `shape`, and a degraded one `degraded`, whatever compiler made it.
2. Check `M` against what you expect to spend. Then run it with the same flags, without `--dry-run` (with `--limit N` to go in batches):

   ```bash
   tutor exec -e TUTOR_WEB_INTERNAL_URL=http://localhost:3000 web node /app/scripts/prewarm-lessons.mjs --limit 20
   ```

3. It reports `R ready, P preparing, F failed` each time that changes, until every topic it started is ready or failed. A worker takes `LIMITS.lesson.prepare.maxConcurrentJobs` prepare jobs at once; a job it turns away is dispatched again by the command's own polling after `LIMITS.lesson.prepare.leaseSeconds`, so a long list takes waves. The command stops waiting after two leases per wave.
4. It ends with `done in ...: R ready, F failed, S still preparing` and exits `0` only when every topic it started is ready. With `--compiler` it also counts `K made by another compiler`, and exits `0` only when each topic it started is ready on a plan of the compiler in force.

## Afterwards

- `F failed`: each failed topic is printed with its reason. It is tried again by itself after `replanRetrySeconds`; run the command again later to see it through, or publish its PDF again (a bench upload: upload it again), which starts the count again.
- `S still preparing`: the worker is slow or down ([worker-crash.md](worker-crash.md)). Run the command again: it watches topics already being made and starts nothing twice.
- `K made by another compiler` (with `--compiler`): each is named, `made again by compiler X, not Y`. A worker of another release took its re-plan: the topic is taught the plan it made, and is not planned again for this compiler (see [Do](#do)). Before starting more, make sure only this release's worker is registered.
- Run `--dry-run` once more, with `--compiler` if you used it. Nothing listed means every topic is on a plan the worker teaches whole (and, with `--compiler`, of the compiler in force).
- A bench PDF uploaded again after the upgrade is read again by the newer reader and planned once more: one more compile, by design, since the newer reader reads it better.
