import { useState, useRef, useEffect, useContext } from "react";
import {
  Check,
  ShieldCheck,
  Send,
  ArrowRight,
  Paperclip,
  RefreshCw,
} from "lucide-react";
import { type Draft, type Source, type EvidenceKey } from "./data";
import { Badge, Citation, Modal, Notice, EvidenceContext } from "./components";
import {
  apiFor,
  approveDraft,
  sendApprovedDraft,
  type ReviewedFile,
  emailDraftStatus,
  saveEmailDraft,
  ApiError,
} from "./api";
import { recipientAddress, draftPayload, validRecipient, sha256 } from "./workflow-model";
import { isVerified, type EmailState } from "./schema";

type Lock = { status: "pending" | "uncertain" | "sent"; mode?: string };
const stateLabels: Record<EmailState, string> = {
  IDLE: "Draft",
  AWAITING_CLARIFICATION: "Needs clarification",
  PENDING_APPROVAL: "Pending approval",
  APPROVED: "Approved by server",
  SENT: "Server accepted",
  FAILED_RETRYABLE: "Failed · retryable",
};
type Review = {
  draft: Draft;
  hash: string;
  files: ReviewedFile[];
  mode?: string;
  digest?: string;
};
const localReviewKey = (d: Draft, files: ReviewedFile[]) =>
  JSON.stringify([d.id, draftPayload(d), d.cc, files]);
const buildGmailComposeUrl = (to: string, subject: string, body: string) => {
  const params = new URLSearchParams({
    view: "cm",
    fs: "1",
    to: recipientAddress(to),
    su: subject,
    body,
  });
  return `https://mail.google.com/mail/?${params.toString()}`;
};
export default function Email({
  draft,
  onChange,
  onEvidence,
  notify,
  workspaceId,
  sources,
  gmailSendAuthorized,
}: {
  draft: Draft;
  onChange: (d: Draft) => void;
  onEvidence: (k: EvidenceKey) => void;
  notify: (s: string) => void;
  workspaceId: string;
  sources: Source[];
  gmailSendAuthorized?: boolean;
}) {
  const [snapshot, setSnapshot] = useState<Review | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [preview, setPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [locks, setLocks] = useState<Record<string, Lock>>(() => {
    try {
      return JSON.parse(
        localStorage.getItem(`wai-email-submissions-${workspaceId}`) || "{}",
      );
    } catch {
      return {};
    }
  });
  const evidence = useContext(EvidenceContext);
  const mounted = useRef(true);
  const sending = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const files = (draft.attachmentIds ?? []).map((doc_id) => {
    const source = sources.find((item) => item.id === doc_id);
    return {
      doc_id,
      doc_name: source?.name ?? doc_id,
      version_id: source?.versionId ?? "",
      file_hash: source?.fileHash ?? "",
    };
  });
  const key = localReviewKey(draft, files);
  const reviewed =
    snapshot && localReviewKey(snapshot.draft, snapshot.files) === key;
  const lockKey = `${draft.id ?? "local"}:${draft.payloadHash ?? ""}`;
  const lock = locks[lockKey];
  const state =
    lock?.status === "sent" ? "SENT" : (draft.currentState ?? "IDLE");
  const blocked =
    busy ||
    lock?.status === "pending" ||
    lock?.status === "uncertain" ||
    state === "SENT";
  const connected = apiFor(workspaceId);
  const canSend =
    connected && draft.origin === "server" && !!draft.id && !!snapshot?.digest;
  const openGmailPopupAndCopy = async () => {
    const recipient = recipientAddress(draft.to);
    const clipboardText = `To: ${recipient}\nSubject: ${draft.subject}\n\n${draft.body}`;
    try {
      await navigator.clipboard?.writeText(clipboardText);
    } catch {
      // Ignore clipboard permission errors; URL params still pre-fill Gmail compose.
    }
    window.open(
      buildGmailComposeUrl(draft.to, draft.subject, draft.body),
      "_blank",
      "noopener,noreferrer,width=780,height=680",
    );
    notify(
      "Opened Gmail compose and copied recipient, subject & body to clipboard.",
    );
  };
  const change = (field: keyof Draft, value: string | string[]) => {
    onChange({ ...draft, [field]: value, updatedAt: new Date().toISOString() });
    setError("");
  };
  const saveLock = (next: Lock | null) => {
    const stored = JSON.parse(
      localStorage.getItem(`wai-email-submissions-${workspaceId}`) || "{}",
    );
    const values = { ...stored };
    if (next) values[lockKey] = next;
    else delete values[lockKey];
    // Persist before dispatch: a reload must not permit a second submission.
    localStorage.setItem(
      `wai-email-submissions-${workspaceId}`,
      JSON.stringify(values),
    );
    setLocks(values);
  };
  const openReview = async () => {
    if (
      !validRecipient(draft.to) ||
      !draft.subject.trim() ||
      !draft.body.trim()
    ) {
      notify(
        "Enter one valid recipient, a subject and a message before reviewing.",
      );
      return;
    }
    const copy = structuredClone(draft);
    let mode: string | undefined;
    setBusy(true);
    setError("");
    try {
      if (connected && copy.origin === "server" && copy.id) {
        const latest = await emailDraftStatus(copy.id, workspaceId);
        if (["SENDING", "SENT", "DELIVERY_UNKNOWN"].includes(latest.state))
          throw new Error(
            `Server status: ${latest.state}. Further sending is locked.`,
          );
        if (copy.revision !== undefined && latest.revision !== copy.revision)
          notify(
            "The server draft changed. Review these fields before replacing its previous version.",
          );
        copy.revision = latest.revision;
        mode = latest.current_mode;
      }
      const hash = await sha256(new TextEncoder().encode(key));
      if (mounted.current) setReview({ draft: copy, hash, files, mode });
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Could not open the current version.",
      );
    } finally {
      setBusy(false);
    }
  };
  const confirmReview = async () => {
    if (!review || busy || localReviewKey(review.draft, review.files) !== key)
      return;
    setBusy(true);
    setError("");
    try {
      if (connected && review.draft.origin === "server") {
        const approval = await approveDraft(
          review.draft,
          review.files,
          workspaceId,
          review.mode,
        );
        const digest = approval.sha256_digest ?? approval.payload_hash;
        if (!digest) throw new Error("The server did not confirm approval.");
        onChange({
          ...review.draft,
          revision: approval.revision,
          currentState: "APPROVED",
        });
        setSnapshot({ ...review, digest });
      } else {
        setSnapshot(review);
      }
      setReview(null);
      notify("Review saved for this version.");
    } catch (err) {
      setReview(null);
      setSnapshot(null);
      setError(
        err instanceof Error ? err.message : "Could not approve this version.",
      );
    } finally {
      setBusy(false);
    }
  };
  const submit = async () => {
    if (!reviewed || !canSend || blocked || sending.current) return;
    sending.current = true;
    setBusy(true);
    setError("");
    try {
      saveLock({ status: "pending" });
    } catch {
      setError(
        "The submission could not be saved on this device. Sending is paused.",
      );
      setBusy(false);
      sending.current = false;
      return;
    }
    try {
      const shouldFallbackPopup =
        !gmailSendAuthorized &&
        snapshot?.mode !== "gmail_oauth" &&
        snapshot?.mode !== "gmail_real";
      if (shouldFallbackPopup) {
        await openGmailPopupAndCopy();
      }
      const result = await sendApprovedDraft(
        draft.id!,
        snapshot!.digest!,
        workspaceId,
      );
      if (result.status === "SENT") {
        saveLock({ status: "sent", mode: result.dispatch_mode });
        if (mounted.current) {
          onChange({
            ...draft,
            currentState: "SENT",
            sentAt: result.sent_at ?? draft.sentAt,
            updatedAt: new Date().toISOString(),
          });
          notify(
            result.dispatch_mode === "gmail_oauth"
              ? "Sent directly via your Google Gmail account."
              : result.dispatch_mode === "local_mock"
                ? "Opened Gmail compose with copied draft (server recorded mock dispatch)."
                : "The server accepted the email submission.",
          );
        }
      } else if (result.status === "FAILED") {
        saveLock(null);
        setSnapshot(null);
        setError(result.error ?? "Sending failed. Review before trying again.");
      } else {
        saveLock({ status: "uncertain" });
        if (mounted.current)
          setError(
            "The server did not confirm SENT. Further sending is paused until the operation is checked.",
          );
      }
    } catch (err) {
      if (err instanceof ApiError && [409, 412].includes(err.status ?? 0)) {
        saveLock(null);
        setSnapshot(null);
        setError(err.message);
      } else {
        saveLock({ status: "uncertain" });
        setError(
          err instanceof Error
            ? err.message
            : "Delivery could not be confirmed.",
        );
      }
    } finally {
      sending.current = false;
      if (mounted.current) setBusy(false);
    }
  };
  return (
    <div className="email-screen">
      <div className="email-titlebar">
        <div className="tabs">
          <button
            className={!preview ? "selected" : ""}
            onClick={() => setPreview(false)}
          >
            Draft editor
          </button>
          <button
            className={preview ? "selected" : ""}
            onClick={() => setPreview(true)}
          >
            Message preview
          </button>
        </div>
        <Badge tone={state === "SENT" ? "document" : "neutral"}>
          {stateLabels[state]} ·{" "}
          {draft.origin === "server" ? "Server draft" : "Local draft"}
        </Badge>
      </div>
      {draft.context && (
        <div className="handoff-context small">
          Continued from: {draft.context}
        </div>
      )}
      <div className="email-layout">
        <section className="email-editor">
          <div className="email-purpose">
            <label>
              Purpose
              <select
                disabled={blocked}
                value={draft.purpose}
                onChange={(e) => change("purpose", e.target.value)}
              >
                <option>Clarification request</option>
                <option>Progress report</option>
                <option>Lecturer inquiry</option>
              </select>
            </label>
            <label>
              Tone
              <select
                disabled={blocked}
                value={draft.tone}
                onChange={(e) => change("tone", e.target.value)}
              >
                <option>Formal and respectful</option>
                <option>Friendly and concise</option>
                <option>Direct and professional</option>
              </select>
            </label>
          </div>
          <div className="email-fields">
            <label>
              <span>To</span>
              <textarea
                aria-label="Email recipients"
                placeholder="One recipient address"
                value={draft.to}
                readOnly={preview || blocked}
                onChange={(e) => change("to", e.target.value)}
                rows={2}
              />
            </label>
            <label>
              <span>CC notes</span>
              <textarea
                aria-label="CC recipients"
                placeholder="Local note only · not sent"
                value={draft.cc}
                readOnly={preview || blocked}
                onChange={(e) => change("cc", e.target.value)}
                rows={2}
              />
            </label>
            <label>
              <span>Subject</span>
              <input
                aria-label="Email subject"
                placeholder="Unspecified"
                value={draft.subject}
                readOnly={preview || blocked}
                onChange={(e) => change("subject", e.target.value)}
              />
            </label>
          </div>
          {preview ? (
            <div className="email-body-preview">
              {draft.body || "No message body yet."}
            </div>
          ) : (
            <textarea
              className="email-body"
              aria-label="Email body"
              placeholder="Write your message here…"
              value={draft.body}
              readOnly={blocked}
              onChange={(e) => change("body", e.target.value)}
            />
          )}
          <details className="email-attachments">
            <summary>
              <Paperclip size={14} />
              Attachments <span>{draft.attachmentIds?.length ?? 0}</span>
            </summary>
            <p className="small muted">
              Select files to attach and send along with this email.
            </p>
            {sources.map((s) => (
              <label className="schema-check" key={s.id}>
                <input
                  type="checkbox"
                  disabled={preview || blocked}
                  checked={draft.attachmentIds?.includes(s.id) ?? false}
                  onChange={(e) =>
                    change(
                      "attachmentIds",
                      e.target.checked
                        ? [...(draft.attachmentIds ?? []), s.id]
                        : (draft.attachmentIds ?? []).filter(
                            (id) => id !== s.id,
                          ),
                    )
                  }
                />
                {s.name}
              </label>
            ))}
            {(draft.attachmentIds ?? [])
              .filter((id) => !sources.some((s) => s.id === id))
              .map((id) => (
                <p className="small" key={id}>
                  Unavailable attachment: {id}
                </p>
              ))}
          </details>
          <div className="email-editor-footer">
            <span>
              <Check size={13} />
              Saved on this device
            </span>
            <span>
              {draft.body.trim() ? draft.body.trim().split(/\s+/).length : 0}{" "}
              words
            </span>
          </div>
        </section>
        <aside className="email-evidence">
          <h2>Behind the message</h2>
          <p className="small muted">Facts you can return to.</p>
          {draft.evidenceIds
            .filter((id) => evidence[id])
            .map((id) => (
              <div className="evidence-fact" key={id}>
                <Badge
                  tone={
                    isVerified(evidence[id].verificationStatus)
                      ? "document"
                      : "neutral"
                  }
                >
                  {isVerified(evidence[id].verificationStatus)
                    ? "Verified by server"
                    : "Unverified excerpt"}
                </Badge>
                <strong>{evidence[id].title}</strong>
                <Citation id={id} onOpen={onEvidence} />
              </div>
            ))}
          {draft.serverCitations?.map((c) => (
            <p className="small" key={c}>
              {c}
            </p>
          ))}
          {!draft.evidenceIds.length && !draft.serverCitations?.length && (
            <p className="small muted">No supporting citations attached.</p>
          )}
          {draft.cc.trim() && (
            <Notice tone="neutral">
              CC notes are kept locally. The server supports one recipient and
              does not send CC.
            </Notice>
          )}
          {/example\.edu/.test(draft.to) && (
            <Notice>
              This is a sample recipient address. Confirm it before sending.
            </Notice>
          )}
        </aside>
      </div>
      <section className="approval-section">
        <div className="approval-summary">
          <ShieldCheck size={23} />
          <div>
            <h2>
              {reviewed
                ? "This version has been reviewed."
                : snapshot
                  ? "The draft changed. Review again."
                  : "Your review comes before sending."}
            </h2>
            <p>
              {reviewed
                ? `${snapshot.digest ? "Server" : "Local"} SHA-256 · ${(snapshot.digest ?? snapshot.hash).slice(0, 16)}…`
                : "Check the recipient, message and attachment list together."}
            </p>
          </div>
          <button
            className="button primary"
            disabled={blocked}
            onClick={openReview}
          >
            {reviewed ? "View reviewed snapshot" : "Review exact version"}
            <ArrowRight size={14} />
          </button>
        </div>
        {error && <Notice tone="danger">{error}</Notice>}
        {lock?.status === "uncertain" || lock?.status === "pending" ? (
          <Notice>
            Submission outcome needs checking. Sending is locked for this draft.
            Check the server audit log for the delivery state.
          </Notice>
        ) : null}
        <div className="send-controls">
          <span className="small muted">
            {state === "SENT"
              ? lock?.mode === "gmail_oauth"
                ? "Sent directly via your Google Gmail account"
                : lock?.mode === "local_mock"
                  ? "Server mock completed · Gmail compose fallback"
                  : "Server accepted · delivery receipt unavailable"
              : connected
                ? gmailSendAuthorized
                  ? "Connected to Google Gmail · sends via backend"
                  : "Not connected to Google Gmail · opens Gmail popup & copies fields"
                : "Backend not connected · opens Gmail popup & copies fields"}
          </span>
          <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
            {!gmailSendAuthorized &&
              state !== "SENT" &&
              validRecipient(draft.to) &&
              !!draft.subject.trim() &&
              !!draft.body.trim() && (
                <button
                  type="button"
                  className="button"
                  onClick={() => void openGmailPopupAndCopy()}
                >
                  Open in Gmail & copy
                </button>
              )}
            <button
              className="button primary"
              disabled={!reviewed || !canSend || blocked}
              onClick={submit}
            >
              <Send size={14} />
              {busy
                ? "Submitting…"
                : state === "SENT"
                  ? "Submission completed"
                  : "Send approved email"}
            </button>
          </div>
        </div>
        {connected && draft.origin !== "server" && !blocked && (
          <Notice tone="neutral">
            This version is not staged on the server. Save the draft to the
            server to approve it.
          </Notice>
        )}
        {connected && draft.origin !== "server" && !blocked && (
          <button
            className="button"
            disabled={
              busy ||
              (!!draft.to && !validRecipient(draft.to)) ||
              !draft.subject.trim() ||
              !draft.body.trim() ||
              !!draft.cc.trim()
            }
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                const saved = await saveEmailDraft(draft, workspaceId);
                if (mounted.current) {
                  onChange({
                    ...draft,
                    id: saved.id,
                    revision: saved.revision,
                    origin: "server",
                    currentState: "PENDING_APPROVAL",
                  });
                  setSnapshot(null);
                  notify("Server draft saved.");
                }
              } catch (err) {
                if (mounted.current)
                  setError(
                    err instanceof Error
                      ? err.message
                      : "Could not stage a new draft.",
                  );
              } finally {
                if (mounted.current) setBusy(false);
              }
            }}
          >
            <RefreshCw size={14} />
            Save draft to server
          </button>
        )}
        <details className="email-audit">
          <summary>Approval state & audit history</summary>
          <p className="small">
            Current state: <strong>{state}</strong>
          </p>
          <p className="small muted">
            {draft.payloadHash
              ? `Server payload hash: ${draft.payloadHash}`
              : "Server payload hash unavailable."}
          </p>
          <p className="small muted">
            {draft.hmacSignature
              ? "Server signature provided."
              : "Server signature unavailable. Local review does not generate a server signature."}
          </p>
          {draft.auditLogs?.length ? (
            draft.auditLogs.map((log) => (
              <article className="audit-row" key={log.log_id}>
                <Badge tone={log.is_tampered ? "danger" : "neutral"}>
                  {log.from_state} → {log.to_state}
                </Badge>
                <p>
                  {log.trigger_event} · {log.actor} ·{" "}
                  {new Date(log.recorded_at).toLocaleString()}
                </p>
                {log.is_tampered && (
                  <Notice tone="danger">
                    The server recorded a tampered payload.
                  </Notice>
                )}
              </article>
            ))
          ) : (
            <p className="small muted">
              No server audit records are available. The current API does not
              expose audit history.
            </p>
          )}
        </details>
      </section>
      {review && (
        <Modal
          title="Review exact email snapshot"
          onClose={() => setReview(null)}
        >
          <div className="snapshot-field">
            <span>To</span>
            <p>{review.draft.to}</p>
          </div>
          {review.draft.cc && (
            <div className="snapshot-field">
              <span>CC notes · local only</span>
              <p>{review.draft.cc}</p>
            </div>
          )}
          <div className="snapshot-field">
            <span>Subject</span>
            <p>{review.draft.subject}</p>
          </div>
          <div className="snapshot-body">{review.draft.body}</div>
          <div className="snapshot-field">
            <span>Attachments</span>
            <p>
              {review.draft.attachmentIds?.length
                ? review.files
                    .map(
                      (file) =>
                        `${file.doc_name} (${file.version_id || "unavailable"})`,
                    )
                    .join(", ")
                : "None"}
            </p>
          </div>
          {review.mode && (
            <p>
              {review.mode === "gmail_oauth"
                ? "Send directly via your Google account (Gmail API)"
                : review.mode === "gmail_real"
                  ? "Send via Gmail SMTP"
                  : "Google Gmail permission not connected — sending will open a Gmail compose popup and copy recipient, subject, and body automatically."}
            </p>
          )}
          <p className="fingerprint">Local SHA-256 · {review.hash}</p>
          <Notice tone="neutral">
            Confirm the recipient, message and attachments. After approval,
            select “Send approved email” to send this version.
          </Notice>
          <div className="modal-actions">
            <button className="button" onClick={() => setReview(null)}>
              Back to editing
            </button>
            <button
              className="button primary"
              disabled={
                busy ||
                blocked ||
                localReviewKey(review.draft, review.files) !== key
              }
              onClick={confirmReview}
            >
              Confirm review
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
