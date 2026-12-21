import { useSearchParams } from "react-router-dom";
import { googleLoginUrl } from "../lib/api";

const LOGIN_ERRORS: Record<string, string> = {
  cancelled: "Sign-in was cancelled.",
  invalid_state: "Your sign-in session expired or was started in another tab. Please try again.",
  unverified_email: "Your Google account's email isn't verified, so we can't sign you in with it.",
  email_in_use: "That email is already linked to a different Google account.",
  not_configured: "Google sign-in isn't set up on the server yet (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET).",
  google_error: "Google sign-in failed. Please try again.",
};

const FEATURES = [
  {
    icon: "🎓",
    color: "#43A047",
    title: "Guided learning paths",
    description:
      "An onboarding curriculum generated from your actual code: modules ordered from fundamentals to core flows, each lesson pointing at the real files to read.",
  },
  {
    icon: "✅",
    color: "#2979FF",
    title: "Quizzes & hands-on exercises",
    description:
      "Every lesson ends with a practical exercise and a quiz grounded in your codebase, so new hires prove they understand it rather than just skimming.",
  },
  {
    icon: "📈",
    color: "#FF6D00",
    title: "Mentor dashboard",
    description:
      "Invite new hires with a code, track lesson progress and quiz scores, and see which topics they struggle with and what they keep asking.",
  },
  {
    icon: "💬",
    color: "#2979FF",
    title: "AI mentor Q&A",
    description:
      "Ask \"where is auth handled?\" or \"how do I run this locally?\" and get grounded answers with clickable file and line citations, informed by your team's own notes.",
  },
  {
    icon: "🗺️",
    color: "#FF6D00",
    title: "Architecture map",
    description:
      "An interactive dependency graph of your codebase's modules, generated automatically from the indexed source.",
  },
  {
    icon: "⚠️",
    color: "#E53935",
    title: "Drift detection",
    description:
      "Flags places where your README or docs claim something the actual code no longer reflects, so onboarding docs stay honest.",
  },
];

const PLANS = [
  {
    name: "Free",
    price: "$0",
    features: ["1 connected repo", "50 queries / month", "Codebase Q&A", "Community support"],
  },
  {
    name: "Pro",
    price: "$19",
    featured: true,
    features: ["5 connected repos", "500 queries / month", "Architecture map", "Drift detection", "Email support"],
  },
  {
    name: "Team",
    price: "$49",
    features: ["Unlimited repos", "2,000 queries / month", "Architecture map", "Drift detection", "Priority support"],
  },
];

function Landing() {
  const [params] = useSearchParams();
  const loginError = params.get("login_error");

  function handleLogin() {
    window.location.href = googleLoginUrl();
  }

  return (
    <div className="landing">
      <div className="landing-nav">
        <div className="brand">
          Code<span className="brand-mark">Sheriff</span>
        </div>
        <button className="btn btn-primary" onClick={handleLogin}>
          Sign in with Google
        </button>
      </div>

      {loginError && (
        <p className="login-error" role="alert">
          {LOGIN_ERRORS[loginError] ?? LOGIN_ERRORS.google_error}
        </p>
      )}

      <section className="hero">
        <h1>Get new engineers productive in days, not months</h1>
        <p>
          Connect your team's GitHub repo and CodeSheriff turns it into a hands-on onboarding program: a
          learning path built from the real code, quizzes and exercises, an AI mentor that answers questions
          with citations, and a dashboard to track every new hire's progress.
        </p>
        <button className="btn btn-primary" onClick={handleLogin}>
          Sign in with Google
        </button>
      </section>

      <section className="feature-grid">
        {FEATURES.map((f) => (
          <button className="feature-card" key={f.title} onClick={handleLogin}>
            <div className="icon" style={{ background: `${f.color}22`, color: f.color }}>
              {f.icon}
            </div>
            <h3>{f.title}</h3>
            <p>{f.description}</p>
          </button>
        ))}
      </section>

      <h2 className="section-title">Pricing</h2>
      <p className="section-subtitle">Start free. Upgrade when you need more repos or queries.</p>

      <div className="pricing-grid">
        {PLANS.map((plan) => (
          <div className={`pricing-card${plan.featured ? " featured" : ""}`} key={plan.name}>
            <h3>{plan.name}</h3>
            <div className="pricing-price">
              {plan.price}
              <span>/mo</span>
            </div>
            <ul>
              {plan.features.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
            <button className={`btn ${plan.featured ? "btn-primary" : "btn-outline"}`} onClick={handleLogin}>
              {plan.name === "Free" ? "Get started" : `Choose ${plan.name}`}
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

export default Landing;
