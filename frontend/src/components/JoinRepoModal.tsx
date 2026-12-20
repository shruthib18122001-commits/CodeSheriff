import { useState } from "react";
import { errorDetail } from "../lib/api";

interface Props {
  onClose: () => void;
  onJoin: (inviteCode: string) => Promise<unknown>;
}

/** New hires paste the invite code their mentor shared from the Team tab. */
function JoinRepoModal({ onClose, onJoin }: Props) {
  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit() {
    if (!code.trim()) return;
    setSubmitting(true);
    setError(null);
    try {
      await onJoin(code.trim());
      onClose();
    } catch (e: unknown) {
      setError(errorDetail(e, "Could not join. Check the code and try again."));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3>Join your team's onboarding</h3>
        <p className="modal-hint">
          Enter the invite code from your mentor. You'll get the repo's learning path, Q&A and architecture map.
          Your lesson progress, quiz scores and the questions you ask on this repo are visible to its owner.
        </p>
        <input
          autoFocus
          placeholder="e.g. 7KQ2M9XP"
          value={code}
          onChange={(e) => setCode(e.target.value.toUpperCase())}
          onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
          style={{ width: "100%", fontFamily: "var(--font-mono)", letterSpacing: "0.1em" }}
        />
        {error && <p className="error-text">{error}</p>}
        <div className="modal-actions">
          <button className="btn btn-outline" onClick={onClose} disabled={submitting}>
            Cancel
          </button>
          <button className="btn btn-primary" onClick={handleSubmit} disabled={submitting || !code.trim()}>
            {submitting ? "Joining…" : "Join"}
          </button>
        </div>
      </div>
    </div>
  );
}

export default JoinRepoModal;
