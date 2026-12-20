import { useCallback, useEffect, useRef, useState } from "react";
import { connectRepo, deleteRepo, fetchRepoStatus, fetchRepos, joinRepo, leaveRepo, type Repo } from "./api";

const TERMINAL_STATUSES = new Set(["ready", "failed"]);

/**
 * Fetches the current user's repos and keeps any still-indexing repo's
 * status fresh by polling GET /api/repos/:id/status every 3s until it
 * reaches a terminal state (ready/failed).
 */
export function useRepos() {
  const [repos, setRepos] = useState<Repo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const pollTimers = useRef<Record<string, number>>({});

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchRepos();
      setRepos(data);
      setError(null);
    } catch {
      setError("Failed to load repos.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const timers = pollTimers.current;
    return () => {
      Object.values(timers).forEach((id) => window.clearInterval(id));
    };
  }, [load]);

  const pollStatus = useCallback((repoId: string) => {
    if (pollTimers.current[repoId]) return;
    const timer = window.setInterval(async () => {
      try {
        const status = await fetchRepoStatus(repoId);
        setRepos((prev) =>
          prev.map((r) => (r.id === repoId ? { ...r, index_status: status.index_status } : r))
        );
        if (TERMINAL_STATUSES.has(status.index_status)) {
          window.clearInterval(pollTimers.current[repoId]);
          delete pollTimers.current[repoId];
        }
      } catch {
        window.clearInterval(pollTimers.current[repoId]);
        delete pollTimers.current[repoId];
      }
    }, 3000);
    pollTimers.current[repoId] = timer;
  }, []);

  useEffect(() => {
    repos.forEach((r) => {
      if (!TERMINAL_STATUSES.has(r.index_status)) {
        pollStatus(r.id);
      }
    });
  }, [repos, pollStatus]);

  const connect = useCallback(
    async (githubFullName: string) => {
      const repo = await connectRepo(githubFullName, `https://github.com/${githubFullName}`);
      setRepos((prev) => [...prev, repo]);
      pollStatus(repo.id);
      return repo;
    },
    [pollStatus]
  );

  const join = useCallback(
    async (inviteCode: string) => {
      const repo = await joinRepo(inviteCode);
      setRepos((prev) => (prev.some((r) => r.id === repo.id) ? prev : [...prev, repo]));
      pollStatus(repo.id);
      return repo;
    },
    [pollStatus]
  );

  /** Owners delete the repo for everyone; learners just leave it. */
  const remove = useCallback(async (repo: Repo) => {
    if (repo.role === "owner") await deleteRepo(repo.id);
    else await leaveRepo(repo.id);
    setRepos((prev) => prev.filter((r) => r.id !== repo.id));
  }, []);

  return { repos, loading, error, connect, join, remove, reload: load };
}

/**
 * Loads one repo (with the caller's role) and keeps its index status fresh
 * every 3s while it's still indexing. Pages use this for their header,
 * role-dependent controls and "not ready yet" states.
 */
export function useRepoInfo(repoId: string | undefined) {
  const [repo, setRepo] = useState<Repo | null>(null);
  const [notFound, setNotFound] = useState(false);

  const refresh = useCallback(async () => {
    if (!repoId) return;
    try {
      const repos = await fetchRepos();
      const match = repos.find((r) => r.id === repoId) ?? null;
      setRepo(match);
      setNotFound(match === null);
    } catch {
      // transient network hiccup -- keep the last known state
    }
  }, [repoId]);

  useEffect(() => {
    setRepo(null);
    setNotFound(false);
    refresh();
  }, [refresh]);

  const status = repo?.index_status;
  useEffect(() => {
    if (!repoId || !status || TERMINAL_STATUSES.has(status)) return;
    const timer = window.setInterval(async () => {
      try {
        const s = await fetchRepoStatus(repoId);
        setRepo((prev) => (prev ? { ...prev, index_status: s.index_status } : prev));
      } catch {
        // ignore; next tick retries
      }
    }, 3000);
    return () => window.clearInterval(timer);
  }, [repoId, status]);

  return { repo, notFound, refresh, setRepo };
}
