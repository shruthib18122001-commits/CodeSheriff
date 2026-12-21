import { useState, type FormEvent } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { AccountGate } from "../components/AccountGate";
import {
  errorDetail,
  saveProfile,
  type ExperienceLevel,
  type Goal,
  type Me,
  type TeamSize,
  type UserRole,
} from "../lib/api";
import { logout } from "../lib/auth";
import { setCachedMe, useMe } from "../lib/useMe";

const ROLES: { value: UserRole; label: string }[] = [
  { value: "student", label: "Student" },
  { value: "developer", label: "Developer" },
  { value: "team_lead", label: "Team lead / manager" },
  { value: "maintainer", label: "Open-source maintainer" },
  { value: "other", label: "Other" },
];

const LEVELS: { value: ExperienceLevel; label: string; hint: string }[] = [
  { value: "beginner", label: "Beginner", hint: "Under 1 year" },
  { value: "intermediate", label: "Intermediate", hint: "1–4 years" },
  { value: "senior", label: "Senior", hint: "5+ years" },
];

const LANGUAGES = ["Python", "TypeScript", "JavaScript", "Go", "Java", "C#", "C++", "Rust", "Ruby", "PHP", "Kotlin", "Swift"];

const GOALS: { value: Goal; label: string }[] = [
  { value: "learn_codebase", label: "Learn a new codebase" },
  { value: "onboard_team", label: "Onboard my team" },
  { value: "review_code", label: "Understand and review code" },
  { value: "other", label: "Something else" },
];

const TEAM_SIZES: { value: TeamSize; label: string }[] = [
  { value: "just_me", label: "Just me" },
  { value: "2-10", label: "2–10" },
  { value: "11-50", label: "11–50" },
  { value: "51-200", label: "51–200" },
  { value: "200+", label: "200+" },
];

function Welcome() {
  const { me, error, retry } = useMe();
  return (
    <AccountGate me={me} error={error} retry={retry}>
      {me && (me.profile_completed ? <Navigate to="/dashboard" replace /> : <WelcomeForm me={me} />)}
    </AccountGate>
  );
}

function ChoiceGroup<T extends string>({
  legend,
  options,
  value,
  onChange,
}: {
  legend: string;
  options: { value: T; label: string; hint?: string }[];
  value: T | null;
  onChange: (v: T) => void;
}) {
  return (
    <fieldset className="form-group">
      <legend className="form-label">{legend}</legend>
      <div className="choice-row" role="radiogroup">
        {options.map((o) => (
          <button
            type="button"
            role="radio"
            aria-checked={value === o.value}
            key={o.value}
            className={`choice${value === o.value ? " selected" : ""}`}
            onClick={() => onChange(o.value)}
          >
            {o.label}
            {o.hint && <span className="choice-hint">{o.hint}</span>}
          </button>
        ))}
      </div>
    </fieldset>
  );
}

function WelcomeForm({ me }: { me: Me }) {
  const navigate = useNavigate();
  const [name, setName] = useState(me.name);
  const [role, setRole] = useState<UserRole | null>(me.role);
  const [level, setLevel] = useState<ExperienceLevel | null>(me.experience_level);
  const [languages, setLanguages] = useState<string[]>(me.languages);
  const [otherLanguage, setOtherLanguage] = useState("");
  const [goal, setGoal] = useState<Goal | null>(me.goal);
  const [teamName, setTeamName] = useState(me.team_name ?? "");
  const [teamSize, setTeamSize] = useState<TeamSize | null>(me.team_size);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const custom = otherLanguage
    .split(",")
    .map((l) => l.trim())
    .filter(Boolean);
  const allLanguages = [...languages, ...custom];
  const missing = [
    !name.trim() && "your name",
    !role && "your role",
    !level && "your experience",
    allLanguages.length === 0 && "at least one language",
    !goal && "your goal",
    !teamSize && "your team size",
  ].filter(Boolean) as string[];

  function toggleLanguage(lang: string) {
    setLanguages((ls) => (ls.includes(lang) ? ls.filter((l) => l !== lang) : [...ls, lang]));
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (missing.length || !role || !level || !goal || !teamSize) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const saved = await saveProfile({
        name: name.trim(),
        role,
        experience_level: level,
        languages: allLanguages,
        goal,
        team_name: teamSize === "just_me" ? null : teamName.trim() || null,
        team_size: teamSize,
      });
      setCachedMe(saved);
      navigate("/dashboard", { replace: true });
    } catch (err: unknown) {
      setSubmitError(errorDetail(err, "Couldn't save your answers. Please try again."));
      setSubmitting(false);
    }
  }

  return (
    <div className="welcome">
      <div className="landing-nav welcome-nav">
        <div className="brand">
          Code<span className="brand-mark">Sheriff</span>
        </div>
        <button className="btn btn-outline btn-sm" onClick={logout}>
          Sign out
        </button>
      </div>

      <h1 className="welcome-title">Welcome{me.name ? `, ${me.name.split(" ")[0]}` : ""}</h1>
      <p className="welcome-subtitle">
        A few questions so CodeSheriff can pitch lessons and answers at the right level. Takes under a minute.
      </p>

      <form className="card welcome-card" onSubmit={handleSubmit}>
        <div className="form-group">
          <label className="form-label" htmlFor="welcome-name">
            What should we call you?
          </label>
          <input id="welcome-name" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} />
        </div>

        <ChoiceGroup legend="What's your role?" options={ROLES} value={role} onChange={setRole} />
        <ChoiceGroup legend="How much experience do you have?" options={LEVELS} value={level} onChange={setLevel} />

        <fieldset className="form-group">
          <legend className="form-label">Which languages do you work in?</legend>
          <div className="choice-row">
            {LANGUAGES.map((lang) => (
              <button
                type="button"
                aria-pressed={languages.includes(lang)}
                key={lang}
                className={`choice${languages.includes(lang) ? " selected" : ""}`}
                onClick={() => toggleLanguage(lang)}
              >
                {lang}
              </button>
            ))}
          </div>
          <input
            className="welcome-other"
            placeholder="Others, comma-separated (e.g. Elixir, Dart)"
            value={otherLanguage}
            onChange={(e) => setOtherLanguage(e.target.value)}
          />
        </fieldset>

        <ChoiceGroup legend="What brings you to CodeSheriff?" options={GOALS} value={goal} onChange={setGoal} />
        <ChoiceGroup legend="How big is your team?" options={TEAM_SIZES} value={teamSize} onChange={setTeamSize} />

        {teamSize && teamSize !== "just_me" && (
          <div className="form-group">
            <label className="form-label" htmlFor="welcome-team">
              Team or company name <span className="form-optional">(optional)</span>
            </label>
            <input
              id="welcome-team"
              value={teamName}
              maxLength={100}
              onChange={(e) => setTeamName(e.target.value)}
            />
          </div>
        )}

        {submitError && <p className="error-text">{submitError}</p>}
        <div className="welcome-actions">
          {missing.length > 0 && <span className="form-optional">Still needed: {missing.join(", ")}</span>}
          <button className="btn btn-primary" type="submit" disabled={submitting || missing.length > 0}>
            {submitting ? "Saving…" : "Continue to dashboard"}
          </button>
        </div>
      </form>
    </div>
  );
}

export default Welcome;
