import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import ts from "typescript";

const tsModules = new Map();
function tsUrl(name) {
  if (tsModules.has(name)) return tsModules.get(name);
  let src = readFileSync(resolve("src", name + ".ts"), "utf8").replaceAll(
    "import.meta.env",
    '({ VITE_API_ENABLED: "true" })',
  );
  let out = ts.transpileModule(src, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  out = out.replace(/from "\.\/([^".]+)"/g, (_, dep) => `from "${tsUrl(dep)}"`);
  const url = "data:text/javascript;base64," + Buffer.from(out).toString("base64");
  tsModules.set(name, url);
  return url;
}

test("f2-study-api maps server quiz without leaking answer keys prior to submission", async () => {
  const f2Api = await import(tsUrl("f2-study-api"));
  const mapped = f2Api.mapPublicSetToStudySet(
    {
      set_id: "set-123",
      workspace_id: "ws-1",
      title: "Cold Chain Quiz",
      kind: "quiz",
      status: "READY",
      engine: "ollama",
      offline_extractive: false,
      release_ready: true,
      validation_message: "Verified",
      stale: false,
      config: {},
      source_ids: ["doc-id"],
      source_snapshot_digest: "a".repeat(64),
      resource_digest: "b".repeat(64),
      item_count: 1,
      verified_count: 1,
      review_required_count: 0,
      rejected_count: 0,
      mastered_ids: [],
      generation_issues: [],
      source_issues: [],
      items: [
        {
          item_id: "q-1",
          position: 0,
          kind: "quiz",
          prompt: "Nhớ: Theo quy tắc Cold-chain intake?",
          options: [
            { option_id: "A", text: "Accept" },
            { option_id: "B", text: "Reject" },
          ],
          source_locators: [
            { doc_id: "doc-id", doc_name: "rules.pdf", page_number: 1, start_line: 1, end_line: 4 },
          ],
          support_status: "SUPPORTED",
        },
      ],
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    },
    { kind: "quiz", sourceIds: ["doc-id"], count: 5, difficulty: "medium", focus: "" },
  );

  assert.equal(mapped.backendSetId, "set-123");
  assert.equal(mapped.engine, "ollama");
  assert.equal(mapped.isVerified, true);
  assert.equal(mapped.backendStatus, "READY");
  assert.equal(mapped.items[0].citation.docId, "doc-id");
  assert.equal(mapped.items[0].citation.file, "rules.pdf");
  assert.equal(mapped.items[0].topic, "rules.pdf");
  assert.equal(mapped.items[0].correctIndex, undefined);
  assert.equal(mapped.items[0].answer, "");
  assert.deepEqual(mapped.items[0].optionIds, ["A", "B"]);
});

test("f2-study-api maps StudyJobPayload for F5 recovery and generates Idempotency-Key requests cleanly", async () => {
  const f2Api = await import(tsUrl("f2-study-api"));
  const job = {
    job_id: "job-async-1",
    workspace_id: "ws-1",
    kind: "quiz",
    title: "Cold Chain Quiz",
    status: "PROCESSING",
    set_id: null,
    config: {
      kind: "quiz",
      source_ids: ["doc-1"],
      count: 6,
      difficulty: "challenge",
      focus: "definitions",
      language: "en",
      style: "cloze",
    },
    source_ids: ["doc-1"],
    source_snapshot_digest: "c".repeat(64),
    error_code: null,
    error_message: null,
    created_at: "2026-12-03T00:00:00Z",
    updated_at: "2026-12-03T00:00:05Z",
  };
  const restored = f2Api.mapJobToPendingStudySet(job);
  assert.equal(restored.backendJobId, "job-async-1");
  assert.equal(restored.status, "generating");
  assert.equal(restored.config.difficulty, "hard");
  assert.equal(restored.config.language, "en");
  assert.equal(restored.config.style, "cloze");
});

test("Studio.tsx and StudySession.tsx integrate F2 backend API and keep honest verification badges", () => {
  const studioSrc = readFileSync(resolve("src/Studio.tsx"), "utf8");
  assert.match(studioSrc, /generateStudySetApi/);
  assert.match(studioSrc, /listStudySetsApi/);
  assert.match(studioSrc, /listStudyJobsApi/);
  assert.match(studioSrc, /getStudyJobApi/);
  assert.match(studioSrc, /renameStudySetApi/);
  assert.match(studioSrc, /deleteStudySetApi/);
  assert.match(studioSrc, /offlineExtractive:\s*true/);

  const f2ApiSrc = readFileSync(resolve("src/f2-study-api.ts"), "utf8");
  assert.match(f2ApiSrc, /Idempotency-Key/);

  const sessionSrc = readFileSync(resolve("src/StudySession.tsx"), "utf8");
  assert.match(sessionSrc, /startStudyPracticeApi/);
  assert.match(sessionSrc, /submitQuizPracticeApi/);
  assert.match(sessionSrc, /flashcardActionApi/);
  assert.match(sessionSrc, /Open unverified draft/);
  assert.match(sessionSrc, /RESOURCE_NOT_READY/);
  assert.match(sessionSrc, /SOURCE_CHANGED/);
});
