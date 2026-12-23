import type { JSX } from "react";
import { Navigate, Route, Routes, useParams } from "react-router-dom";
import Landing from "./pages/Landing";
import Callback from "./pages/Callback";
import Dashboard from "./pages/Dashboard";
import RepoChat from "./pages/RepoChat";
import RepoArchitecture from "./pages/RepoArchitecture";
import RepoCommunity from "./pages/RepoCommunity";
import RepoLearn from "./pages/RepoLearn";
import RepoTeam from "./pages/RepoTeam";
import Welcome from "./pages/Welcome";
import AiHealth from "./pages/AiHealth";
import { isLoggedIn } from "./lib/auth";
import { useMe } from "./lib/useMe";
import { AccountGate } from "./components/AccountGate";

/** Signed in and onboarding form done; otherwise send them where they belong. */
function Protected({ children }: { children: JSX.Element }) {
  if (!isLoggedIn()) return <Navigate to="/" replace />;
  return <ProfileGate>{children}</ProfileGate>;
}

function ProfileGate({ children }: { children: JSX.Element }) {
  const { me, error, retry } = useMe();
  return (
    <AccountGate me={me} error={error} retry={retry}>
      {me && !me.profile_completed ? <Navigate to="/welcome" replace /> : children}
    </AccountGate>
  );
}

function RepoIndexRedirect() {
  const { repoId } = useParams<{ repoId: string }>();
  return <Navigate to={`/repo/${repoId}/learn`} replace />;
}

function App() {
  return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route path="/callback" element={<Callback />} />
      <Route path="/welcome" element={isLoggedIn() ? <Welcome /> : <Navigate to="/" replace />} />
      <Route
        path="/dashboard"
        element={
          <Protected>
            <Dashboard />
          </Protected>
        }
      />
      <Route
        path="/repo/:repoId/learn"
        element={
          <Protected>
            <RepoLearn />
          </Protected>
        }
      />
      <Route
        path="/repo/:repoId/team"
        element={
          <Protected>
            <RepoTeam />
          </Protected>
        }
      />
      <Route
        path="/ai-health"
        element={
          <Protected>
            <AiHealth />
          </Protected>
        }
      />
      <Route path="/repo/:repoId" element={<RepoIndexRedirect />} />
      <Route
        path="/repo/:repoId/chat"
        element={
          <Protected>
            <RepoChat />
          </Protected>
        }
      />
      <Route
        path="/repo/:repoId/architecture"
        element={
          <Protected>
            <RepoArchitecture />
          </Protected>
        }
      />
      <Route
        path="/repo/:repoId/community"
        element={
          <Protected>
            <RepoCommunity />
          </Protected>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export default App;
