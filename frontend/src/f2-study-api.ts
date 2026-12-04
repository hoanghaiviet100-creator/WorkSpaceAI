import { ApiError, request } from "./api";
import type { StudyCitation, StudyConfig, StudyItem, StudySet } from "./study-model";

export type StudySourceLocatorPayload = {
  doc_id: string;
  doc_name?: string | null;
  doc_version?: string;
  doc_hash?: string;
  page_number: number;
  chunk_id?: string;
  start_line: number;
  end_line: number;
  evidence_quote?: string;
  verification_status?: string;
};

export type StudySetPublicItem = {
  item_id: string;
  position: number;
  kind: "quiz" | "flashcards";
  prompt: string;
  options?: Array<{ option_id: string; text: string }>;
  mastered?: boolean;
  source_locators: StudySourceLocatorPayload[];
  support_status: "SUPPORTED" | "REVIEW_REQUIRED" | "REJECTED";
  support_code?: string | null;
  support_message?: string | null;
};

export type StudySetPublicPayload = {
  set_id: string;
  workspace_id: string;
  title: string;
  kind: "quiz" | "flashcards";
  status: NonNullable<StudySet["backendStatus"]>;
  engine: "ollama" | "gemini" | "mock" | "extractive";
  offline_extractive: boolean;
  release_ready: boolean;
  validation_message: string;
  stale: boolean;
  config: Record<string, unknown>;
  source_ids: string[];
  source_snapshot_digest: string;
  resource_digest: string;
  item_count: number;
  verified_count: number;
  review_required_count: number;
  rejected_count: number;
  mastered_ids: string[];
  last_score_percent?: number | null;
  last_result?: QuizSubmitPayload | null;
  active_session_id?: string | null;
  generation_issues: Array<{ code: string; message: string }>;
  source_issues: Array<{ code: string; message: string; doc_id?: string }>;
  items: StudySetPublicItem[];
  created_at: string;
  updated_at: string;
};

export type StudyJobPayload = {
  job_id: string;
  workspace_id: string;
  kind: "quiz" | "flashcards";
  title?: string | null;
  status: "PENDING" | "PROCESSING" | "DONE" | "FAILED";
  set_id?: string | null;
  config: Record<string, unknown>;
  source_ids: string[];
  source_snapshot_digest: string;
  error_code?: string | null;
  error_message?: string | null;
  created_at: string;
  updated_at: string;
};

export type GenerateStudySetResponse = {
  status: string;
  message: string;
  job_id?: string | null;
  set_id?: string | null;
  job?: StudyJobPayload | null;
  engine?: string;
  offline_extractive?: boolean;
  generation_issues?: Array<{ code: string; message: string }>;
  source_issues?: Array<{ code: string; message: string; doc_id?: string }>;
  study_set: StudySetPublicPayload | null;
};

export type ListStudyJobsResponse = {
  workspace_id: string;
  jobs: StudyJobPayload[];
};

export type GetStudyJobResponse = {
  workspace_id: string;
  job: StudyJobPayload;
  study_set: StudySetPublicPayload | null;
};

export type QuizPracticeStartPayload = {
  session_id: string;
  set_id: string;
  kind: "quiz";
  status: "IN_PROGRESS" | "SUBMITTED";
  practice_mode: "verified_practice" | "verified_subset" | "unverified_draft";
  is_verified: boolean;
  requested_count: number;
  actual_count: number;
  questions: Array<{
    question_id: string;
    question: string;
    options: Array<{ option_id: string; text: string }>;
    support_status: "SUPPORTED" | "REVIEW_REQUIRED" | "REJECTED";
  }>;
  result?: QuizSubmitPayload | null;
};

export type QuizSubmitPayload = {
  session_id: string;
  set_id: string;
  practice_mode: "verified_practice" | "verified_subset" | "unverified_draft";
  is_verified: boolean;
  total_count: number;
  answered_count: number;
  correct_count: number;
  score_percent: number;
  items: Array<{
    question_id: string;
    selected_option_id: string | null;
    correct_option_id: string;
    is_correct: boolean;
    explanation: string;
    support_status: "SUPPORTED" | "REVIEW_REQUIRED" | "REJECTED";
    source_refs: StudySourceLocatorPayload[];
  }>;
};

export type FlashcardPracticePayload = {
  session_id: string;
  set_id: string;
  kind: "flashcards";
  practice_mode: "verified_practice" | "verified_subset" | "unverified_draft";
  is_verified: boolean;
  actual_count: number;
  current_index: number;
  card_id: string;
  front: string;
  revealed: boolean;
  back: string | null;
  source_refs: StudySourceLocatorPayload[] | null;
  support_status: "SUPPORTED" | "REVIEW_REQUIRED" | "REJECTED";
  mastered_ids: string[];
};

export function toStudyCitation(
  loc: StudySourceLocatorPayload | undefined,
  fallbackDocId: string,
): StudyCitation {
  if (!loc) {
    return {
      docId: fallbackDocId,
      file: "Source document",
      page: 1,
      startLine: 1,
      endLine: 1,
      quote: "",
    };
  }
  return {
    docId: loc.doc_id,
    file: loc.doc_name || "Source document",
    page: loc.page_number || 1,
    startLine: loc.start_line || 1,
    endLine: loc.end_line || loc.start_line || 1,
    quote: loc.evidence_quote ?? "",
    docHash: loc.doc_hash,
    docVersion: loc.doc_version,
  };
}

export function mapPublicSetToStudySet(
  payload: StudySetPublicPayload,
  config: StudyConfig,
): StudySet {
  const masteredMap = Object.fromEntries(
    payload.mastered_ids.map((id) => [id, true]),
  );
  const lastItemsById = new Map(
    (payload.last_result?.items ?? []).map((it) => [it.question_id, it]),
  );

  const items: StudyItem[] = payload.items.map((it) => {
    const fb = lastItemsById.get(it.item_id);
    const feedbackRefs = fb?.source_refs.map((ref) => ({
      ...ref,
      doc_name: ref.doc_name ?? it.source_locators.find((loc) => loc.doc_id === ref.doc_id)?.doc_name,
    }));
    const primaryLoc = feedbackRefs?.[0] ?? it.source_locators?.[0];
    const options = it.options?.map((o) => o.text);
    const optionIds = it.options?.map((o) => o.option_id);
    const correctIndex =
      fb && optionIds ? optionIds.indexOf(fb.correct_option_id) : undefined;
    return {
      id: it.item_id,
      question: it.prompt,
      answer: fb?.explanation ?? "",
      topic: primaryLoc?.doc_name || "Source concept",
      citation: toStudyCitation(primaryLoc, payload.source_ids[0] ?? ""),
      options,
      optionIds,
      correctIndex:
        correctIndex !== undefined && correctIndex >= 0
          ? correctIndex
          : undefined,
      supportStatus: it.support_status,
      supportCode: it.support_code ?? undefined,
      supportMessage: it.support_message ?? undefined,
      sourceRefs: feedbackRefs?.map((r) =>
        toStudyCitation(r, payload.source_ids[0] ?? ""),
      ),
    };
  });

  const lastResult = payload.last_result;
  const completedQuiz = lastResult
    ? {
        order: items.map((i) => i.id),
        answers: Object.fromEntries(
          lastResult.items.flatMap((resItem) => {
            const matched = items.find((i) => i.id === resItem.question_id);
            const idx =
              resItem.selected_option_id && matched?.optionIds
                ? matched.optionIds.indexOf(resItem.selected_option_id)
                : -1;
            return idx >= 0 ? [[resItem.question_id, idx]] : [];
          }),
        ),
        complete: true,
      }
    : undefined;

  return {
    id: payload.set_id,
    backendSetId: payload.set_id,
    backendStatus: payload.status,
    practiceSessionId: payload.active_session_id ?? undefined,
    title: payload.title,
    createdAt: payload.created_at,
    status: "ready",
    config: {
      ...config,
      kind: payload.kind === "flashcards" ? "flashcard" : "quiz",
      sourceIds: payload.source_ids,
    },
    items,
    engine: payload.engine,
    offlineExtractive: payload.offline_extractive,
    isVerified: payload.release_ready,
    stale: payload.stale,
    verifiedCount: payload.verified_count,
    reviewRequiredCount: payload.review_required_count,
    note:
      payload.status === "PARTIAL" || !payload.release_ready
        ? payload.validation_message
        : undefined,
    mastered: payload.mastered_ids.length ? masteredMap : undefined,
    quiz: completedQuiz,
    lastScore: lastResult
      ? {
          correct: lastResult.correct_count,
          total: lastResult.total_count,
        }
      : undefined,
  };
}

export function extractStudyErrorMessage(error: unknown): {
  code?: string;
  message: string;
} {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message };
  }
  if (error instanceof Error) {
    return { message: error.message };
  }
  return { message: "Study server request failed." };
}

export function studyConfigFromJob(
  job: StudyJobPayload,
  fallback?: StudyConfig,
): StudyConfig {
  if (fallback) return fallback;
  const rawDifficulty = String(job.config?.difficulty ?? "standard");
  const difficulty: StudyConfig["difficulty"] =
    rawDifficulty === "foundation"
      ? "easy"
      : rawDifficulty === "challenge"
        ? "hard"
        : "medium";
  const rawLang = String(job.config?.language ?? "vi");
  const language: StudyConfig["language"] =
    rawLang === "en" ? "en" : rawLang === "auto" ? "auto" : "vi";
  const style: StudyConfig["style"] =
    job.config?.style === "cloze" ? "cloze" : "learning";
  return {
    kind: job.kind === "flashcards" ? "flashcard" : "quiz",
    sourceIds: Array.isArray(job.source_ids) ? job.source_ids : [],
    count: typeof job.config?.count === "number" ? job.config.count : 5,
    difficulty,
    focus:
      typeof job.config?.focus === "string" && job.config.focus !== "balanced"
        ? job.config.focus
        : "",
    language,
    style,
  };
}

export function mapJobToPendingStudySet(
  job: StudyJobPayload,
  prev?: StudySet,
): StudySet {
  const kindLabel = job.kind === "flashcards" ? "Flashcards" : "Quiz";
  return {
    id: prev?.id ?? `job-${job.job_id}`,
    backendJobId: job.job_id,
    idempotencyKey: prev?.idempotencyKey,
    title: prev?.title || job.title?.trim() || kindLabel,
    createdAt: prev?.createdAt ?? job.created_at,
    status: job.status === "FAILED" ? "error" : "generating",
    error:
      job.status === "FAILED"
        ? job.error_message || "Could not create the study set."
        : undefined,
    config: studyConfigFromJob(job, prev?.config),
    items: [],
  };
}

export async function generateStudySetApi(
  workspaceId: string,
  config: StudyConfig,
  title?: string,
  idempotencyKey?: string,
): Promise<GenerateStudySetResponse> {
  const difficultyMap = {
    easy: "foundation",
    medium: "standard",
    hard: "challenge",
  } as const;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (idempotencyKey?.trim()) {
    headers["Idempotency-Key"] = idempotencyKey.trim();
  }
  return request<GenerateStudySetResponse>(
    "/study/sets/generate",
    {
      method: "POST",
      headers,
      body: JSON.stringify({
        kind: config.kind === "flashcard" ? "flashcards" : "quiz",
        source_ids: config.sourceIds,
        count: config.count,
        difficulty: difficultyMap[config.difficulty] ?? "standard",
        focus: "balanced",
        language: config.language === "en" ? "en" : "vi",
        style: config.style ?? "learning",
        title: title?.trim() || undefined,
      }),
    },
    workspaceId,
  );
}

export async function listStudyJobsApi(workspaceId: string) {
  return request<ListStudyJobsResponse>(
    "/study/jobs",
    { method: "GET" },
    workspaceId,
  );
}

export async function getStudyJobApi(workspaceId: string, jobId: string) {
  return request<GetStudyJobResponse>(
    `/study/jobs/${encodeURIComponent(jobId)}`,
    { method: "GET" },
    workspaceId,
  );
}

export async function listStudySetsApi(workspaceId: string) {
  return request<{ workspace_id: string; sets: StudySetPublicPayload[] }>(
    "/study/sets",
    { method: "GET" },
    workspaceId,
  );
}

export async function renameStudySetApi(
  workspaceId: string,
  setId: string,
  title: string,
) {
  return request<StudySetPublicPayload>(
    `/study/sets/${encodeURIComponent(setId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    },
    workspaceId,
  );
}

export async function deleteStudySetApi(workspaceId: string, setId: string) {
  return request<{ status: string; set_id: string }>(
    `/study/sets/${encodeURIComponent(setId)}`,
    { method: "DELETE" },
    workspaceId,
  );
}

export async function startStudyPracticeApi(
  workspaceId: string,
  setId: string,
  options: { session_id?: string; allow_unverified_review?: boolean } = {},
) {
  return request<QuizPracticeStartPayload | FlashcardPracticePayload>(
    `/study/sets/${encodeURIComponent(setId)}/practice/start`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: options.session_id ?? null,
        allow_unverified_review: !!options.allow_unverified_review,
      }),
    },
    workspaceId,
  );
}

export async function submitQuizPracticeApi(
  workspaceId: string,
  sessionId: string,
  answers: Array<{ question_id: string; option_id: string }>,
) {
  return request<QuizSubmitPayload>(
    `/study/practice/${encodeURIComponent(sessionId)}/submit`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answers }),
    },
    workspaceId,
  );
}

export async function flashcardActionApi(
  workspaceId: string,
  sessionId: string,
  payload: {
    action: "flip" | "next" | "previous" | "mastered";
    card_id: string;
    mastered?: boolean;
  },
) {
  return request<FlashcardPracticePayload>(
    `/study/practice/${encodeURIComponent(sessionId)}/flashcard`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    workspaceId,
  );
}
