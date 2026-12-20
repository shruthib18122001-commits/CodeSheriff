import { Link, useParams } from "react-router-dom";
import type { RepoRole } from "../lib/api";

export type RepoTabKey = "learn" | "chat" | "architecture" | "community" | "team";

const TABS: { key: RepoTabKey; label: string; ownerOnly?: boolean }[] = [
  { key: "learn", label: "Learn" },
  { key: "chat", label: "Ask" },
  { key: "architecture", label: "Architecture" },
  { key: "community", label: "Community" },
  { key: "team", label: "Team", ownerOnly: true },
];

interface Props {
  active: RepoTabKey;
  /** Caller's role on this repo; the Team tab is only shown to owners. */
  role?: RepoRole;
}

/** Lets a user switch between a repo's Learn / Ask / Architecture / Community / Team pages. */
function RepoTabs({ active, role }: Props) {
  const { repoId } = useParams<{ repoId: string }>();

  return (
    <div className="repo-tabs">
      {TABS.filter((t) => !t.ownerOnly || role === "owner").map((t) => (
        <Link
          key={t.key}
          to={`/repo/${repoId}/${t.key}`}
          className={`repo-tab${t.key === active ? " active" : ""}`}
        >
          {t.label}
        </Link>
      ))}
    </div>
  );
}

export default RepoTabs;
