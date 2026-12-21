import type { ReactNode } from "react";
import { errorDetail, type Me } from "../lib/api";
import { logout } from "../lib/auth";

interface Props {
  me: Me | null;
  error: unknown;
  retry: () => void;
  children: ReactNode;
}

/** Spinner while /me loads, sign-out on an expired token, retry on other errors. */
export function AccountGate({ me, error, retry, children }: Props) {
  if (error) {
    const status = (error as { response?: { status?: number } })?.response?.status;
    if (status === 401) {
      logout();
      return null;
    }
    return (
      <div className="empty-state" style={{ height: "100vh" }}>
        <p>{errorDetail(error, "Couldn't load your account. Is the backend running?")}</p>
        <button className="btn btn-outline" onClick={retry}>
          Try again
        </button>
      </div>
    );
  }
  if (!me) {
    return (
      <div className="empty-state" style={{ height: "100vh" }}>
        <span className="spinner" />
      </div>
    );
  }
  return <>{children}</>;
}
