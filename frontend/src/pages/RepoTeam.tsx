import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import RepoTabs from "../components/RepoTabs";
import Sidebar from "../components/Sidebar";
import {
  disableInvite,
  errorDetail,
  fetchTeam,
  reindexRepo,
  rotateInvite,
  saveOnboardingNotes,
  type TeamInfo,
} from "../lib/api";
import { useRepoInfo } from "../lib/useRepo";

function timeAgo(iso: string | null): string {
  if (!iso) return "—";
  // Backend timestamps are naive UTC.
  const then = new Date(iso.endsWith("Z") ? iso : `${iso}Z`).getTime();
  const mins = Math.round((Date.now() - then) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

const NOTES_PLACEHOLDER = `## Getting set up
- Clone the repo and run \`make dev\`
- Ask #platform-help on Slack for staging access

## Conventions
- Every PR needs a test and one reviewer from the owning team
- We use feature flags for anything user-facing

## Who to ask
- Billing: @alex · Infra: @sam`;

/** Mentor view: invite new hires, write onboarding notes, and track each hire's progress. */
function RepoTeam() {
  const { repoId } = useParams<{ repoId: string }>();
  const { repo, setRepo } = useRepoInfo(repoId);
  const [team, setTeam] = useState<TeamInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notes, setNotes] = useState("");
  const [notesSaved, setNotesSaved] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    if (!repoId) return;
    try {
      const t = await fetchTeam(repoId);
      setTeam(t);
      setNotes(t.notes ?? "");
      setNotesSaved(true);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Could not load team info."));
    }
  }, [repoId]);

  useEffect(() => {
    load();
  }, [load]);

  async function run(label: string, fn: () => Promise<void>) {
    setBusy(label);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(errorDetail(e, "Something went wrong. Please try again."));
    } finally {
      setBusy(null);
    }
  }

  const handleRotate = () =>
    run("invite", async () => {
      if (team?.invite_code && !window.confirm("Replace the current invite code? The old code will stop working (people who already joined keep access)."))
        return;
      const code = await rotateInvite(repoId!);
      setTeam((t) => (t ? { ...t, invite_code: code } : t));
    });

  const handleDisable = () =>
    run("invite", async () => {
      await disableInvite(repoId!);
      setTeam((t) => (t ? { ...t, invite_code: null } : t));
    });

  const handleSaveNotes = () =>
    run("notes", async () => {
      const saved = await saveOnboardingNotes(repoId!, notes);
      setNotes(saved ?? "");
      setNotesSaved(true);
    });

  const handleReindex = () =>
    run("reindex", async () => {
      if (!window.confirm("Re-index this repo from the latest commit? Q&A is unavailable until it finishes.")) return;
      const updated = await reindexRepo(repoId!);
      setRepo(updated);
    });

  async function copyCode() {
    if (!team?.invite_code) return;
    await navigator.clipboard.writeText(team.invite_code);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }

  const status = repo?.index_status ?? team?.repo_status;
  const indexing = status !== undefined && status !== "ready" && status !== "failed";
  const struggling = (team?.lesson_stats ?? [])
    .filter((s) => s.average_score_pct !== null)
    .sort((a, b) => (a.average_score_pct ?? 0) - (b.average_score_pct ?? 0))
    .slice(0, 5);

  return (
    <div className="app-shell">
      <Sidebar activeRepoId={repoId} linkTo="team" />
      <div className="main-panel">
        <div className="main-panel-header">
          <h2>{repo?.github_full_name ?? "Loading…"}</h2>
          <RepoTabs active="team" role={repo?.role ?? "owner"} />
        </div>
        <div className="main-panel-body">
          {error && <p className="error-text">{error}</p>}
          {!team && !error && <p className="chat-loading">Loading…</p>}

          {team && (
            <div className="team-grid">
              <div className="card">
                <h3>Invite new hires</h3>
                <p className="card-hint">
                  New hires sign in with GitHub, click <strong>Join</strong> in the sidebar and enter this code. They get
                  the learning path, Q&A, architecture map and community — without needing their own repo slot.
                </p>
                {team.invite_code ? (
                  <>
                    <div className="invite-code-row">
                      <code className="invite-code">{team.invite_code}</code>
                      <button className="btn btn-outline btn-sm" onClick={copyCode}>
                        {copied ? "Copied!" : "Copy"}
                      </button>
                    </div>
                    <div className="card-actions">
                      <button className="btn btn-outline btn-sm" onClick={handleRotate} disabled={busy === "invite"}>
                        New code
                      </button>
                      <button className="btn btn-outline btn-sm" onClick={handleDisable} disabled={busy === "invite"}>
                        Disable invites
                      </button>
                    </div>
                  </>
                ) : (
                  <button className="btn btn-primary btn-sm" onClick={handleRotate} disabled={busy === "invite"}>
                    Create invite code
                  </button>
                )}
              </div>

              <div className="card">
                <h3>Curriculum & index</h3>
                <p className="card-hint">
                  Repo status: <span className="status-label">{status}</span>
                  {indexing && " — indexing…"}
                </p>
                <p className="card-hint">
                  {team.has_path ? (
                    <>
                      Learning path: <strong>{team.lesson_count} lessons</strong>.{" "}
                      <Link to={`/repo/${repoId}/learn`}>Open it</Link> to review or regenerate.
                    </>
                  ) : (
                    <>
                      No learning path yet. <Link to={`/repo/${repoId}/learn`}>Generate one</Link> once indexing is done.
                    </>
                  )}
                </p>
                <div className="card-actions">
                  <button className="btn btn-outline btn-sm" onClick={handleReindex} disabled={indexing || busy === "reindex"}>
                    {indexing ? "Indexing…" : "Re-index from latest commit"}
                  </button>
                </div>
              </div>

              <div className="card team-wide">
                <div className="card-title-row">
                  <h3>Team onboarding notes</h3>
                  <button className="btn btn-primary btn-sm" onClick={handleSaveNotes} disabled={notesSaved || busy === "notes"}>
                    {busy === "notes" ? "Saving…" : notesSaved ? "Saved" : "Save notes"}
                  </button>
                </div>
                <p className="card-hint">
                  The things that aren't in the code: setup steps, conventions, review process, who owns what. Shown at the
                  top of the Learn tab, and used by the AI when it answers questions and builds lessons. Markdown supported.
                </p>
                <textarea
                  className="notes-editor"
                  rows={10}
                  value={notes}
                  placeholder={NOTES_PLACEHOLDER}
                  maxLength={8000}
                  onChange={(e) => {
                    setNotes(e.target.value);
                    setNotesSaved(false);
                  }}
                />
              </div>

              <div className="card team-wide">
                <h3>New hire progress</h3>
                {team.members.length === 0 ? (
                  <p className="card-hint">Nobody has joined yet. Share the invite code above with your new hires.</p>
                ) : (
                  <table className="team-table">
                    <thead>
                      <tr>
                        <th>Member</th>
                        <th>Lessons</th>
                        <th>Quiz score</th>
                        <th>Questions asked</th>
                        <th>Last active</th>
                      </tr>
                    </thead>
                    <tbody>
                      {team.members.map((m) => {
                        const pct = m.lesson_count ? Math.round((m.completed_count / m.lesson_count) * 100) : 0;
                        return (
                          <tr key={m.user_id}>
                            <td>
                              <div className="team-member">
                                {m.avatar_url && <img src={m.avatar_url} alt="" className="community-avatar" />}
                                <span>{m.username}</span>
                              </div>
                            </td>
                            <td>
                              <div className="team-progress">
                                <div className="progress-bar-track" style={{ margin: 0, flex: 1 }}>
                                  <div className="progress-bar-fill" style={{ width: `${pct}%` }} />
                                </div>
                                <span>
                                  {m.completed_count}/{m.lesson_count}
                                </span>
                              </div>
                            </td>
                            <td>{m.quiz_total ? `${Math.round((100 * m.quiz_score) / m.quiz_total)}%` : "—"}</td>
                            <td>{m.questions_asked}</td>
                            <td>{timeAgo(m.last_active)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                )}
              </div>

              <div className="card">
                <h3>Where hires struggle</h3>
                <p className="card-hint">Lessons with the lowest average quiz scores: good candidates for a pairing session or better docs.</p>
                {struggling.length === 0 ? (
                  <p className="card-hint">No quiz attempts yet.</p>
                ) : (
                  <ul className="stat-list">
                    {struggling.map((s) => (
                      <li key={s.lesson_id}>
                        <span>{s.title}</span>
                        <span className={`stat-score${(s.average_score_pct ?? 0) < 70 ? " low" : ""}`}>
                          {s.average_score_pct}% · {s.attempts} attempt{s.attempts === 1 ? "" : "s"}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="card">
                <h3>What new hires are asking</h3>
                <p className="card-hint">Recent questions from your team. Repeated themes usually point to missing docs.</p>
                {team.recent_questions.length === 0 ? (
                  <p className="card-hint">No questions yet.</p>
                ) : (
                  <ul className="stat-list">
                    {team.recent_questions.map((q, i) => (
                      <li key={i} className="question-item">
                        <span>{q.question}</span>
                        <span className="question-meta">
                          {q.username} · {timeAgo(q.created_at)}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default RepoTeam;
