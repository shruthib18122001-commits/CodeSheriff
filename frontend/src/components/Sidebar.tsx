import { useEffect, useState, type MouseEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { fetchPlan, PLAN_QUERY_LIMITS, type PlanInfo, type Repo } from "../lib/api";
import { logout } from "../lib/auth";
import { useMe } from "../lib/useMe";
import { useRepos } from "../lib/useRepo";
import ConnectRepoModal from "./ConnectRepoModal";
import JoinRepoModal from "./JoinRepoModal";
import type { RepoTabKey } from "./RepoTabs";

interface Props {
  activeRepoId?: string;
  /** Which page tapping a repo should navigate to. */
  linkTo?: RepoTabKey;
  /** Bump this (e.g. after each answered question) to refetch the query quota. */
  planRefreshSignal?: number;
}

function Sidebar({ activeRepoId, linkTo = "learn", planRefreshSignal }: Props) {
  const { repos, loading, error, connect, join, remove } = useRepos();
  const [plan, setPlan] = useState<PlanInfo | null>(null);
  const [modal, setModal] = useState<"connect" | "join" | null>(null);
  const navigate = useNavigate();
  const { me } = useMe();

  useEffect(() => {
    fetchPlan()
      .then(setPlan)
      .catch(() => setPlan(null));
  }, [planRefreshSignal]);

  async function handleRemove(e: MouseEvent, repo: Repo) {
    e.stopPropagation();
    const message =
      repo.role === "owner"
        ? "Delete this repo, its indexed data, learning path, and every team member's progress?"
        : "Leave this repo? Your lesson progress on it will be removed.";
    if (!window.confirm(message)) return;
    await remove(repo);
    if (activeRepoId === repo.id) navigate("/dashboard");
  }

  // Only owners see the Team tab; send learners to Learn instead.
  function targetFor(repo: Repo): RepoTabKey {
    return linkTo === "team" && repo.role !== "owner" ? "learn" : linkTo;
  }

  const owned = repos.filter((r) => r.role === "owner");
  const joined = repos.filter((r) => r.role !== "owner");

  function renderRepo(repo: Repo) {
    return (
      <div
        key={repo.id}
        className={`repo-item${repo.id === activeRepoId ? " active" : ""}`}
        onClick={() => navigate(`/repo/${repo.id}/${targetFor(repo)}`)}
      >
        <span className="repo-item-name">{repo.github_full_name}</span>
        <div className="repo-item-row">
          <span className={`status-dot ${repo.index_status}`} />
          <span className="status-label">{repo.index_status}</span>
          <button
            className="btn-danger btn-sm"
            style={{ marginLeft: "auto", border: "none", padding: "2px 6px" }}
            onClick={(e) => handleRemove(e, repo)}
            title={repo.role === "owner" ? "Delete repo" : "Leave repo"}
          >
            ✕
          </button>
        </div>
      </div>
    );
  }

  const limit = plan ? PLAN_QUERY_LIMITS[plan.plan] : null;
  const remaining = plan && limit ? Math.max(limit - plan.queries_this_month, 0) : null;

  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <div className="brand" style={{ fontSize: 15 }}>
          Code<span className="brand-mark">Sheriff</span>
        </div>
        <div style={{ display: "flex", gap: 6 }}>
          <button className="btn btn-outline btn-sm" onClick={() => setModal("join")} title="Join with an invite code">
            Join
          </button>
          <button className="btn btn-primary btn-sm" onClick={() => setModal("connect")} title="Connect a GitHub repo">
            + Connect
          </button>
        </div>
      </div>

      <div className="sidebar-repos">
        {loading && <p className="chat-loading">Loading repos…</p>}
        {error && <p className="error-text">{error}</p>}
        {!loading && repos.length === 0 && <p className="chat-loading">No repos connected yet.</p>}

        {owned.length > 0 && joined.length > 0 && <p className="sidebar-section-label">Your repos</p>}
        {owned.map(renderRepo)}
        {joined.length > 0 && <p className="sidebar-section-label">Onboarding</p>}
        {joined.map(renderRepo)}
      </div>

      <div className="sidebar-footer">
        {plan && (
          <>
            <span className={`plan-badge ${plan.plan}`}>{plan.plan}</span>
            {remaining !== null && (
              <p className="queries-remaining">
                {remaining} / {limit} queries left this month
              </p>
            )}
          </>
        )}
        {me?.is_admin && (
          <Link className="btn btn-outline btn-sm" style={{ marginTop: 10, width: "100%" }} to="/ai-health">
            AI health
          </Link>
        )}
        <button className="btn btn-outline btn-sm" style={{ marginTop: 10, width: "100%" }} onClick={logout}>
          Sign out
        </button>
      </div>

      {modal === "connect" && <ConnectRepoModal onClose={() => setModal(null)} onConnect={(name) => connect(name)} />}
      {modal === "join" && (
        <JoinRepoModal
          onClose={() => setModal(null)}
          onJoin={async (code) => {
            const repo = await join(code);
            navigate(`/repo/${repo.id}/learn`);
          }}
        />
      )}
    </aside>
  );
}

export default Sidebar;
