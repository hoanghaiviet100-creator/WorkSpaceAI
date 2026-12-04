import type {
  CitationClaimRow,
  RouteType,
  EmailState,
  DocumentPageRow,
} from "./schema";
import type { Draft, Source, Workspace } from "./data";
import {
  recipientAddress,
  sourceFromServer,
  validRecipient,
} from "./workflow-model";

const env = import.meta.env;
export const apiConfig = {
  enabled: env.VITE_API_ENABLED === "true",
  base: (env.VITE_API_BASE_URL || "/api").replace(/\/$/, ""),
};
export const apiFor = (workspaceId: string) =>
  apiConfig.enabled && /^[A-Za-z0-9_-]{1,64}$/.test(workspaceId);
export type QuotaStatus = {
  limit: number;
  used: number;
  bonus: number;
  remaining: number;
  resets_in_seconds: number;
  pool_remaining: number;
};
export type RuntimeStatus = {
  status: string;
  preferred_provider?: "" | "ollama" | "gemini";
  quota?: QuotaStatus | null;
  engine_mode: "offline" | "ollama" | "gemini";
  gemini_configured: boolean;
  model: string | null;
  saved_locally?: boolean;
  offline_only?: boolean;
  gemini_scope?: "feature1";
  study_queue?: {
    mode: string;
    redis_ok: boolean;
    worker_alive: boolean;
    active_workers: number;
    queued_jobs: number;
  };
  model_options?: string[];
  provider_options?: {
    id: "ollama" | "gemini";
    model: string;
    configured: boolean;
  }[];
};
// Each signed-in user picks their own model; this never changes anyone else's.
export const selectProvider = (provider: "ollama" | "gemini") =>
  request<RuntimeStatus>("/runtime/preference", {
    ...json({ provider }),
    method: "PUT",
  });
export const getRuntimeStatus = () => request<RuntimeStatus>("/runtime");
export class ApiError extends Error {
  constructor(
    message: string,
    public status?: number,
    public code?: string,
  ) {
    super(message);
  }
}
const tokenKey = "wai-session";
let token =
  typeof window === "undefined"
    ? null
    : (sessionStorage.getItem(tokenKey) ?? localStorage.getItem(tokenKey));
export const hasSession = () => !!token;
export function clearSession() {
  if (localStorage.getItem(tokenKey) === token)
    localStorage.removeItem(tokenKey);
  sessionStorage.removeItem(tokenKey);
  token = null;
}
export function setSessionToken(nextToken: string, remember = true) {
  clearSession();
  token = nextToken;
  (remember ? localStorage : sessionStorage).setItem(tokenKey, nextToken);
}
export async function authenticate(
  mode: "signin" | "signup",
  fields: { email: string; password: string; name: string; remember: boolean },
) {
  const result = await request<{ token: string }>(
    mode === "signup" ? "/auth/register" : "/auth/login",
    json(fields),
  );
  setSessionToken(result.token, fields.remember);
}
export async function exchangeOAuthCode(code: string) {
  const result = await request<{ token: string }>(
    "/auth/oauth/exchange",
    json({ code }),
  );
  setSessionToken(result.token, true);
}
export const signOut = () => request("/auth/logout", json({}));
export const whoAmI = () =>
  request<{
    id: string;
    name: string;
    email?: string;
    auth_providers?: string[];
    gmail_send_authorized?: boolean;
    email_verified?: boolean;
    email_verification_required?: boolean;
    is_admin?: boolean;
  }>("/auth/me");
export const verifyEmail = (token: string) =>
  request("/auth/verify-email", json({ token }));
export const resendVerification = () =>
  request("/auth/resend-verification", json({}));
export const forgotPassword = (email: string) =>
  request("/auth/forgot-password", json({ email }));
export const resetPassword = (token: string, password: string) =>
  request("/auth/reset-password", json({ token, password }));
export async function changePassword(
  currentPassword: string,
  newPassword: string,
) {
  const result = await request<{ token: string }>(
    "/auth/change-password",
    json({ current_password: currentPassword, new_password: newPassword }),
  );
  setSessionToken(result.token, true);
}
export type OAuthProvidersStatus = {
  google: { configured: boolean };
  facebook: { configured: boolean };
  apple: { configured: boolean };
};
export const getOAuthProviders = () =>
  request<OAuthProvidersStatus>("/auth/providers");
export const oauthStartUrl = (provider: "google" | "facebook" | "apple") =>
  `${apiConfig.base}/auth/oauth/${provider}/start`;
export type StoredNote = { note: Workspace; revision: number };
export const listNotes = () => request<StoredNote[]>("/workspaces");
export const createNote = (note: Workspace) =>
  request<{ revision: number }>("/workspaces", json(note));
export const saveNote = (note: Workspace, revision: number) =>
  request<{ revision: number }>(
    `/workspace?revision=${revision}`,
    { ...json(note), method: "PUT" },
    note.id,
  );
export const removeNote = (id: string, revision: number) =>
  request(`/workspace?revision=${revision}`, { method: "DELETE" }, id);

export async function request<T>(
  path: string,
  options: RequestInit = {},
  workspaceId?: string,
): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(
    () => controller.abort(),
    path === "/chat" ? 150_000 : 60_000,
  );
  try {
    const headers = new Headers(options.headers);
    const requestToken = token;
    if (requestToken) headers.set("Authorization", `Bearer ${requestToken}`);
    if (workspaceId) headers.set("X-Workspace-ID", workspaceId);
    const response = await fetch(`${apiConfig.base}${path}`, {
      ...options,
      headers,
      signal: controller.signal,
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      if (
        response.status === 401 &&
        requestToken &&
        requestToken === token &&
        !path.startsWith("/auth/login")
      ) {
        clearSession();
        window.dispatchEvent(new Event("workspace-session-ended"));
      }
      const detailObj =
        data?.detail && typeof data.detail === "object"
          ? (data.detail as { code?: unknown; message?: unknown })
          : undefined;
      const detail =
        typeof data?.detail === "string"
          ? data.detail
          : typeof detailObj?.message === "string"
            ? detailObj.message
            : `Server request failed (${response.status}).`;
      const code =
        typeof detailObj?.code === "string" ? detailObj.code : undefined;
      throw new ApiError(detail, response.status, code);
    }
    if (!data || typeof data !== "object")
      throw new ApiError("The server returned an unreadable response.");
    return data as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new ApiError(
      "Could not confirm the server response. Check your connection.",
    );
  } finally {
    clearTimeout(timeout);
  }
}
const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
export type ServerClaim = Partial<CitationClaimRow> & {
  claim_text: string;
  section?: string | null;
  cited_doc_id: string;
  cited_page: number;
  evidence_quote: string;
  thinking?: string;
};
export type ConflictPosition = {
  doc_id: string;
  doc_version?: string;
  page: number;
  line_start?: number;
  line_end?: number;
  quote?: string;
};
export type AnswerConflict = {
  topic: string;
  positions: ConflictPosition[];
};
export type ChatResponse = {
  route: RouteType;
  status: string;
  message?: string;
  answer?: string;
  summary?: string;
  partial_evidence?: boolean;
  missing_aspects?: string[];
  conflicts?: AnswerConflict[];
  offline_extractive?: boolean;
  provider_used?: string;
  error_code?: string;
  grounding_score?: number;
  validated_claims?: ServerClaim[];
  hallucination_flags?: ServerClaim[];
  suggested_questions?: string[];
  thinking?: string;
  draft?: {
    draft_id: string;
    revision?: number;
    recipient_email: string;
    subject: string;
    body: string;
    attachment_ids: string[];
    citations: string[];
    state: EmailState;
    payload_hash: string;
    hmac_signature?: string;
    created_at?: string;
    updated_at?: string;
    sent_at?: string;
  };
};
export async function listDocuments(workspaceId?: string): Promise<Source[]> {
  const rows = await request<Record<string, unknown>[]>(
    "/documents",
    {},
    workspaceId,
  );
  if (!Array.isArray(rows))
    throw new ApiError("The document library response is invalid.");
  return rows.map(sourceFromServer);
}
export async function uploadDocument(
  file: File,
  workspaceId?: string,
): Promise<Source> {
  const body = new FormData();
  body.append("file", file);
  const result = await request<{ document: Record<string, unknown> }>(
    "/documents/upload",
    { method: "POST", body },
    workspaceId,
  );
  return sourceFromServer({
    ...result.document,
    file_size_bytes: file.size,
    mime_type: file.type,
  });
}
export async function deleteDocument(id: string, workspaceId?: string) {
  await request(
    `/documents/${encodeURIComponent(id)}`,
    { method: "DELETE" },
    workspaceId,
  );
}
export async function selectDocuments(ids: string[], workspaceId?: string) {
  await request(
    "/documents/select",
    json({ selected_doc_ids: ids }),
    workspaceId,
  );
}
export function chatRequest(
  query: string,
  selectedDocIds: string[],
  history: { role: string; content: string }[] = [],
  recipient?: string,
  referenceDate = new Date().toLocaleDateString("en-CA"),
  workspaceId?: string,
  studioTool?: "email",
) {
  return request<ChatResponse>(
    "/chat",
    json({
      query,
      selected_doc_ids: selectedDocIds,
      conversation_history: history,
      reference_date: referenceDate,
      allow_reconciliation: false,
      ...(recipient ? { recipient_email: recipientAddress(recipient) } : {}),
      ...(studioTool ? { studio_tool: studioTool } : {}),
    }),
    workspaceId,
  );
}
export async function renameDocument(
  id: string,
  name: string,
  workspaceId?: string,
) {
  return request<Record<string, unknown>>(
    `/documents/${encodeURIComponent(id)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    },
    workspaceId,
  );
}
export async function importSourceLink(
  url: string,
  title: string,
  workspaceId?: string,
): Promise<Source> {
  const result = await request<{ document: Record<string, unknown> }>(
    "/documents/import-url",
    json({ url, title }),
    workspaceId,
  );
  return {
    ...sourceFromServer(result.document),
    sourceUrl: String(result.document.source_url || url),
  };
}
export function getDocumentPage(id: string, page: number, workspaceId: string) {
  return request<
    DocumentPageRow & {
      doc_hash: string;
      doc_version: string;
      partial: boolean;
    }
  >(`/documents/${encodeURIComponent(id)}/pages/${page}`, {}, workspaceId);
}
export function draftFromServer(
  row: NonNullable<ChatResponse["draft"]>,
  sessionId: string,
  w: Pick<Workspace, "name">,
): Draft {
  if (
    !row.draft_id ||
    !validRecipient(row.recipient_email) ||
    !row.subject ||
    !row.body ||
    !/^[a-f\d]{64}$/i.test(row.payload_hash) ||
    ![
      "IDLE",
      "AWAITING_CLARIFICATION",
      "PENDING_APPROVAL",
      "APPROVED",
      "SENT",
      "FAILED_RETRYABLE",
    ].includes(row.state)
  )
    throw new ApiError("The server returned an incomplete email draft.");
  const attachmentIds = row.attachment_ids ?? [];
  return {
    id: row.draft_id,
    revision: row.revision,
    sessionId,
    to: row.recipient_email,
    cc: "",
    subject: row.subject,
    body: row.body,
    attachmentIds,
    currentState: row.state,
    payloadHash: row.payload_hash,
    hmacSignature: row.hmac_signature,
    purpose: "Clarification request",
    tone: "Formal and respectful",
    evidenceIds: [],
    serverCitations: row.citations ?? [],
    origin: "server",
    createdAt: row.created_at,
    updatedAt: row.updated_at,
    sentAt: row.sent_at,
    serverSnapshot: {
      to: row.recipient_email,
      subject: row.subject,
      body: row.body,
      attachmentIds: [...attachmentIds],
    },
    context: w.name,
  };
}
export function saveEmailDraft(draft: Draft, workspaceId: string) {
  return request<{ id: string; revision: number }>(
    "/email/draft",
    json({
      workspace_id: workspaceId,
      recipients: recipientAddress(draft.to),
      subject: draft.subject,
      body: draft.body,
      attachments: draft.attachmentIds ?? [],
    }),
    workspaceId,
  );
}
export function emailDraftStatus(id: string, workspaceId: string) {
  return request<{
    revision: number;
    state: string;
    current_mode: string;
    dispatch_mode?: string;
  }>(`/email/${encodeURIComponent(id)}/status`, {}, workspaceId);
}

export type ReviewedFile = {
  doc_id: string;
  doc_name: string;
  version_id: string;
  file_hash: string;
};
export function approveDraft(
  draft: Draft,
  files: ReviewedFile[],
  workspaceId: string,
  expectedMode?: string,
) {
  if (
    !draft.id ||
    draft.origin !== "server" ||
    !validRecipient(draft.to) ||
    draft.cc.trim() ||
    draft.currentState === "SENT"
  )
    throw new ApiError("Review a server draft with one valid recipient.");
  return request<{
    payload_hash?: string;
    sha256_digest?: string;
    revision: number;
  }>(
    `/email/${encodeURIComponent(draft.id)}/approve`,
    json({
      recipients: recipientAddress(draft.to),
      subject: draft.subject,
      body: draft.body,
      attachments: files.map((file) => file.doc_id),
      attachment_snapshot: files,
      revision: draft.revision,
      expected_mode: expectedMode,
      user_confirmed: true,
    }),
    workspaceId,
  );
}

export function sendApprovedDraft(
  id: string,
  digest: string,
  workspaceId: string,
) {
  if (!id || !/^[a-f0-9]{64}$/.test(digest))
    throw new ApiError("Review this version before sending.");
  return request<{
    status: "SENT" | "FAILED" | "DELIVERY_UNKNOWN";
    dispatch_mode?: string;
    sent_at?: string;
    error?: string;
  }>(
    `/email/${encodeURIComponent(id)}/send?reviewed_digest=${digest}`,
    { method: "POST" },
    workspaceId,
  );
}
