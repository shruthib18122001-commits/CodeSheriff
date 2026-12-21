import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import Markdown from "../components/Markdown";
import RepoTabs from "../components/RepoTabs";
import Sidebar from "../components/Sidebar";
import {
  errorDetail,
  fetchLearningPath,
  fetchLesson,
  generateLearningPath,
  githubFileUrl,
  setLessonComplete,
  submitQuiz,
  type LearningPathResponse,
  type LessonDetail,
  type LessonSummary,
  type QuizResult,
  type Repo,
} from "../lib/api";
import { useRepoInfo } from "../lib/useRepo";

function allLessons(path: LearningPathResponse["path"]): LessonSummary[] {
  return path ? path.modules.flatMap((m) => m.lessons) : [];
}

function RepoLearn() {
  const { repoId } = useParams<{ repoId: string }>();
  const { repo } = useRepoInfo(repoId);
  const [data, setData] = useState<LearningPathResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showNotes, setShowNotes] = useState(true);
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedId = searchParams.get("lesson");

  const load = useCallback(async () => {
    if (!repoId) return;
    setLoading(true);
    setError(null);
    try {
      setData(await fetchLearningPath(repoId));
    } catch (e) {
      setError(errorDetail(e, "Could not load the learning path."));
    } finally {
      setLoading(false);
    }
  }, [repoId]);

  useEffect(() => {
    load();
  }, [load]);

  // Reload once indexing finishes so "generate" becomes available.
  const repoStatus = repo?.index_status;
  useEffect(() => {
    if (repoStatus === "ready" && data && data.repo_status !== "ready") load();
  }, [repoStatus, data, load]);

  // Lessons are written in the background after the path is generated:
  // refresh until that finishes so the outline shows which are ready.
  const preparing = !!data?.preparing;
  useEffect(() => {
    if (!repoId || !preparing) return;
    const timer = window.setInterval(async () => {
      try {
        setData(await fetchLearningPath(repoId));
      } catch {
        // Transient; the next tick retries.
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [repoId, preparing]);

  const lessons = useMemo(() => allLessons(data?.path ?? null), [data]);

  // Default to the first lesson the learner hasn't finished.
  useEffect(() => {
    if (!selectedId && lessons.length > 0) {
      const next = lessons.find((l) => !l.completed) ?? lessons[0];
      setSearchParams({ lesson: next.id }, { replace: true });
    }
  }, [selectedId, lessons, setSearchParams]);

  async function handleGenerate(force: boolean) {
    if (!repoId) return;
    if (
      force &&
      !window.confirm("Regenerate the learning path? Every team member's lesson progress on this repo will be reset.")
    )
      return;
    setGenerating(true);
    setError(null);
    try {
      const result = await generateLearningPath(repoId, force);
      setData(result);
      setSearchParams({}, { replace: true });
    } catch (e) {
      setError(errorDetail(e, "Could not generate the learning path. Please try again."));
    } finally {
      setGenerating(false);
    }
  }

  function updateLesson(updated: LessonSummary) {
    setData((prev) => {
      if (!prev?.path) return prev;
      const modules = prev.path.modules.map((m) => ({
        ...m,
        lessons: m.lessons.map((l) => (l.id === updated.id ? { ...l, ...updated } : l)),
      }));
      const completed = modules.flatMap((m) => m.lessons).filter((l) => l.completed).length;
      return { ...prev, completed_count: completed, path: { ...prev.path, modules } };
    });
  }

  const pct = data && data.lesson_count > 0 ? Math.round((data.completed_count / data.lesson_count) * 100) : 0;
  const selectedIndex = lessons.findIndex((l) => l.id === selectedId);
  const nextLesson = selectedIndex >= 0 ? lessons[selectedIndex + 1] : undefined;
  const repoReady = (repo?.index_status ?? data?.repo_status) === "ready";

  return (
    <div className="app-shell">
      <Sidebar activeRepoId={repoId} linkTo="learn" />
      <div className="main-panel">
        <div className="main-panel-header">
          <h2>{repo?.github_full_name ?? "Loading…"}</h2>
          <RepoTabs active="learn" role={repo?.role} />
        </div>
        <div className="main-panel-body">
          {error && <p className="error-text">{error}</p>}

          {data?.notes && (
            <div className="card notes-card">
              <div className="card-title-row">
                <h3>📌 From your team</h3>
                <button className="link-button" onClick={() => setShowNotes((v) => !v)}>
                  {showNotes ? "Hide" : "Show"}
                </button>
              </div>
              {showNotes && <Markdown>{data.notes}</Markdown>}
            </div>
          )}

          {loading && !data ? (
            <p className="chat-loading">Loading learning path…</p>
          ) : !repoReady ? (
            <div className="empty-state" style={{ height: "auto", padding: "48px 0" }}>
              <h3>Indexing this repo…</h3>
              <p>The learning path can be created once indexing finishes (status: {repo?.index_status ?? data?.repo_status}).</p>
            </div>
          ) : data?.status === "not_generated" ? (
            <div className="empty-state" style={{ height: "auto", padding: "48px 0" }}>
              <h3>No learning path yet</h3>
              <p style={{ maxWidth: 520 }}>
                CodeSheriff reads the indexed code and builds a step-by-step onboarding curriculum: modules and
                lessons ordered from fundamentals to core flows, each with real files to read, an explanation, a
                hands-on exercise and a short quiz.
                {data.role === "owner" && " Tip: add your team's setup steps and conventions on the Team tab first — they're used to shape the curriculum."}
              </p>
              {data.can_generate && (
                <button className="btn btn-primary" onClick={() => handleGenerate(false)} disabled={generating}>
                  {generating ? "Building curriculum… (up to a minute)" : "Generate learning path"}
                </button>
              )}
            </div>
          ) : data?.path ? (
            <>
              <div className="card learn-overview">
                <div className="card-title-row">
                  <h3>Your onboarding path</h3>
                  {data.can_generate && (
                    <button className="btn btn-outline btn-sm" onClick={() => handleGenerate(true)} disabled={generating}>
                      {generating ? "Regenerating…" : "Regenerate"}
                    </button>
                  )}
                </div>
                {data.path.overview && <p className="learn-overview-text">{data.path.overview}</p>}
                <div className="learn-progress">
                  <div className="progress-bar-track" style={{ flex: 1, margin: 0 }}>
                    <div className="progress-bar-fill" style={{ width: `${pct}%` }} />
                  </div>
                  <span>
                    {data.completed_count} / {data.lesson_count} lessons · {pct}%
                  </span>
                </div>
                {data.prepared_count < data.lesson_count && (
                  <p className="learn-prep-status">
                    {data.preparing ? (
                      <>
                        <span className="spinner spinner-sm" />
                        Writing lessons in the background: {data.prepared_count} of {data.lesson_count} ready. You can
                        start with the first one now.
                      </>
                    ) : (
                      <>
                        {data.lesson_count - data.prepared_count} lesson
                        {data.lesson_count - data.prepared_count === 1 ? " isn't" : "s aren't"} written yet. They'll
                        be written when opened.
                      </>
                    )}
                  </p>
                )}
              </div>

              <div className="learn-layout">
                <nav className="learn-outline">
                  {data.path.modules.map((m, mi) => (
                    <div className="learn-module" key={m.id}>
                      <div className="learn-module-title">
                        {mi + 1}. {m.title}
                      </div>
                      {m.summary && <p className="learn-module-summary">{m.summary}</p>}
                      {m.lessons.map((l) => (
                        <button
                          key={l.id}
                          className={`learn-lesson-link${l.id === selectedId ? " active" : ""}`}
                          onClick={() => setSearchParams({ lesson: l.id })}
                        >
                          <span className={`lesson-check${l.completed ? " done" : ""}`}>{l.completed ? "✓" : ""}</span>
                          <span className="learn-lesson-title">{l.title}</span>
                          {!l.prepared && data.preparing ? (
                            <span className="lesson-pending" title="Being written in the background">
                              writing…
                            </span>
                          ) : l.quiz_total ? (
                            <span className="lesson-score">
                              {l.quiz_score}/{l.quiz_total}
                            </span>
                          ) : null}
                        </button>
                      ))}
                    </div>
                  ))}
                </nav>

                <section className="learn-lesson">
                  {repoId && selectedId && repo && (
                    <LessonView
                      key={selectedId}
                      repo={repo}
                      lessonId={selectedId}
                      onLessonUpdate={updateLesson}
                      onNext={nextLesson ? () => setSearchParams({ lesson: nextLesson.id }) : undefined}
                    />
                  )}
                </section>
              </div>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}

interface LessonViewProps {
  repo: Repo;
  lessonId: string;
  onLessonUpdate: (lesson: LessonSummary) => void;
  onNext?: () => void;
}

function LessonView({ repo, lessonId, onLessonUpdate, onNext }: LessonViewProps) {
  const navigate = useNavigate();
  const [detail, setDetail] = useState<LessonDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [answers, setAnswers] = useState<(number | null)[]>([]);
  const [result, setResult] = useState<QuizResult | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [savingProgress, setSavingProgress] = useState(false);

  const retryTimer = useRef<number | undefined>(undefined);

  const load = useCallback(async () => {
    window.clearTimeout(retryTimer.current);
    setLoading(true);
    setError(null);
    try {
      const d = await fetchLesson(repo.id, lessonId);
      setDetail(d);
      setAnswers(d.quiz.map(() => null));
      setLoading(false);
    } catch (e) {
      // 409 = it's being written right now (by the background job or another
      // open): keep showing the spinner and check again shortly.
      if ((e as { response?: { status?: number } })?.response?.status === 409) {
        retryTimer.current = window.setTimeout(load, 5000);
        return;
      }
      setError(errorDetail(e, "Could not load this lesson."));
      setLoading(false);
    }
  }, [repo.id, lessonId]);

  useEffect(() => {
    load();
    return () => window.clearTimeout(retryTimer.current);
  }, [load]);

  async function handleSubmitQuiz() {
    setSubmitting(true);
    setError(null);
    try {
      const r = await submitQuiz(repo.id, lessonId, answers);
      setResult(r);
      if (detail) {
        const updated = { ...detail.lesson, completed: r.completed, quiz_score: r.best_score, quiz_total: r.total };
        setDetail({ ...detail, lesson: updated });
        onLessonUpdate(updated);
      }
    } catch (e) {
      setError(errorDetail(e, "Could not submit the quiz."));
    } finally {
      setSubmitting(false);
    }
  }

  async function toggleComplete() {
    if (!detail) return;
    setSavingProgress(true);
    try {
      const updated = await setLessonComplete(repo.id, lessonId, !detail.lesson.completed);
      setDetail({ ...detail, lesson: updated });
      onLessonUpdate(updated);
    } catch (e) {
      setError(errorDetail(e, "Could not save progress."));
    } finally {
      setSavingProgress(false);
    }
  }

  function askAboutLesson() {
    if (!detail) return;
    const q = `I'm working through the lesson "${detail.lesson.title}". Can you explain it in more depth, starting from ${
      detail.lesson.key_files[0] ?? "the most relevant file"
    }?`;
    navigate(`/repo/${repo.id}/chat?q=${encodeURIComponent(q)}`);
  }

  if (loading) {
    return (
      <div className="lesson-loading">
        <span className="spinner" />
        <p className="chat-loading">Preparing this lesson from the code… the first open can take up to a minute.</p>
      </div>
    );
  }
  if (error && !detail) {
    return (
      <div>
        <p className="error-text">{error}</p>
        <button className="btn btn-outline btn-sm" onClick={load}>
          Try again
        </button>
      </div>
    );
  }
  if (!detail) return null;

  const { lesson } = detail;
  const allAnswered = answers.length > 0 && answers.every((a) => a !== null);

  return (
    <article className="lesson">
      <p className="lesson-module">{detail.module_title}</p>
      <h2 className="lesson-title">{lesson.title}</h2>
      {lesson.summary && <p className="lesson-summary">{lesson.summary}</p>}

      {lesson.objectives.length > 0 && (
        <div className="card">
          <h4>By the end of this lesson you can</h4>
          <ul className="lesson-list">
            {lesson.objectives.map((o, i) => (
              <li key={i}>{o}</li>
            ))}
          </ul>
        </div>
      )}

      {lesson.key_files.length > 0 && (
        <div className="lesson-files">
          <span className="lesson-files-label">Read these files:</span>
          {lesson.key_files.map((f) => (
            <a className="source-chip" key={f} href={githubFileUrl(repo, f)} target="_blank" rel="noreferrer noopener">
              {f}
            </a>
          ))}
        </div>
      )}

      <Markdown>{detail.explanation}</Markdown>

      {detail.key_points.length > 0 && (
        <div className="card">
          <h4>Key takeaways</h4>
          <ul className="lesson-list">
            {detail.key_points.map((k, i) => (
              <li key={i}>{k}</li>
            ))}
          </ul>
        </div>
      )}

      {lesson.exercise && (
        <div className="card exercise-card">
          <h4>🛠 Hands-on exercise</h4>
          <Markdown>{lesson.exercise}</Markdown>
        </div>
      )}

      {detail.quiz.length > 0 && (
        <div className="card quiz-card">
          <div className="card-title-row">
            <h4>Check your understanding</h4>
            {lesson.quiz_total ? (
              <span className="lesson-score">
                Best: {lesson.quiz_score}/{lesson.quiz_total}
              </span>
            ) : null}
          </div>
          {detail.quiz.map((q, qi) => {
            const r = result?.results[qi];
            return (
              <div className="quiz-question" key={qi}>
                <p className="quiz-prompt">
                  {qi + 1}. {q.question}
                </p>
                {q.options.map((opt, oi) => {
                  let cls = "quiz-option";
                  if (r) {
                    if (oi === r.answer_index) cls += " correct";
                    else if (oi === r.selected_index) cls += " incorrect";
                  } else if (answers[qi] === oi) cls += " selected";
                  return (
                    <label className={cls} key={oi}>
                      <input
                        type="radio"
                        name={`q-${qi}`}
                        checked={answers[qi] === oi}
                        disabled={!!result}
                        onChange={() => setAnswers((prev) => prev.map((a, i) => (i === qi ? oi : a)))}
                      />
                      <span>{opt}</span>
                    </label>
                  );
                })}
                {r && r.explanation && <p className="quiz-explanation">{r.explanation}</p>}
              </div>
            );
          })}
          {result ? (
            <div className="quiz-result">
              <strong className={result.passed ? "quiz-pass" : "quiz-fail"}>
                {result.score} / {result.total} — {result.passed ? "Passed, lesson complete!" : "Not quite. Review the explanations and try again."}
              </strong>
              <button
                className="btn btn-outline btn-sm"
                onClick={() => {
                  setResult(null);
                  setAnswers(detail.quiz.map(() => null));
                }}
              >
                Retake quiz
              </button>
            </div>
          ) : (
            <button className="btn btn-primary btn-sm" onClick={handleSubmitQuiz} disabled={!allAnswered || submitting}>
              {submitting ? "Checking…" : "Submit answers"}
            </button>
          )}
        </div>
      )}

      {error && <p className="error-text">{error}</p>}

      <div className="lesson-actions">
        <button
          className={`btn btn-sm ${lesson.completed ? "btn-outline" : "btn-primary"}`}
          onClick={toggleComplete}
          disabled={savingProgress}
        >
          {lesson.completed ? "✓ Completed (undo)" : "Mark lesson complete"}
        </button>
        <button className="btn btn-outline btn-sm" onClick={askAboutLesson}>
          Ask a question about this lesson
        </button>
        {onNext && (
          <button className="btn btn-outline btn-sm" style={{ marginLeft: "auto" }} onClick={onNext}>
            Next lesson →
          </button>
        )}
      </div>

      {detail.sources.length > 0 && (
        <details className="lesson-sources">
          <summary>Code this lesson is based on ({detail.sources.length} excerpts)</summary>
          <div className="chat-sources">
            {detail.sources.map((s, i) => (
              <a
                className="source-chip"
                key={i}
                href={githubFileUrl(repo, s.file_path, s.start_line, s.end_line)}
                target="_blank"
                rel="noreferrer noopener"
              >
                {s.file_path}:{s.start_line}-{s.end_line}
                {s.symbol_name ? ` (${s.symbol_name})` : ""}
              </a>
            ))}
          </div>
        </details>
      )}
    </article>
  );
}

export default RepoLearn;
