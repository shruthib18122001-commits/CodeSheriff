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
import { isLoggedIn } from "./lib/auth";

function Protected({ children }: { children: JSX.Element }) {
  return isLoggedIn() ? children : <Navigate to="/" replace />;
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
