# Local Review: feat/dlq-maxconcurrency-lifecycle-invoke

**Reviewed**: 2026-12-15
**Author**: local worker (Kiro)
**Branch**: `feat/dlq-maxconcurrency-lifecycle-invoke` (commit `c7b67ec`) → `main`
**Mode**: Local review (no PR exists; branch not pushed, so nothing was published to GitHub)
**Decision**: APPROVE with comments

## QA & Verification Guidance
- **Risk Assessment & Migration Notes**: All four features are opt-in and backwards compatible. Existing examples regenerate to identical `template.yml` (12 of 19 regenerate cleanly in this environment; see Validation). Adding `dlq` to an existing queue creates a new queue and changes the source queue's properties in place (no replacement). Changing an existing bucket to add `lifecycle` is an in-place update. No new env vars, no version bump.
- **Behavioral Changes to Verify**:
  - `dlq` on a queue adds a `<queue>-dlq` queue visible to `polls`/`send`/`paths.sqs`.
  - SQS event source mapping gains `ScalingConfig` / `FunctionResponseTypes` only when the new poll keys are set.
  - Bucket gets `LifecycleConfiguration` only when `lifecycle` is set.
  - A function with `invoke` gains an inline `lambda:InvokeFunction` policy scoped to `<target>-${Stage}`.
- **Testing Hints for QA**:
  1. Deploy `example/dlqfeatures` to a dev stage; send a message that makes `worker` throw and confirm it lands in `<prefix>-jobs-dlq-<stage>` after `maxreceivecount` (3) receives.
  2. Confirm the `worker` event source mapping shows Maximum concurrency 10 and "Report batch item failures" in the console.
  3. Confirm the `data` bucket's Management tab shows both lifecycle rules, and that `worker` can invoke `reporter` (and not `dlqwatcher`).
  4. Deploy a FIFO queue with `dlq` and confirm the stack accepts the FIFO dead-letter queue.

## Technical Summary
Small, focused change that follows existing patterns (schema + `load.py` defaults pass + Jinja template + validation). Generated CloudFormation is correct by inspection and tests cover happy paths, defaults, FIFO, name conflicts and schema rejections. The remaining concerns are ergonomics and unverified-in-AWS behaviour, not defects.

## Findings

### CRITICAL
None

### HIGH
None

### MEDIUM
1. **Bare `dlq:` (null) is rejected with an unhelpful message.** `queues: {n: {dlq: }}` fails with `{'dlq': None} is not valid under any of the given schemas`. Users writing `dlq:` to mean "defaults" (consistent with how null queues work) will hit this. `src/easysam/load.py` (`process_default_queues`) deliberately skips non-dict values for the schema to report. Suggested fix: treat `None` as `{}` (and keep rejecting other types), or document that `dlq: {}` is required for defaults. `docs/RESOURCE_REFERENCE.md` only shows the object form.

2. **CloudFormation acceptance not verified.** Nothing was deployed and no `cfn-lint`/`sam validate` was run. The properties follow documented schemas, but this is unproven end to end.

### LOW
1. **`maxreceivecount` minimum of 1 is permissive for Lambda consumers.** AWS recommends a higher value for Lambda pollers (retries/throttling can burn receives). Consider documenting a recommended minimum rather than constraining the schema. `src/easysam/schemas.json`.

2. **`dlq.message_retention_period` is retained on the source queue's `dlq` dict** (only the companion queue consumes it). Harmless, but the in-memory shape is redundant. `src/easysam/load.py`.

3. **Logical ID collision risk is pre-existing but newly reachable.** Logical IDs strip hyphens, so a user queue `jobsdlq` would collide with `jobs-dlq` (both `<prefix>jobsdlqQueue`). The explicit-name conflict check only compares exact names. Low likelihood; a normalized-name check would close it. `src/easysam/load.py`.

4. **Test gaps.** No test for a DLQ used in `send` or an API Gateway `sqs` path, no test for FIFO DLQ rendering in the template (only the loaded data), and no test for lifecycle on a rule with an empty prefix. `tests/test_dlq_features.py`.

5. **`invoke` is not wired to local mode.** `easysam local` ignores it (expected, but undocumented). `docs/RESOURCE_REFERENCE.md`.

## Validation Results

| Check | Result |
|---|---|
| Type check | Skipped (no type checker configured) |
| Lint (`ruff check .`) | Pass for changed code; 3 pre-existing E501/other errors identical on clean tree |
| Tests (`pytest tests`) | Pass (108 passed) |
| Build | Skipped (no build step; `easysam generate` on `example/dlqfeatures` succeeded) |
| Regression (examples before/after) | 19 templates identical; 7 examples (`aoss`, `appwitherrors`, `conditionals`, 4× `prismarine*`) fail `generate` in this environment before and after, so that comparison is weak for them |

Additional probes run during review: FIFO source + `dlq` renders a FIFO DLQ (`...-dlq-${Stage}.fifo`, `FifoQueue: true`); lifecycle with `prefix: ''` omits `Prefix`; bare `dlq:` rejected (Finding M1).

## Files Reviewed
- `src/easysam/schemas.json` — Modified
- `src/easysam/local_schemas.json` — Modified
- `src/easysam/template.j2` — Modified
- `src/easysam/load.py` — Modified
- `src/easysam/validate_schema.py` — Modified
- `tests/test_dlq_features.py` — Added
- `example/dlqfeatures/**` — Added
- `example/README.md`, `README.md`, `docs/RESOURCE_REFERENCE.md`, `CHANGELOG.md` — Modified
