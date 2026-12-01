import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  Layers,
  Maximize2,
  Minimize2,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Shuffle,
  X,
} from "lucide-react";
import {
  extractStudyErrorMessage,
  flashcardActionApi,
  startStudyPracticeApi,
  submitQuizPracticeApi,
  toStudyCitation,
  type FlashcardPracticePayload,
  type QuizPracticeStartPayload,
} from "./f2-study-api";
import {
  quizTopics,
  scoreQuiz,
  shuffled,
  type QuizProgress,
  type StudyCitation,
  type StudyItem,
  type StudySet,
} from "./study-model";

type SessionProps = {
  set: StudySet;
  workspaceId?: string;
  expanded: boolean;
  onExpand: () => void;
  onBack: () => void;
  onUpdate: (change: (current: StudySet) => StudySet) => void;
  onSource: (citation: StudyCitation) => void;
  onReview: (items: StudyItem[]) => void;
};

export function StudyProgress({
  value,
  max,
  label,
}: {
  value: number;
  max: number;
  label: string;
}) {
  const total = Math.max(1, max);
  return (
    <div
      className="study-progress"
      role="progressbar"
      aria-valuenow={value}
      aria-valuemin={0}
      aria-valuemax={total}
      aria-label={label}
    >
      <span
        className="study-progress-fill"
        style={{ "--study-progress": value / total } as CSSProperties}
      />
    </div>
  );
}

function FlashcardFace({
  item,
  back,
  hidden,
  descriptionId,
}: {
  item: StudyItem;
  back: boolean;
  hidden?: boolean;
  descriptionId?: string;
}) {
  return (
    <span className="study-flip-face" data-back={back} aria-hidden={hidden}>
      <span className="study-face-label">{back ? "Answer" : item.topic}</span>
      <strong id={descriptionId}>{back ? item.answer : item.question}</strong>
      <span className="study-flip-hint">
        <RotateCcw size={15} />{" "}
        {back ? "Back to question" : "Flip to see answer"}
      </span>
    </span>
  );
}

function QuizScore({ percent }: { percent: number }) {
  const score = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const label = score.current;
    const preference = matchMedia("(prefers-reduced-motion: reduce)");
    if (!label || preference.matches || percent === 0) return;
    const start = performance.now();
    let frame: number;
    const count = (now: number) => {
      const progress = preference.matches
        ? 1
        : Math.min((now - start) / 260, 1);
      label.textContent = `${Math.round(percent * (1 - (1 - progress) ** 2))}%`;
      if (progress < 1) frame = requestAnimationFrame(count);
    };
    count(start);
    return () => cancelAnimationFrame(frame);
  }, [percent]);
  return (
    <strong>
      <span className="sr-only">{percent}%</span>
      <span aria-hidden="true" ref={score}>
        {percent}%
      </span>
    </strong>
  );
}

function SourceChip({
  citation,
  open,
}: {
  citation: StudyCitation;
  open: () => void;
}) {
  const lineSuffix =
    citation.startLine && citation.endLine
      ? ` · L${citation.startLine}${citation.endLine !== citation.startLine ? `-${citation.endLine}` : ""}`
      : "";
  return (
    <button
      className="study-citation"
      onClick={open}
      title={`${citation.file} · Page ${citation.page}${lineSuffix}`}
    >
      <BookOpen size={15} />
      <span>{citation.file}</span>
      <span>
        · p. {citation.page}
        {lineSuffix}
      </span>
    </button>
  );
}

function StudyStatusBanner({ set }: { set: StudySet }) {
  const isUnverifiedDraft =
    set.practiceMode === "unverified_draft" || set.isVerified === false;
  const label =
    set.engine === "sample"
      ? "Sample preview · illustrative content"
      : set.offlineExtractive
        ? "Offline extractive mode · sources indexed locally"
        : isUnverifiedDraft
          ? "Unverified draft · review source citations below"
          : set.isVerified
            ? "Verified against workspace sources"
            : null;
  if (!label && !set.stale && !set.note) return null;
  return (
    <div className="study-status-banner" role="status">
      {label && (
        <span className="study-verification-pill">
          {isUnverifiedDraft ? (
            <ShieldAlert size={14} />
          ) : (
            <ShieldCheck size={14} />
          )}
          <span>{label}</span>
        </span>
      )}
      {set.note && <p className="study-status-note">{set.note}</p>}
      {set.stale && (
        <p className="study-error">
          Source documents were updated or removed after this set was generated.
          Regenerate to practice with current sources.
        </p>
      )}
    </div>
  );
}

export default function StudySession(props: SessionProps) {
  const { set, expanded, onExpand, onBack } = props;
  const flashcard = set.config.kind === "flashcard";
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    title.current?.focus({ preventScroll: true });
  }, []);
  return (
    <>
      <header className="nb-panel-header study-session-header">
        <button
          className="icon-button"
          aria-label="Back to Studio history"
          onClick={onBack}
        >
          <ArrowLeft size={19} />
        </button>
        <div>
          <h2 tabIndex={-1} ref={title}>
            {set.title}
          </h2>
          <span>
            {flashcard ? "Flashcard" : "Quiz"}
            {set.engine === "sample" ? " · Sample set" : ""}
            {set.offlineExtractive ? " · Offline extractive" : ""}
          </span>
        </div>
        <button
          className="icon-button"
          aria-label={
            expanded ? "Exit expanded study mode" : "Expand study mode"
          }
          onClick={onExpand}
        >
          {expanded ? <Minimize2 size={18} /> : <Maximize2 size={18} />}
        </button>
      </header>
      <StudyStatusBanner set={set} />
      {flashcard ? <Flashcards {...props} /> : <Quiz {...props} />}
    </>
  );
}

function needsReviewBeforePractice(set: StudySet) {
  return set.backendStatus === "REVIEW_REQUIRED" || (set.isVerified === false && set.verifiedCount === 0);
}

function Flashcards({ set, workspaceId, onUpdate, onSource }: SessionProps) {
  const liveBackend = !!(set.backendSetId && workspaceId);
  const scroll = useRef<HTMLDivElement>(null);
  const [order, setOrder] = useState(() => set.items.map((item) => item.id));
  const [cardId, setCardId] = useState(order[0]);
  const [flipped, setFlipped] = useState(false);
  const [unmastered, setUnmastered] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(
    set.practiceSessionId ?? null,
  );
  const [sessionError, setSessionError] = useState<string | null>(null);
  const requiresReview = needsReviewBeforePractice(set);
  const [needsDraftConfirm, setNeedsDraftConfirm] = useState(requiresReview);
  const [starting, setStarting] = useState(liveBackend && !requiresReview);
  const [flight, setFlight] = useState<{
    item: StudyItem;
    back: boolean;
    remembered: boolean;
  } | null>(null);

  const initLiveSession = (allowDraft: boolean) => {
    if (!set.backendSetId || !workspaceId) return;
    setStarting(true);
    setSessionError(null);
    setNeedsDraftConfirm(false);
    void startStudyPracticeApi(workspaceId, set.backendSetId, {
      session_id: set.practiceSessionId,
      allow_unverified_review: allowDraft,
    })
      .then((res) => {
        if (res.kind !== "flashcards") return;
        const fc = res as FlashcardPracticePayload;
        setSessionId(fc.session_id);
        setCardId(fc.card_id);
        setFlipped(fc.revealed);
        onUpdate((current) => ({
          ...current,
          practiceSessionId: fc.session_id,
          isVerified: fc.is_verified,
          practiceMode: fc.practice_mode,
          mastered: Object.fromEntries(fc.mastered_ids.map((id) => [id, true])),
          items: current.items.map((it) =>
            it.id === fc.card_id && fc.revealed && fc.back
              ? {
                  ...it,
                  answer: fc.back,
                  citation: fc.source_refs?.[0]
                    ? toStudyCitation(
                        fc.source_refs[0],
                        current.config.sourceIds[0] ?? "",
                      )
                    : it.citation,
                }
              : it,
          ),
        }));
      })
      .catch((error) => {
        const { code, message } = extractStudyErrorMessage(error);
        if (code === "RESOURCE_NOT_READY" && !allowDraft) {
          setNeedsDraftConfirm(true);
        } else if (code === "SOURCE_CHANGED") {
          onUpdate((c) => ({ ...c, stale: true }));
          setSessionError(message);
        } else {
          setSessionError(message);
        }
      })
      .finally(() => setStarting(false));
  };

  useEffect(() => {
    if (!liveBackend || requiresReview) return;
    initLiveSession(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [set.backendSetId, workspaceId]);

  useEffect(() => {
    if (!flight) return;
    const preference = matchMedia("(prefers-reduced-motion: reduce)");
    const reduce = () => {
      if (preference.matches) setFlight(null);
    };
    reduce();
    preference.addEventListener("change", reduce);
    return () => preference.removeEventListener("change", reduce);
  }, [flight]);
  const cardTextId = useId();
  const mastered = set.mastered ?? {};
  const remembered = set.items.filter((item) => mastered[item.id]).length;
  const visible =
    liveBackend || !unmastered ? order : order.filter((id) => !mastered[id]);
  const index = Math.max(0, visible.indexOf(cardId));
  const item = set.items.find((candidate) => candidate.id === visible[index]);
  const select = (id: string) => {
    setCardId(id);
    setFlipped(false);
  };
  const applyFlashcardPayload = (fc: FlashcardPracticePayload) => {
    setCardId(fc.card_id);
    setFlipped(fc.revealed);
    onUpdate((current) => ({
      ...current,
      mastered: Object.fromEntries(fc.mastered_ids.map((id) => [id, true])),
      items: current.items.map((it) =>
        it.id === fc.card_id && fc.revealed && fc.back
          ? {
              ...it,
              answer: fc.back,
              citation: fc.source_refs?.[0]
                ? toStudyCitation(
                    fc.source_refs[0],
                    current.config.sourceIds[0] ?? "",
                  )
                : it.citation,
              sourceRefs: fc.source_refs?.map((r) =>
                toStudyCitation(r, current.config.sourceIds[0] ?? ""),
              ),
            }
          : it,
      ),
    }));
  };
  const handleFlip = () => {
    if (!item) return;
    if (liveBackend && workspaceId && sessionId) {
      void flashcardActionApi(workspaceId, sessionId, {
        action: "flip",
        card_id: item.id,
      })
        .then(applyFlashcardPayload)
        .catch((error) => {
          const { message } = extractStudyErrorMessage(error);
          setSessionError(message);
        });
      return;
    }
    setFlipped((value) => !value);
  };
  const move = (delta: number) => {
    if (!item) return;
    if (liveBackend && workspaceId && sessionId) {
      const action = delta > 0 ? "next" : "previous";
      void flashcardActionApi(workspaceId, sessionId, {
        action,
        card_id: item.id,
      })
        .then(applyFlashcardPayload)
        .catch((error) => {
          const { message } = extractStudyErrorMessage(error);
          setSessionError(message);
        });
      return;
    }
    const next = visible[index + delta];
    if (next) select(next);
  };
  const mark = (value: boolean) => {
    if (!item) return;
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setFlight({ item, back: flipped, remembered: value });
    }
    if (liveBackend && workspaceId && sessionId) {
      void flashcardActionApi(workspaceId, sessionId, {
        action: "mastered",
        card_id: item.id,
        mastered: value,
      })
        .then((fc) => {
          applyFlashcardPayload(fc);
          if (index + 1 < visible.length) {
            return flashcardActionApi(workspaceId, sessionId, {
              action: "next",
              card_id: fc.card_id,
            }).then(applyFlashcardPayload);
          }
        })
        .catch((error) => {
          const { message } = extractStudyErrorMessage(error);
          setSessionError(message);
        });
      return;
    }
    onUpdate((current) => ({
      ...current,
      mastered: { ...current.mastered, [item.id]: value },
    }));
    const next =
      visible[index + 1] ??
      (unmastered && value ? visible[index - 1] : undefined);
    if (next) select(next);
    else setFlipped(false);
  };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (
        needsDraftConfirm ||
        !item ||
        !scroll.current?.getClientRects().length ||
        event.defaultPrevented ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        document.querySelector('[role="dialog"]') ||
        (event.target instanceof HTMLElement &&
          event.target.closest(
            "button, a, input, select, textarea, [contenteditable]",
          ))
      )
        return;
      if (event.code === "Space") {
        event.preventDefault();
        handleFlip();
      } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        move(event.key === "ArrowLeft" ? -1 : 1);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  if (liveBackend && starting) {
    return (
      <div className="study-scroll" ref={scroll}>
        <div className="study-content">
          <p className="study-skeleton" role="status">
            Starting practice session…
          </p>
        </div>
      </div>
    );
  }
  if (liveBackend && needsDraftConfirm) {
    return (
      <div className="study-scroll" ref={scroll}>
        <div className="study-content">
          <div className="study-empty">
            <ShieldAlert size={24} />
            <h3>Review required before verified practice</h3>
            <p>
              These flashcards are outside automated proof (REVIEW_REQUIRED). You
              can still study them as an unverified draft with source citations.
            </p>
            <button
              className="button study-primary"
              onClick={() => initLiveSession(true)}
            >
              Open unverified draft
            </button>
          </div>
        </div>
      </div>
    );
  }
  if (liveBackend && sessionError) {
    return (
      <div className="study-scroll" ref={scroll}>
        <div className="study-content">
          <p className="study-error" role="alert">
            {sessionError}
          </p>
        </div>
      </div>
    );
  }
  return (
    <div className="study-scroll" ref={scroll}>
      <div className="study-content">
        <div className="study-metadata">
          <span>
            {item ? `Card ${index + 1} / ${visible.length}` : "Review complete"}
          </span>
          <strong>
            {remembered}/{set.items.length} mastered
          </strong>
        </div>
        <StudyProgress
          value={remembered}
          max={set.items.length}
          label="Cards mastered"
        />
        {!liveBackend && (
          <div className="study-actions study-card-options">
            <button
              className="button"
              onClick={() => {
                const next = shuffled(order);
                setOrder(next);
                const first = next.find((id) => !unmastered || !mastered[id]);
                if (first) select(first);
              }}
            >
              <Shuffle size={16} /> Shuffle
            </button>
            <label>
              <input
                type="checkbox"
                checked={unmastered}
                onChange={(event) => {
                  setUnmastered(event.target.checked);
                  setFlipped(false);
                }}
              />{" "}
              Only unmastered cards
            </label>
          </div>
        )}
        <div className="study-card-stage" data-departing={!!flight}>
          {item ? (
            <button
              key={item.id}
              className="study-flip"
              data-flipped={flipped}
              onClick={handleFlip}
              aria-label={
                flipped ? "Show question" : "Flip card to reveal answer"
              }
              aria-describedby={cardTextId}
            >
              <span className="study-flip-inner">
                <FlashcardFace
                  item={item}
                  back={false}
                  hidden={flipped}
                  descriptionId={flipped ? undefined : cardTextId}
                />
                <FlashcardFace
                  item={item}
                  back
                  hidden={!flipped}
                  descriptionId={flipped ? cardTextId : undefined}
                />
              </span>
            </button>
          ) : (
            <div className="study-empty">
              <Check size={24} />
              <h3>You mastered all cards</h3>
              <button className="button" onClick={() => setUnmastered(false)}>
                Show all cards
              </button>
            </div>
          )}
          {flight && (
            <div
              key={flight.item.id}
              className="study-card-flight"
              data-remembered={flight.remembered}
              aria-hidden="true"
              onAnimationEnd={() => setFlight(null)}
            >
              <FlashcardFace item={flight.item} back={flight.back} />
            </div>
          )}
        </div>
        {item && (
          <>
            {(!liveBackend || flipped) && item.citation.quote && (
              <SourceChip
                citation={item.citation}
                open={() => onSource(item.citation)}
              />
            )}
            <div className="study-actions study-card-nav">
              <button
                className="button"
                aria-label="Previous card"
                onClick={() => move(-1)}
                disabled={index === 0}
              >
                <ArrowLeft size={18} />
              </button>
              <button className="button" onClick={() => mark(false)}>
                Needs review
              </button>
              <button
                className="button study-primary"
                onClick={() => mark(true)}
              >
                <Check size={16} /> Mastered
              </button>
              <button
                className="button"
                aria-label="Next card"
                onClick={() => move(1)}
                disabled={index === visible.length - 1}
              >
                <ArrowRight size={18} />
              </button>
            </div>
            <p className="study-shortcuts">
              <kbd>Space</kbd> flip card <span>·</span> <kbd>←</kbd>{" "}
              <kbd>→</kbd> change cards
            </p>
          </>
        )}
      </div>
    </div>
  );
}

function Quiz({ set, workspaceId, onUpdate, onSource, onReview }: SessionProps) {
  const liveBackend = !!(set.backendSetId && workspaceId);
  const initial: QuizProgress = {
    order: set.items.map((item) => item.id),
    answers: {},
    complete: false,
  };
  const progress = set.quiz ?? initial;
  const items = progress.order.flatMap(
    (id) => set.items.find((item) => item.id === id) ?? [],
  );
  const [position, setPosition] = useState(() => {
    const next = items.findIndex(
      (item) => progress.answers[item.id] === undefined,
    );
    return next === -1 ? Math.max(0, items.length - 1) : next;
  });
  const [choice, setChoice] = useState<number | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(
    set.practiceSessionId ?? null,
  );
  const [sessionError, setSessionError] = useState<string | null>(null);
  const requiresReview = needsReviewBeforePractice(set);
  const [needsDraftConfirm, setNeedsDraftConfirm] = useState(requiresReview);
  const [starting, setStarting] = useState(liveBackend && !progress.complete && !requiresReview);
  const [submitting, setSubmitting] = useState(false);

  const initLiveQuiz = (allowDraft: boolean, forceNewSession = false) => {
    if (!set.backendSetId || !workspaceId) return;
    setStarting(true);
    setSessionError(null);
    setNeedsDraftConfirm(false);
    void startStudyPracticeApi(workspaceId, set.backendSetId, {
      session_id: forceNewSession ? undefined : set.practiceSessionId,
      allow_unverified_review: allowDraft,
    })
      .then((res) => {
        if (res.kind !== "quiz") return;
        const qRes = res as QuizPracticeStartPayload;
        setSessionId(qRes.session_id);
        onUpdate((current) => {
          const updatedItems: StudyItem[] = qRes.questions.map((q) => {
            const existing = current.items.find((it) => it.id === q.question_id);
            return {
              id: q.question_id,
              question: q.question,
              answer: existing?.answer ?? "",
              topic: existing?.topic ?? "Source concept",
              citation: existing?.citation ?? toStudyCitation(undefined, current.config.sourceIds[0] ?? ""),
              options: q.options.map((o) => o.text),
              optionIds: q.options.map((o) => o.option_id),
              supportStatus: q.support_status,
            };
          });
          return {
            ...current,
            practiceSessionId: qRes.session_id,
            isVerified: qRes.is_verified,
            practiceMode: qRes.practice_mode,
            items: updatedItems,
            quiz: {
              order: updatedItems.map((i) => i.id),
              answers: forceNewSession ? {} : (current.quiz?.answers ?? {}),
              complete: qRes.status === "SUBMITTED",
            },
          };
        });
      })
      .catch((error) => {
        const { code, message } = extractStudyErrorMessage(error);
        if (code === "RESOURCE_NOT_READY" && !allowDraft) {
          setNeedsDraftConfirm(true);
        } else if (code === "SOURCE_CHANGED") {
          onUpdate((c) => ({ ...c, stale: true }));
          setSessionError(message);
        } else {
          setSessionError(message);
        }
      })
      .finally(() => setStarting(false));
  };

  useEffect(() => {
    if (!liveBackend || progress.complete || requiresReview) return;
    initLiveQuiz(false, !set.practiceSessionId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [set.backendSetId, workspaceId]);

  const item = items[position];
  const chosen = item ? progress.answers[item.id] : undefined;
  const wrong = items.filter(
    (question) => progress.answers[question.id] !== question.correctIndex,
  );
  const score = scoreQuiz(items, progress.answers);
  const restart = (order: string[]) => {
    setPosition(0);
    setChoice(null);
    if (liveBackend) {
      onUpdate((current) => ({
        ...current,
        practiceSessionId: undefined,
        quiz: { order, answers: {}, complete: false },
      }));
      if (requiresReview) {
        setNeedsDraftConfirm(true);
      } else {
        initLiveQuiz(set.practiceMode === "unverified_draft", true);
      }
    } else {
      onUpdate((current) => ({
        ...current,
        quiz: { order, answers: {}, complete: false },
      }));
    }
  };

  const submitLiveQuiz = (finalAnswers: Record<string, number>) => {
    if (!workspaceId || !sessionId) return;
    setSubmitting(true);
    setSessionError(null);
    const payload = items.flatMap((q) => {
      const idx = finalAnswers[q.id];
      const optId = idx !== undefined ? q.optionIds?.[idx] : undefined;
      return optId ? [{ question_id: q.id, option_id: optId }] : [];
    });
    void submitQuizPracticeApi(workspaceId, sessionId, payload)
      .then((res) => {
        const feedbackById = new Map(res.items.map((it) => [it.question_id, it]));
        onUpdate((current) => ({
          ...current,
          isVerified: res.is_verified,
          practiceMode: res.practice_mode,
          items: current.items.map((it) => {
            const fb = feedbackById.get(it.id);
            if (!fb) return it;
            const correctIdx = it.optionIds?.indexOf(fb.correct_option_id);
            const refs = fb.source_refs.map((r) =>
              toStudyCitation(r, current.config.sourceIds[0] ?? ""),
            );
            return {
              ...it,
              answer: fb.explanation,
              correctIndex:
                correctIdx !== undefined && correctIdx >= 0 ? correctIdx : it.correctIndex,
              supportStatus: fb.support_status,
              citation: refs[0] ?? it.citation,
              sourceRefs: refs,
            };
          }),
          quiz: {
            ...progress,
            answers: finalAnswers,
            complete: true,
          },
          lastScore: {
            correct: res.correct_count,
            total: res.total_count,
            completedAt: new Date().toISOString(),
          },
        }));
      })
      .catch((error) => {
        const { code, message } = extractStudyErrorMessage(error);
        if (code === "SOURCE_CHANGED") {
          onUpdate((c) => ({ ...c, stale: true }));
        }
        setSessionError(message);
      })
      .finally(() => setSubmitting(false));
  };

  if (liveBackend && !progress.complete && starting) {
    return (
      <div className="study-scroll">
        <div className="study-content">
          <p className="study-skeleton" role="status">
            Starting quiz session…
          </p>
        </div>
      </div>
    );
  }
  if (liveBackend && !progress.complete && needsDraftConfirm) {
    return (
      <div className="study-scroll">
        <div className="study-content">
          <div className="study-empty">
            <ShieldAlert size={24} />
            <h3>Review required before verified practice</h3>
            <p>
              This quiz contains questions outside formal proof (REVIEW_REQUIRED).
              Confirm to inspect and practice as an unverified draft with citations.
            </p>
            <button
              className="button study-primary"
              onClick={() => initLiveQuiz(true)}
            >
              Open unverified draft
            </button>
          </div>
        </div>
      </div>
    );
  }
  if (liveBackend && sessionError && !progress.complete) {
    return (
      <div className="study-scroll">
        <div className="study-content">
          <p className="study-error" role="alert">
            {sessionError}
          </p>
        </div>
      </div>
    );
  }

  if (progress.complete) {
    const topics = quizTopics(items, progress.answers);
    return (
      <div className="study-scroll">
        <div className="study-content study-results">
          <div className="study-score">
            <span>
              {items.length < set.items.length
                ? "Retry results"
                : "Quiz results"}
            </span>
            <QuizScore
              percent={Math.round(
                (score.correct / Math.max(1, score.total)) * 100,
              )}
            />
            <div>
              <span>
                <Check size={16} /> {score.correct} correct
              </span>
              <span>
                <X size={16} /> {score.total - score.correct} incorrect
              </span>
            </div>
          </div>
          <section
            className="study-topic-results"
            aria-label="Results by topic"
          >
            <h3>Understanding by topic</h3>
            {topics.map((topic) => (
              <div key={topic.topic}>
                <div className="study-metadata">
                  <strong>{topic.topic}</strong>
                  <span>
                    {topic.correct}/{topic.total} correct
                  </span>
                </div>
                <StudyProgress
                  value={topic.correct}
                  max={topic.total}
                  label={topic.topic}
                />
                <span className="study-topic-note">
                  {topic.correct === topic.total
                    ? "Mastered in this attempt"
                    : "Needs more review"}
                </span>
              </div>
            ))}
          </section>
          <div className="study-actions">
            {wrong.length > 0 && !liveBackend && (
              <button
                className="button"
                onClick={() => restart(wrong.map((question) => question.id))}
              >
                <RotateCcw size={16} /> Retry missed questions
              </button>
            )}
            <button
              className="button study-primary"
              onClick={() => onReview(wrong.length ? wrong : items)}
            >
              <Layers size={16} /> Review with flashcards
            </button>
          </div>
          <button
            className="study-text-button"
            onClick={() => restart(set.items.map((i) => i.id))}
          >
            Retake quiz
          </button>
          {wrong.length > 0 && (
            <details className="study-wrong" open>
              <summary>
                Review {wrong.length} missed{" "}
                {wrong.length === 1 ? "question" : "questions"}
              </summary>
              {wrong.map((question) => (
                <article key={question.id}>
                  <strong>{question.question}</strong>
                  <p>
                    Your answer:{" "}
                    {question.options?.[progress.answers[question.id]] ?? "Unanswered"}
                  </p>
                  <p>
                    Answer: {question.options?.[question.correctIndex ?? -1]}
                  </p>
                  <p>{question.answer}</p>
                  <SourceChip
                    citation={question.citation}
                    open={() => onSource(question.citation)}
                  />
                </article>
              ))}
            </details>
          )}
          <details className="study-wrong">
            <summary>All answers &amp; source citations ({items.length})</summary>
            {items.map((question) => (
              <article key={question.id}>
                <strong>{question.question}</strong>
                {question.supportStatus && (
                  <p className="study-topic-note">Status: {question.supportStatus}</p>
                )}
                <p>
                  Answer: {question.options?.[question.correctIndex ?? -1]}
                </p>
                <p>{question.answer}</p>
                <SourceChip
                  citation={question.citation}
                  open={() => onSource(question.citation)}
                />
              </article>
            ))}
          </details>
        </div>
      </div>
    );
  }
  if (!item) return null;
  const answered = Object.keys(progress.answers).length;
  const selectedForCurrent = choice ?? chosen;
  const next = () => {
    if (position + 1 < items.length) {
      setPosition(position + 1);
      setChoice(null);
    } else if (!liveBackend) {
      onUpdate((current) => ({
        ...current,
        quiz: { ...progress, complete: true },
        lastScore: { ...score, completedAt: new Date().toISOString() },
      }));
    }
  };
  return (
    <div className="study-scroll">
      <div className="study-content">
        <div className="study-metadata">
          <strong>
            Question {position + 1} / {items.length}
          </strong>
          <span>{answered} answered</span>
        </div>
        <StudyProgress
          value={answered}
          max={items.length}
          label="Quiz progress"
        />
        <fieldset className="study-question" key={item.id}>
          <legend>{item.question}</legend>
          {item.options?.map((option, index) => (
            <label
              key={index}
              data-shake={
                !liveBackend &&
                choice !== null &&
                chosen === choice &&
                chosen === index &&
                index !== item.correctIndex
              }
              data-result={
                liveBackend || chosen === undefined
                  ? undefined
                  : index === item.correctIndex
                    ? "correct"
                    : chosen === index
                      ? "wrong"
                      : undefined
              }
            >
              <input
                type="radio"
                name="study-answer"
                checked={selectedForCurrent === index}
                disabled={!liveBackend && chosen !== undefined}
                onChange={() => {
                  setChoice(index);
                  if (liveBackend) {
                    onUpdate((current) => ({
                      ...current,
                      quiz: {
                        ...progress,
                        answers: { ...progress.answers, [item.id]: index },
                      },
                    }));
                  }
                }}
              />
              <span>{option}</span>
              {!liveBackend && chosen !== undefined && index === item.correctIndex && (
                <Check size={18} aria-label="Correct answer" />
              )}
              {!liveBackend && chosen === index && index !== item.correctIndex && (
                <X size={18} aria-label="Incorrect answer" />
              )}
            </label>
          ))}
        </fieldset>
        {!liveBackend && chosen !== undefined && (
          <div className="study-explanation" role="status">
            <strong>
              {chosen === item.correctIndex ? "Correct" : "Incorrect"}
            </strong>
            <p>{item.answer}</p>
            <SourceChip
              citation={item.citation}
              open={() => onSource(item.citation)}
            />
          </div>
        )}
        <div className="study-actions study-quiz-next">
          {liveBackend ? (
            <>
              {position > 0 && (
                <button
                  className="button"
                  onClick={() => {
                    setPosition(position - 1);
                    setChoice(null);
                  }}
                >
                  <ArrowLeft size={16} /> Previous
                </button>
              )}
              {position + 1 < items.length ? (
                <button
                  className="button study-primary"
                  disabled={selectedForCurrent === undefined}
                  onClick={next}
                >
                  Next question <ArrowRight size={16} />
                </button>
              ) : (
                <button
                  className="button study-primary"
                  disabled={submitting || answered === 0}
                  onClick={() => submitLiveQuiz(progress.answers)}
                >
                  {submitting ? "Submitting…" : "Submit quiz"}
                </button>
              )}
            </>
          ) : chosen === undefined ? (
            <button
              className="button study-primary"
              disabled={choice === null}
              onClick={() => {
                if (choice === null) return;
                onUpdate((current) => ({
                  ...current,
                  quiz: {
                    ...progress,
                    answers: { ...progress.answers, [item.id]: choice },
                  },
                }));
              }}
            >
              Check answer
            </button>
          ) : (
            <button className="button study-primary" onClick={next}>
              {position + 1 === items.length ? "View results" : "Next question"}{" "}
              <ArrowRight size={16} />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
