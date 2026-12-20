import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import JoinRepoModal from "../components/JoinRepoModal";
import Sidebar from "../components/Sidebar";
import type { Repo } from "../lib/api";
import { useRepos } from "../lib/useRepo";

function RepoCard({ repo }: { repo: Repo }) {
  const isOwner = repo.role === "owner";
  return (
    <div className="feature-card" style={{ cursor: "default" }}>
      <div className="card-title-row" style={{ marginBottom: 6 }}>
        <h3 style={{ fontFamily: "var(--font-mono)", fontSize: 15, margin: 0 }}>{repo.github_full_name}</h3>
        <span className={`role-badge ${repo.role}`}>{isOwner ? "Mentor" : "Learning"}</span>
      </div>
      <p>
        Status: <span className="status-label">{repo.index_status}</span>
      </p>
      <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
        <Link className="btn btn-primary btn-sm" to={`/repo/${repo.id}/learn`}>
          {isOwner ? "Learning path" : "Continue learning"}
        </Link>
        <Link className="btn btn-outline btn-sm" to={`/repo/${repo.id}/chat`}>
          Ask questions
        </Link>
        {isOwner && (
          <Link className="btn btn-outline btn-sm" to={`/repo/${repo.id}/team`}>
            Team
          </Link>
        )}
      </div>
    </div>
  );
}

function Dashboard() {
  const { repos, loading, join } = useRepos();
  const [showJoin, setShowJoin] = useState(false);
  const navigate = useNavigate();

  const learning = repos.filter((r) => r.role === "learner");
  const owned = repos.filter((r) => r.role === "owner");

  return (
    <div className="app-shell">
      <Sidebar linkTo="learn" />

      <div className="main-panel">
        <div className="main-panel-header">
          <h2>Dashboard</h2>
        </div>
        <div className="main-panel-body">
          {loading ? (
            <p className="chat-loading">Loading…</p>
          ) : repos.length === 0 ? (
            <div className="onboarding-start">
              <div className="feature-card" style={{ cursor: "default" }}>
                <div className="icon" style={{ background: "#43a04722", color: "#43a047" }}>🎓</div>
                <h3>I'm a new hire</h3>
                <p>Got an invite code from your team? Join their repo to get a guided learning path, quizzes and an AI mentor that knows the code.</p>
                <button className="btn btn-primary btn-sm" style={{ marginTop: 16 }} onClick={() => setShowJoin(true)}>
                  Join with invite code
                </button>
              </div>
              <div className="feature-card" style={{ cursor: "default" }}>
                <div className="icon" style={{ background: "#2979ff22", color: "#2979ff" }}>🧭</div>
                <h3>I'm onboarding others</h3>
                <p>Use "+ Connect" in the sidebar to add your team's GitHub repo. CodeSheriff indexes it, builds a curriculum, and lets you invite and track new hires.</p>
              </div>
            </div>
          ) : (
            <>
              {learning.length > 0 && (
                <>
                  <h3 className="dashboard-section">Learning</h3>
                  <div className="dashboard-grid">
                    {learning.map((repo) => (
                      <RepoCard repo={repo} key={repo.id} />
                    ))}
                  </div>
                </>
              )}
              {owned.length > 0 && (
                <>
                  <h3 className="dashboard-section">Your repos</h3>
                  <div className="dashboard-grid">
                    {owned.map((repo) => (
                      <RepoCard repo={repo} key={repo.id} />
                    ))}
                  </div>
                </>
              )}
            </>
          )}
        </div>
      </div>

      {showJoin && (
        <JoinRepoModal
          onClose={() => setShowJoin(false)}
          onJoin={async (code) => {
            const repo = await join(code);
            navigate(`/repo/${repo.id}/learn`);
          }}
        />
      )}
    </div>
  );
}

export default Dashboard;
