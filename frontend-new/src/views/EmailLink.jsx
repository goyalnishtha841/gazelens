import { useEffect, useRef, useState } from "react";
import { useAuth } from "../context/AuthContext.jsx";
import { resetPassword, verifyEmail } from "../api/auth.js";
import AuthLayout, { Field } from "../components/AuthLayout.jsx";
import { passwordChecks, passwordOk } from "../lib/passwordRules.js";

const btn = "h-12 w-full rounded-full bg-accent text-[16px] font-semibold text-[#050507] transition-shadow hover:brightness-110 disabled:opacity-60";

/**
 * Where links in our emails land: /?verify=<token> or /?reset=<token>
 * (backend/api/mailer.py builds them). Works signed in or out, in any
 * browser, since people often open email on another device.
 */
export default function EmailLink({ kind, token, onDone }) {
  return kind === "verify"
    ? <VerifyEmail token={token} onDone={onDone} />
    : <ResetPassword token={token} onDone={onDone} />;
}

function VerifyEmail({ token, onDone }) {
  const { user, updateUser } = useAuth();
  const [state, setState] = useState({ status: "working" });
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;     // StrictMode runs effects twice; the token works once
    started.current = true;
    verifyEmail(token)
      .then((u) => {
        if (user && user.id === u.id) updateUser(u);
        setState({ status: "done" });
      })
      .catch((err) => setState({ status: "error", message: err.message }));
  }, [token, user, updateUser]);

  return (
    <AuthLayout
      title={state.status === "error"
        ? <>Link <span className="font-serif font-normal italic text-accent">expired</span></>
        : <>Email <span className="font-serif font-normal italic text-accent">confirmed</span></>}
      subtitle={state.status === "working" ? "Checking your link…" : null}
    >
      {state.status === "done" && (
        <p role="status" className="text-[16px] leading-relaxed text-text-primary">Thanks, your email address is confirmed.</p>
      )}
      {state.status === "error" && (
        <p role="alert" className="text-[16px] leading-relaxed text-text-primary">
          {state.message || "This link doesn't work any more."} You can send a new one from the banner after signing in.
        </p>
      )}
      {state.status !== "working" && (
        <button type="button" onClick={onDone} className={`mt-8 ${btn}`}>Continue to GazeLens</button>
      )}
    </AuthLayout>
  );
}

function ResetPassword({ token, onDone }) {
  const { replaceSession } = useAuth();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  // The email isn't known here; the server also refuses a password that
  // contains the account's email name.
  const checks = passwordChecks(password, "").slice(0, 5);
  const ready = passwordOk(password, "") && password === confirm;

  async function handleSubmit(e) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const result = await resetPassword(token, password);
      replaceSession(result.access_token, result.user);
      onDone();
    } catch (err) {
      setError(err.message || "Couldn't reset your password.");
      setSubmitting(false);
    }
  }

  return (
    <AuthLayout
      title={<>Choose a new <span className="font-serif font-normal italic text-accent">password</span></>}
      subtitle="You'll be signed in, and signed out on every other device."
    >
      {error && (
        <div role="alert" className="mb-5 rounded-[14px] border border-coral/40 bg-coral/10 px-4 py-3 text-[14px] text-text-primary">{error}</div>
      )}
      <form onSubmit={handleSubmit} className="flex flex-col gap-5">
        <Field label="New password" type="password" required autoComplete="new-password" readOnly={submitting}
          value={password} onChange={(e) => setPassword(e.target.value)} />
        {password && (
          <ul className="grid grid-cols-1 gap-1.5 text-[13px] sm:grid-cols-2">
            {checks.map((c) => (
              <li key={c.label} className={c.ok ? "text-accent" : "text-text-secondary"}>{c.ok ? "✓" : "·"} {c.label}</li>
            ))}
          </ul>
        )}
        <Field label="Confirm new password" type="password" required autoComplete="new-password" readOnly={submitting}
          value={confirm} onChange={(e) => setConfirm(e.target.value)} />
        {confirm && password !== confirm && <p className="text-[13px] text-coral">The two passwords don't match.</p>}
        <button type="submit" disabled={submitting || !ready} className={`mt-2 ${btn}`}>
          {submitting ? "Saving…" : "Set new password"}
        </button>
      </form>
    </AuthLayout>
  );
}
