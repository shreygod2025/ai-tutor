/* Verify the TCY handoff: the lesson contract's worked examples against the code that admits them. */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { buildSync } = require('esbuild');
const root = path.resolve(__dirname, '..');
const read = name => JSON.parse(fs.readFileSync(path.join(root, name), 'utf8'));
const runtimeModule = { exports: {} };
const runtimeSource = buildSync({ entryPoints: [path.join(root, 'packages/contracts/src/index.ts')], bundle: true, platform: 'node', format: 'cjs', write: false }).outputFiles[0].text;
vm.runInNewContext(runtimeSource, { module: runtimeModule, exports: runtimeModule.exports, require, URL, TextEncoder });
const C = runtimeModule.exports;
const registry = read('docs/integration/integration-status.json');
const entries = new Map(registry.contracts.map(entry => [entry.id, entry]));
assert.equal(entries.size, registry.contracts.length);
assert.deepEqual([...entries.keys()], ['lesson-v1'], 'the lesson contract is the only way in');
for (const entry of entries.values()) {
  for (const field of ['contractSource', 'schema', 'guide']) if (entry[field]) assert.ok(fs.existsSync(path.join(root, entry[field])), entry[field]);
  for (const ref of entry.entryPointLimitRefs) assert.equal(typeof ref.split('.').reduce((value, key) => value?.[key], C.LIMITS), 'string', ref);
}
// The lesson contract's worked examples are the ones the guide prints.
const lessonEntry = entries.get('lesson-v1');
assert.equal(lessonEntry.implemented, true);
assert.equal(lessonEntry.productionAccepted, true);
assert.equal(lessonEntry.jointProductionAccepted, false);
assert.equal(lessonEntry.deployed, false);
assert.equal(lessonEntry.contractVersion, C.LIMITS.lesson.launchContractVersion);
const lessonExample = name => read('docs/integration/lesson-v1/' + name + '.example.json');
C.LessonPublishRequestSchema.parse(lessonExample('publish'));
C.LessonStatusResponseSchema.parse(lessonExample('status'));
C.LessonValidationResponseSchema.parse(lessonExample('validate'));
const lessonLaunch = C.LessonLaunchSchema.parse(lessonExample('launch'));
const lessonClaims = lessonExample('jwt-claims');
C.PlatformJwtClaimsSchema.parse(lessonClaims);
const lessonDigest = createHash('sha256').update(C.canonicalLaunchJson(lessonExample('launch'))).digest('hex');
assert.equal(lessonClaims.launchSha256, lessonDigest, 'lesson launch digest drift');
assert.equal(lessonClaims.sub, lessonLaunch.student.id);
assert.equal(lessonClaims.topicId, lessonLaunch.topicId);
assert.equal(lessonClaims.sid, lessonLaunch.plannerSessionId);
assert.equal(lessonClaims.mode, C.LIMITS.enums.mode[0]);
assert.ok(lessonClaims.exp - lessonClaims.iat <= C.LIMITS.jwt.maxTtlSeconds);
const lessonGuide = fs.readFileSync(path.join(root, lessonEntry.guide), 'utf8');
assert.ok(lessonGuide.includes(lessonDigest), 'the guide prints a stale launch digest');
assert.ok(lessonGuide.includes(C.canonicalLaunchJson(lessonExample('launch'))), 'the guide prints a stale canonical launch');
assert.ok(lessonGuide.includes(C.LIMITS.lesson.launchContractVersion), 'the guide names another contract version');
// What the guide promises about sizes is what the code enforces.
assert.ok(lessonGuide.includes(`Up to ${C.LIMITS.materials.maxPdfPages} pages`), 'the guide states another page limit');
assert.ok(lessonGuide.includes(`up to ${C.LIMITS.lesson.prepare.maxTopicIdChars} characters`), 'the guide states another id length');
console.log(JSON.stringify({ lessonV1: 'accepted', examples: ['publish', 'status', 'validate', 'launch', 'jwt-claims'], launchSha256: lessonDigest }, null, 2));
