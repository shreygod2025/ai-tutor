# Documentation

Shiftora's one-to-one AI tutor: a spoken lesson in whatever subject one published PDF teaches, taught by an expert tutor of that subject on a board while it speaks, with the learner's answers judged and the lesson's progression decided in code. It opens from Shiftora's home page or from a partner's platform such as TCY Online. The system of record is this folder. Numbers, enum lists and route templates live in [`packages/contracts/limits.json`](../packages/contracts/limits.json) and are cited by name here, never retyped.

## Start here

| You are | Read first | Then |
|---|---|---|
| Anyone new to the product | [product/overview.md](product/overview.md) | [product/lesson-flow.md](product/lesson-flow.md), [product/teaching.md](product/teaching.md) |
| A TCY backend engineer connecting the planner | [integration/README.md](integration/README.md) | [integration/production-pipeline.md](integration/production-pipeline.md), [integration/api-reference.md](integration/api-reference.md), [integration/errors.md](integration/errors.md) |
| The person running the host | [operations/deployment.md](operations/deployment.md) | [operations/configuration.md](operations/configuration.md), [operations/capacity.md](operations/capacity.md), [operations/runbooks/README.md](operations/runbooks/README.md), [operations/cost.md](operations/cost.md) |
| A security or privacy reviewer | [operations/security.md](operations/security.md) | [operations/privacy.md](operations/privacy.md), [integration/launch-and-jwt.md](integration/launch-and-jwt.md) |
| An engineer changing the code | [architecture.md](architecture.md) | [reference/](reference/), [quality/verification.md](quality/verification.md), [contributing/agentic/README.md](contributing/agentic/README.md) |
| The academic owner of the tutor | [product/teaching.md](product/teaching.md) | [reference/tutor-brain.md](reference/tutor-brain.md): every stage from the PDF to the taught lesson, each claim tied to its function |
| Someone asking what is left | [debt.md](debt.md) | [contributing/tasks/open.md](contributing/tasks/open.md), [quality/acceptance.md](quality/acceptance.md) |

## The folders

| Folder | Holds | Audience |
|---|---|---|
| [architecture.md](architecture.md) | The system, the stack, the lesson flow, the invariants, the envelope kinds and every decision in force | Everyone who changes or reviews the code |
| [debt.md](debt.md) | Code that deviates from the architecture, one row each, with the action that removes it | Engineers and anyone asking what is left |
| [product/](product/) | What the tutor is, how one session runs, and how it teaches | Product, TCY, new engineers |
| [integration/](integration/) | TCY's guide, the launch and token contract, the HTTP API reference, the error codes, the OpenAPI file and the acceptance registry | TCY's backend engineers |
| [operations/](operations/) | Deployment, every configuration setting, capacity, cost metering and caps, security, privacy and the runbooks | Whoever runs the host |
| [reference/](reference/) | How the agent worker, the board, the DataChannel protocol and the learner's actions work | Engineers |
| [quality/](quality/) | The verify commands and gates, the evaluation lab, and how each of the ten acceptance checks is proven | Engineers, QA, TCY's reviewer |
| [contributing/](contributing/) | How to work in this repository (the agentic guide) and the delivery task boards | Contributors |

## Rules every page follows

- A page states what is. It does not narrate what was or when it changed; git holds that.
- A number, an enum list or a path template is written as its `LIMITS` symbol.
- A change to the architecture edits [architecture.md](architecture.md) in the same commit. A deviation removed deletes its row in [debt.md](debt.md).
- A new HTTP route is added to [integration/openapi.yaml](integration/openapi.yaml) in the same commit; `npm run verify:openapi` fails otherwise.

Repository entry points: [`README.md`](../README.md) for humans, [`AGENTS.md`](../AGENTS.md) for agents, [`CLAUDE.md`](../CLAUDE.md) for commands.
