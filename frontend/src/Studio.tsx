import { useEffect, useMemo, useState, type RefObject } from "react";
import {
  ArrowUpRight,
  BookOpen,
  MoreHorizontal,
  PanelRightClose,
  Pencil,
  RotateCcw,
  Settings2,
  Trash2,
} from "lucide-react";
import { DialogCancel, Modal } from "./components";
import { apiFor } from "./api";
import type { Workspace } from "./data";
import {
  deleteStudySetApi,
  extractStudyErrorMessage,
  generateStudySetApi,
  getStudyJobApi,
  listStudyJobsApi,
  listStudySetsApi,
  mapJobToPendingStudySet,
  mapPublicSetToStudySet,
  renameStudySetApi,
  studyConfigFromJob,
} from "./f2-study-api";
import StudySession from "./StudySession";
import StudyCreateDialog from "./StudyCreateDialog";
import { createStudyItems } from "./study-generator";
import {
  reviewCards,
  studyConfig,
  studySources,
  type StudyCitation,
  type StudyConfig,
  type StudyItem,
  type StudyKind,
  type StudySet,
} from "./study-model";
import { sampleStudy } from "./study-sample";
import flashcardIcon from "./flashcard-icon.svg";
import quizIcon from "./quiz-icon.svg";
import emailIcon from "./email-icon.svg";
import { visibleStudioResults, type StudioResult } from "./notebook-model";

function emailStatus(result: StudioResult) {
  if (result.status === "generating") return "Drafting…";
  if (result.draft?.currentState === "SENT") return "Submitted";
  if (result.status === "error") return "Failed";
  return "Draft";
}

const tools = {
  flashcard: {
    label: "Flashcard",
    description: "Review key concepts on cards.",
    icon: flashcardIcon,
  },
  quiz: {
    label: "Quiz",
    description: "Test your understanding.",
    icon: quizIcon,
  },
} as const;
const toolEntries = Object.entries(tools) as [
  StudyKind,
  (typeof tools)[StudyKind],
][];
const dateFormat = new Intl.DateTimeFormat("en-US", {
  dateStyle: "short",
  timeStyle: "short",
});

export default function Studio({
  workspace,
  update,
  onClose,
  selected,
  onSelect,
  expanded,
  onExpand,
  launch,
  clearLaunch,
  onSource,
  motionRef,
  onComposeEmail,
  onOpenEmail,
}: {
  workspace: Workspace;
  update: (change: (current: Workspace) => Workspace) => void;
  onClose: () => void;
  selected?: StudySet;
  onSelect: (id: string | null) => void;
  expanded: boolean;
  onExpand: () => void;
  launch: StudyConfig | null;
  clearLaunch: () => void;
  onSource: (citation: StudyCitation) => void;
  motionRef: RefObject<HTMLDivElement | null>;
  onComposeEmail?: () => void;
  onOpenEmail?: (id: string) => void;
}) {
  const [config, setConfig] = useState<StudyConfig | null>(null);
  const [dialog, setDialog] = useState<{
    type: "rename" | "delete";
    set: StudySet;
  } | null>(null);
  const [title, setTitle] = useState("");
  const [menu, setMenu] = useState<string | null>(null);
  const sets = workspace.studySets ?? [];
  const emails = useMemo(
    () =>
      visibleStudioResults(workspace).sort(
        (a, b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt),
      ),
    [workspace],
  );
  const available = useMemo(() => studySources(workspace), [workspace]);
  const working = sets.some((set) => set.status === "generating");
  const activeJobKey = useMemo(
    () =>
      sets
        .filter((set) => set.status === "generating" && set.backendJobId)
        .map((set) => set.backendJobId!)
        .sort()
        .join(","),
    [sets],
  );
  useEffect(() => {
    if (launch) setConfig(launch);
  }, [launch]);
  useEffect(() => {
    if (!apiFor(workspace.id)) return;
    let active = true;
    void Promise.allSettled([
      listStudySetsApi(workspace.id),
      listStudyJobsApi(workspace.id),
    ]).then(([setsOutcome, jobsOutcome]) => {
      if (!active) return;
      const serverSets =
        setsOutcome.status === "fulfilled" ? (setsOutcome.value.sets ?? []) : [];
      const serverJobs =
        jobsOutcome.status === "fulfilled" ? (jobsOutcome.value.jobs ?? []) : [];
      if (!serverSets.length && !serverJobs.length) return;

      update((current) => {
        const existing = current.studySets ?? [];
        const byBackendId = new Map(
          serverSets.map((s) => {
            const prev = existing.find((e) => e.backendSetId === s.set_id);
            const baseCfg: StudyConfig = prev?.config ?? {
              kind: s.kind === "flashcards" ? "flashcard" : "quiz",
              sourceIds: s.source_ids,
              count: s.item_count || 5,
              difficulty: "medium",
              focus: "",
              language: "auto",
            };
            return [s.set_id, mapPublicSetToStudySet(s, baseCfg)] as const;
          }),
        );
        const byJobId = new Map(serverJobs.map((j) => [j.job_id, j] as const));
        const placedBackendIds = new Set<string>();
        const placedJobIds = new Set<string>();

        const merged = existing.map((e) => {
          if (e.backendSetId && byBackendId.has(e.backendSetId)) {
            placedBackendIds.add(e.backendSetId);
            return { ...e, ...byBackendId.get(e.backendSetId)! };
          }
          if (e.backendJobId && byJobId.has(e.backendJobId)) {
            const job = byJobId.get(e.backendJobId)!;
            placedJobIds.add(job.job_id);
            if (job.status === "DONE" && job.set_id && byBackendId.has(job.set_id)) {
              placedBackendIds.add(job.set_id);
              return { ...byBackendId.get(job.set_id)!, backendJobId: job.job_id };
            }
            if (job.status === "FAILED") {
              return {
                ...e,
                status: "error" as const,
                error: job.error_message || "Could not create the study set.",
              };
            }
            return mapJobToPendingStudySet(job, e);
          }
          return e;
        });

        const freshPending = serverJobs
          .filter(
            (j) =>
              (j.status === "PENDING" || j.status === "PROCESSING") &&
              !placedJobIds.has(j.job_id) &&
              !(j.set_id && byBackendId.has(j.set_id)),
          )
          .map((j) => mapJobToPendingStudySet(j));

        const freshSets = serverSets
          .filter((s) => !placedBackendIds.has(s.set_id))
          .map((s) => byBackendId.get(s.set_id)!);

        return {
          ...current,
          studySets: [...freshPending, ...freshSets, ...merged],
        };
      });
    });
    return () => {
      active = false;
    };
  }, [workspace.id]);
  useEffect(() => {
    if (!activeJobKey || !apiFor(workspace.id)) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const jobIds = activeJobKey.split(",");

    const pollOnce = async () => {
      let keepPolling = false;
      for (const jobId of jobIds) {
        if (!active) return;
        try {
          const res = await getStudyJobApi(workspace.id, jobId);
          if (!active) return;
          if (res.job.status === "DONE") {
            let publicSet = res.study_set;
            if (!publicSet && res.job.set_id) {
              const allSets = await listStudySetsApi(workspace.id);
              if (!active) return;
              publicSet =
                allSets.sets.find((s) => s.set_id === res.job.set_id) ?? null;
            }
            if (publicSet) {
              let completedId: string | null = null;
              update((current) => {
                const existing = current.studySets ?? [];
                const prev = existing.find((s) => s.backendJobId === jobId);
                const mapped: StudySet = {
                  ...mapPublicSetToStudySet(
                    publicSet!,
                    studyConfigFromJob(res.job, prev?.config),
                  ),
                  backendJobId: jobId,
                };
                completedId = mapped.id;
                const filtered = existing.filter(
                  (s) =>
                    s.backendJobId !== jobId &&
                    s.backendSetId !== mapped.backendSetId,
                );
                return { ...current, studySets: [mapped, ...filtered] };
              });
              if (completedId) onSelect(completedId);
            } else {
              update((current) => ({
                ...current,
                studySets: current.studySets?.map((s) =>
                  s.backendJobId === jobId
                    ? {
                        ...s,
                        status: "error",
                        error: "Completed study set could not be loaded.",
                      }
                    : s,
                ),
              }));
            }
          } else if (res.job.status === "FAILED") {
            update((current) => ({
              ...current,
              studySets: current.studySets?.map((s) =>
                s.backendJobId === jobId
                  ? {
                      ...s,
                      status: "error",
                      error:
                        res.job.error_message ||
                        "Could not create the study set.",
                    }
                  : s,
              ),
            }));
          } else {
            keepPolling = true;
          }
        } catch {
          keepPolling = true;
        }
      }
      if (active && keepPolling) {
        timer = setTimeout(() => {
          void pollOnce();
        }, 1500);
      }
    };

    timer = setTimeout(() => {
      void pollOnce();
    }, 1500);

    return () => {
      active = false;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [workspace.id, activeJobKey]);
  const changeSet = (id: string, change: (set: StudySet) => StudySet) =>
    update((current) => ({
      ...current,
      studySets: current.studySets?.map((set) =>
        set.id === id ? change(set) : set,
      ),
    }));
  const addSet = (set: StudySet) =>
    update((current) => ({
      ...current,
      studySets: [set, ...(current.studySets ?? [])],
    }));
  const closeConfig = () => {
    setConfig(null);
    clearLaunch();
  };
  const generate = async (settings: StudyConfig, retry?: StudySet) => {
    if (working || !settings.sourceIds.length) return;
    const sources = settings.sourceIds.map((id) =>
      available.find((source) => source.id === id),
    );
    if (sources.some((source) => !source)) {
      setConfig({
        ...settings,
        sourceIds: sources.flatMap((source) => source?.id ?? []),
      });
      return;
    }
    const base =
      settings.focus.trim() ||
      (sources.length === 1
        ? sources[0]?.name.replace(/\.[^.]+$/, "")
        : "Selected documents");
    const desiredTitle = retry?.title ?? `${tools[settings.kind].label} · ${base}`;
    const requestKey =
      retry?.idempotencyKey && !retry.backendJobId
        ? retry.idempotencyKey
        : crypto.randomUUID();
    const set: StudySet = {
      id: retry?.id ?? crypto.randomUUID(),
      title: desiredTitle,
      createdAt: retry?.createdAt ?? new Date().toISOString(),
      status: "generating",
      idempotencyKey: requestKey,
      backendJobId: undefined,
      config: settings,
      items: [],
    };
    if (retry) changeSet(set.id, () => set);
    else addSet(set);
    closeConfig();
    try {
      if (apiFor(workspace.id)) {
        const res = await generateStudySetApi(
          workspace.id,
          settings,
          desiredTitle,
          requestKey,
        );
        if (res.study_set) {
          const mapped: StudySet = {
            ...mapPublicSetToStudySet(res.study_set, settings),
            backendJobId: res.job_id ?? undefined,
          };
          changeSet(set.id, () => mapped);
          onSelect(mapped.id);
          return;
        }
        if (res.job) {
          if (res.job.status === "FAILED") {
            changeSet(set.id, (current) => ({
              ...current,
              backendJobId: res.job!.job_id,
              status: "error",
              error:
                res.job!.error_message ||
                res.message ||
                "Could not create the study set.",
            }));
            return;
          }
          changeSet(set.id, (current) => ({
            ...current,
            backendJobId: res.job!.job_id,
            idempotencyKey: requestKey,
            title: res.job!.title?.trim() || desiredTitle,
            status: "generating",
          }));
          return;
        }
        const detailMsg = [
          res.message,
          ...(res.source_issues ?? []).map((i) => i.message),
          ...(res.generation_issues ?? []).map((i) => i.message),
        ]
          .filter(Boolean)
          .join(" ");
        changeSet(set.id, (current) => ({
          ...current,
          status: "error",
          error: detailMsg || "Insufficient usable content to create a study set.",
        }));
        return;
      }
      const items = await createStudyItems(workspace, settings);
      changeSet(set.id, (current) => ({
        ...current,
        items,
        status: "ready",
        engine: "extractive",
        offlineExtractive: true,
      }));
    } catch (error) {
      const { message } = extractStudyErrorMessage(error);
      changeSet(set.id, (current) => ({
        ...current,
        status: "error",
        error: message || "Could not create the study set.",
      }));
    }
  };
  const openSample = (kind: StudyKind) => {
    const sample = sampleStudy(kind);
    if (!sets.some((set) => set.id === sample.id)) addSet(sample);
    onSelect(sample.id);
  };
  const createReview = (set: StudySet, items: StudyItem[]) => {
    const deck = {
      id: crypto.randomUUID(),
      title: `Review · ${set.title}`,
      createdAt: new Date().toISOString(),
      status: "ready",
      engine: "review",
      config: {
        ...set.config,
        kind: "flashcard",
        count: items.length,
        sourceIds: [...new Set(items.map((item) => item.citation.docId))],
      },
      items: reviewCards(items),
    } satisfies StudySet;
    addSet(deck);
    onSelect(deck.id);
  };

  return (
    <>
      <div className="nb-panel-content nb-rail-surface" ref={motionRef}>
        {selected ? (
          <StudySession
            key={selected.id}
            set={selected}
            workspaceId={apiFor(workspace.id) ? workspace.id : undefined}
            expanded={expanded}
            onExpand={onExpand}
            onBack={() => onSelect(null)}
            onUpdate={(change) => changeSet(selected.id, change)}
            onSource={onSource}
            onReview={(items) => createReview(selected, items)}
          />
        ) : (
          <>
            <header className="nb-panel-header study-studio-header">
              <h2>Studio</h2>
              <button
                className="icon-button"
                aria-label="Collapse Studio"
                onClick={onClose}
              >
                <PanelRightClose size={18} />
              </button>
            </header>
            <div className="study-scroll study-studio-body">
              <div className="study-tools" aria-label="Study tools">
                {toolEntries.map(([kind, tool]) => (
                  <div className="study-tool" data-kind={kind} key={kind}>
                    <button
                      className="study-tool-main"
                      onClick={() => setConfig(studyConfig(workspace, kind))}
                    >
                      <img
                        className="study-tool-icon"
                        src={tool.icon}
                        width={44}
                        height={44}
                        alt=""
                      />
                      <strong>{tool.label}</strong>
                      <span>{tool.description}</span>
                    </button>
                    <button
                      className="icon-button study-tool-settings"
                      aria-label={`Customize ${tool.label}`}
                      title={`Customize ${tool.label}`}
                      onClick={() => setConfig(studyConfig(workspace, kind))}
                    >
                      <Settings2 size={16} />
                    </button>
                  </div>
                ))}
                <div className="study-tool" data-kind="email">
                  <button className="study-tool-main" onClick={onComposeEmail}>
                    <img
                      className="study-tool-icon"
                      src={emailIcon}
                      width={44}
                      height={44}
                      alt=""
                    />
                    <strong>Draft &amp; send email</strong>
                    <span>Write an email from this note.</span>
                  </button>
                  <button
                    className="icon-button study-tool-settings"
                    aria-label="Customize email"
                    title="Customize email"
                    onClick={onComposeEmail}
                  >
                    <Settings2 size={16} />
                  </button>
                </div>
              </div>
              <section className="study-history" aria-label="Study set history">
                <div className="study-history-title">
                  <h3>Study history</h3>
                  <span>
                    {sets.length} {sets.length === 1 ? "set" : "sets"}
                  </span>
                </div>
                {sets.length ? (
                  <ul className="study-history-list">
                    {sets.map((set) => {
                      const tool = tools[set.config.kind];
                      const progress =
                        set.config.kind === "flashcard"
                          ? `${set.items.filter((item) => set.mastered?.[item.id]).length}/${set.items.length} mastered`
                          : set.lastScore
                            ? `${set.lastScore.correct}/${set.lastScore.total} correct`
                            : set.quiz
                              ? `${Object.keys(set.quiz.answers).length}/${set.quiz.order.length} answered`
                              : "Not started";
                      const sourceCount =
                        set.status === "ready"
                          ? new Set(
                              set.items.map((item) => item.citation.docId),
                            ).size
                          : set.config.sourceIds.length;
                      return (
                        <li key={set.id}>
                          <div className="study-history-row">
                            <img
                              className="study-history-icon"
                              src={tool.icon}
                              width={24}
                              height={24}
                              alt=""
                            />
                            {set.status === "ready" ? (
                              <button
                                className="study-open"
                                onClick={() => onSelect(set.id)}
                              >
                                <strong title={set.title}>{set.title}</strong>
                                <span>
                                  {dateFormat.format(new Date(set.createdAt))} ·{" "}
                                  {sourceCount}{" "}
                                  {sourceCount === 1 ? "source" : "sources"}
                                </span>
                                <span>
                                  {progress}
                                  {set.engine === "sample"
                                    ? " · Sample set"
                                    : ""}
                                  {set.offlineExtractive
                                    ? " · Offline extractive"
                                    : ""}
                                  {set.isVerified === true
                                    ? " · Verified"
                                    : set.isVerified === false
                                      ? " · Needs review"
                                      : ""}
                                  {set.stale ? " · Source updated" : ""}
                                  {set.items.length < set.config.count &&
                                  set.engine !== "sample" &&
                                  set.engine !== "review"
                                    ? ` · Created ${set.items.length}/${set.config.count}`
                                    : ""}
                                </span>
                              </button>
                            ) : (
                              <div className="study-history-status">
                                <strong>{set.title}</strong>
                                {set.status === "generating" ? (
                                  <span
                                    className="study-skeleton"
                                    role="status"
                                  >
                                    Creating study set…
                                    <i />
                                  </span>
                                ) : (
                                  <>
                                    <span className="study-error" role="status">
                                      {set.error}
                                    </span>
                                    <button
                                      className="study-text-button"
                                      disabled={working}
                                      onClick={() =>
                                        void generate(set.config, set)
                                      }
                                    >
                                      <RotateCcw size={14} /> Retry
                                    </button>
                                  </>
                                )}
                              </div>
                            )}
                            {set.status !== "generating" && (
                              <button
                                className="icon-button study-more"
                                aria-expanded={menu === set.id}
                                aria-label={`Options for ${set.title}`}
                                onClick={() =>
                                  setMenu(menu === set.id ? null : set.id)
                                }
                              >
                                <MoreHorizontal size={19} />
                              </button>
                            )}
                          </div>
                          {menu === set.id && (
                            <div className="study-row-actions">
                              <button
                                className="study-text-button"
                                onClick={() => {
                                  setTitle(set.title);
                                  setDialog({ type: "rename", set });
                                  setMenu(null);
                                }}
                              >
                                <Pencil size={14} /> Rename
                              </button>
                              {set.engine !== "review" &&
                                set.engine !== "sample" && (
                                  <button
                                    className="study-text-button"
                                    disabled={working}
                                    onClick={() => {
                                      setConfig({
                                        ...set.config,
                                        sourceIds: set.config.sourceIds.filter(
                                          (id) =>
                                            available.some(
                                              (source) => source.id === id,
                                            ),
                                        ),
                                      });
                                      setMenu(null);
                                    }}
                                  >
                                    <RotateCcw size={14} /> Regenerate
                                  </button>
                                )}
                              {(set.engine === "sample" ||
                                set.engine === "review") && (
                                <button
                                  className="study-text-button"
                                  onClick={() => {
                                    changeSet(set.id, (current) => ({
                                      ...current,
                                      mastered: undefined,
                                      quiz: undefined,
                                      lastScore: undefined,
                                    }));
                                    setMenu(null);
                                    onSelect(set.id);
                                  }}
                                >
                                  <RotateCcw size={14} /> Regenerate
                                </button>
                              )}
                              <button
                                className="study-text-button study-error"
                                onClick={() => {
                                  setDialog({ type: "delete", set });
                                  setMenu(null);
                                }}
                              >
                                <Trash2 size={14} /> Delete
                              </button>
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <div className="study-empty">
                    <BookOpen size={24} strokeWidth={1.5} />
                    <h3>No study sets yet</h3>
                    <p>
                      Flashcards and quizzes you create from documents will
                      appear here.
                    </p>
                  </div>
                )}
                {toolEntries.some(
                  ([kind]) => !sets.some((set) => set.id === `sample-${kind}`),
                ) && (
                  <div className="study-samples">
                    <span>Try a sample</span>
                    {toolEntries
                      .filter(
                        ([kind]) =>
                          !sets.some((set) => set.id === `sample-${kind}`),
                      )
                      .map(([kind, tool]) => (
                        <button
                          key={kind}
                          className="study-text-button"
                          onClick={() => openSample(kind)}
                        >
                          {tool.label} ·{" "}
                          {kind === "quiz" ? "5 questions" : "8 cards"}{" "}
                          <ArrowUpRight size={14} />
                        </button>
                      ))}
                  </div>
                )}
              </section>
              <section className="study-history" aria-label="Email history">
                <div className="study-history-title">
                  <h3>Email history</h3>
                  <span>{emails.length}</span>
                </div>
                {emails.length ? (
                  <ul className="study-history-list">
                    {emails.map((email) => (
                      <li key={email.id}>
                        <div className="study-history-row studio-email-row">
                          <img
                            className="study-history-icon"
                            src={emailIcon}
                            width={24}
                            height={24}
                            alt=""
                          />
                          <button
                            className="study-open"
                            onClick={() => onOpenEmail?.(email.id)}
                          >
                            <strong title={email.title}>{email.title}</strong>
                            <span>
                              {email.draft?.to ||
                                email.config.recipient ||
                                "No recipient"}
                            </span>
                            <span>
                              {emailStatus(email)} ·{" "}
                              {dateFormat.format(new Date(email.updatedAt))}
                            </span>
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="studio-email-empty" style={{ padding: "8px 16px", color: "var(--muted)", fontSize: "0.85rem" }}>
                    Emails you draft or send appear here.
                  </p>
                )}
              </section>
            </div>
          </>
        )}
      </div>
      {config && (
        <StudyCreateDialog
          config={config}
          sources={available}
          working={working}
          onChange={setConfig}
          onClose={closeConfig}
          onCreate={() => void generate(config)}
        />
      )}
      {dialog && (
        <Modal
          title={
            dialog.type === "rename" ? "Rename study set" : "Delete study set?"
          }
          onClose={() => setDialog(null)}
          className="study-modal"
        >
          <form
            className="study-config"
            onSubmit={(event) => {
              event.preventDefault();
              if (dialog.type === "rename" && !title.trim()) return;
              const nextTitle = title.trim();
              const target = dialog.set;
              if (dialog.type === "rename") {
                changeSet(target.id, (set) => ({
                  ...set,
                  title: nextTitle,
                }));
                if (apiFor(workspace.id) && target.backendSetId) {
                  void renameStudySetApi(
                    workspace.id,
                    target.backendSetId,
                    nextTitle,
                  ).catch(() => {});
                }
              } else {
                update((current) => ({
                  ...current,
                  studySets: current.studySets?.filter(
                    (set) => set.id !== target.id,
                  ),
                }));
                if (apiFor(workspace.id) && target.backendSetId) {
                  void deleteStudySetApi(
                    workspace.id,
                    target.backendSetId,
                  ).catch(() => {});
                }
              }
              setDialog(null);
            }}
          >
            {dialog.type === "rename" ? (
              <label>
                Study set name
                <input
                  autoFocus
                  required
                  maxLength={120}
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                />
              </label>
            ) : (
              <p>
                “{dialog.set.title}” and its progress will be removed from study
                history.
              </p>
            )}
            <div className="modal-actions">
              <DialogCancel />
              <button
                type="submit"
                className="button study-primary"
                disabled={dialog.type === "rename" && !title.trim()}
              >
                {dialog.type === "rename" ? "Save name" : "Delete study set"}
              </button>
            </div>
          </form>
        </Modal>
      )}
    </>
  );
}
