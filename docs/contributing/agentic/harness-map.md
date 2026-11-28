# Harness map

One harness is wired: Claude Code. The rules it enforces live outside it, so a second
harness would point at the same files rather than carry its own copy.

## Governing rule

**Shared beats harness-specific.** If a rule matters, it belongs in a shared, vendor-neutral
artifact. The harness file only points at it. A harness file that *contains* a rule is a copy,
and copies drift silently.

| | Artifacts |
|---|---|
| **Shared / vendor-neutral** | [`AGENTS.md`](../../../AGENTS.md), [`packages/contracts/limits.json`](../../../packages/contracts/limits.json), [`.agents/hooks/`](../../../.agents/hooks/verify-schemas.py), [`.agents/skills/`](../../../.agents/skills/), [`scripts/git-hooks/`](../../../scripts/git-hooks/pre_commit.py), `docs/` |
| **Harness-specific** | [`.claude/settings.json`](../../../.claude/settings.json) and the `.claude/skills/` mirror: **configuration only; the harness holds no rule** |

A check that only the harness runs is not a check. Every real invariant ends up in
`.agents/hooks/` and in pre-commit, where it runs regardless of who or what made the edit.

## What Claude Code wires

| Capability | Where |
|---|---|
| Project instructions | [`CLAUDE.md`](../../../CLAUDE.md) and [`AGENTS.md`](../../../AGENTS.md) |
| Always-on rules | the `CLAUDE.md` "Never" list |
| Permissions | [`.claude/settings.json`](../../../.claude/settings.json) allow / ask / deny |
| Pre-tool guard | `PreToolUse: Bash` → [`deny-secrets.py`](../../../.agents/hooks/deny-secrets.py), which imports [`secret_policy.py`](../../../.agents/hooks/secret_policy.py) |
| Post-edit action | `PostToolUse: Edit\|Write` → [`verify-contracts-on-edit.py`](../../../.agents/hooks/verify-contracts-on-edit.py) |
| On-demand procedures | `.claude/skills/`, an enforced byte-identical mirror of `.agents/skills/`. See [skills.md](skills.md) |
| Machine checks | `make verify` · [`pre_commit.py`](../../../scripts/git-hooks/pre_commit.py) · CI |

## One policy, one place

The secret-leak rule lives once, in
[`.agents/hooks/secret_policy.py`](../../../.agents/hooks/secret_policy.py). The Claude Code
hook and the pre-commit scan import it. This is the `limits.json` discipline applied to the
harness: write the rule once, import it, never retype it.

[`verify-harness.py`](../../../.agents/hooks/verify-harness.py) fails the commit if the hook
adapter defines its own pattern, if the hook config carries an absolute machine path, or if
the skill mirror is stale.

## Adding a second harness

Point its configuration at `.agents/hooks/` and `.agents/skills/`. Add its adapter to
`ADAPTERS` and its config to `HOOK_CONFIGS` in `verify-harness.py` so the same drift checks
cover it. Do not copy a rule into it: `AGENTS.md`, the `CLAUDE.md` "Never" list and the verify
hooks already state every rule, and a further prose copy is one more place to forget.

## Repository enforcement boundary

Host permissions and supported hook integrations depend on the configured client; this
document does not define global product capabilities. The repo has CI in
`.github/workflows/ci.yml`, shared invariant hooks and the consolidated
`npm run verify:tutor-core` runner. Contributor skills guide the procedure; executable
tests and CI enforce behavior. Local pre-commit remains a smaller gate than the full
suite. See [verification.md](verification.md).
