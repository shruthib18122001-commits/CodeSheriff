import { useEffect, useState } from "react";
import { fetchMe, type Me } from "./api";

// One /me request per page load, shared by every route guard. Cleared on
// logout by the full page reload in lib/auth.ts::logout.
let cached: Me | null = null;
let inflight: Promise<Me> | null = null;

function loadMe(): Promise<Me> {
  if (cached) return Promise.resolve(cached);
  inflight ??= fetchMe()
    .then((me) => (cached = me))
    .finally(() => (inflight = null));
  return inflight;
}

/** Call after saving the profile so guards see the new state immediately. */
export function setCachedMe(me: Me): void {
  cached = me;
}

export function useMe(): { me: Me | null; error: unknown; retry: () => void } {
  const [me, setMe] = useState<Me | null>(cached);
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (cached) return;
    let alive = true;
    loadMe()
      .then((m) => alive && setMe(m))
      .catch((e) => alive && setError(e));
    return () => {
      alive = false;
    };
  }, [attempt]);

  return {
    me,
    error,
    retry: () => {
      setError(null);
      setAttempt((n) => n + 1);
    },
  };
}
