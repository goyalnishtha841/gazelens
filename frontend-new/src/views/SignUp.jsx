import { useState } from "react";
import { useAuth } from "../context/AuthContext.jsx";
import AuthLayout, { Field } from "../components/AuthLayout.jsx";
import GoogleSignIn from "../components/GoogleSignIn.jsx";
import { cleanName, passwordChecks } from "../lib/passwordRules.js";

export default function SignUp({ onSwitchToSignin, onBackToHome, onShowPrivacy }) {
  const { signup } = useAuth();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  const name = cleanName(fullName);
  const nameOk = name.length >= 2 && /\p{L}/u.test(name);
  const checks = passwordChecks(password, email);
  const passwordOk = checks.every((c) => c.ok) && password === password.trim();

  async function handleSubmit(e) {
    e.preventDefault();
    if (!nameOk) {
      setError("Please enter your name.");
      return;
    }
    if (!passwordOk) {
      setError("Your password doesn't meet all the requirements yet.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await signup(email, password, name);
    } catch (err) {
      setError(err.message || "Couldn't create your account");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthLayout
      title={<>Create your <span className="font-serif font-normal italic text-accent">account</span></>}
      subtitle="It takes a few seconds. Then a one-minute setup and you're ready."
      onBackToHome={onBackToHome}
      footer={<>Already have an account?{" "}<button type="button" onClick={onSwitchToSignin} className="font-medium text-accent hover:opacity-80">Sign in</button></>}
    >
      {error && (
        <div className="mb-5 rounded-[14px] border border-coral/40 bg-coral/10 px-4 py-3 text-[14px] text-text-primary">{error}</div>
      )}
      <form onSubmit={handleSubmit} className="flex flex-col gap-5">
        <Field label="Your name" type="text" required minLength={2} maxLength={80} readOnly={submitting} value={fullName}
          onChange={(e) => setFullName(e.target.value)} placeholder="Your full name" autoComplete="name" />
        <Field label="Email" type="email" required readOnly={submitting} value={email}
          onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" autoComplete="email" />
        <div className="flex flex-col gap-3">
          <Field label="Password" type="password" required readOnly={submitting} value={password}
            onChange={(e) => setPassword(e.target.value)} placeholder="Create a strong password" autoComplete="new-password"
            aria-describedby="password-rules" />
          <ul id="password-rules" className="grid grid-cols-1 gap-x-4 gap-y-1.5 text-[13px] sm:grid-cols-2" aria-live="polite">
            {checks.map((c) => (
              <li key={c.label} className={`flex items-center gap-2 ${c.ok ? "text-accent" : "text-text-secondary"}`}>
                <span aria-hidden="true" className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border text-[10px] ${c.ok ? "border-accent bg-accent/15" : "border-text-secondary/25"}`}>
                  {c.ok ? "✓" : ""}
                </span>
                <span>{c.label}<span className="sr-only">{c.ok ? " (met)" : " (not met)"}</span></span>
              </li>
            ))}
          </ul>
        </div>
        <button type="submit" disabled={submitting || !nameOk || !passwordOk} className="mt-2 h-12 w-full rounded-full bg-accent text-[16px] font-semibold text-[#050507] transition-shadow hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-60">
          {submitting ? "Creating account…" : "Create account"}
        </button>
        {onShowPrivacy && (
          <p className="-mt-1 text-center text-[13px] text-text-secondary">
            By creating an account you agree to how we handle your data, described in our{" "}
            <button type="button" onClick={onShowPrivacy} className="font-medium text-accent hover:opacity-80">privacy notice</button>.
          </p>
        )}
      </form>
      <GoogleSignIn mode="signup" onError={setError} />
    </AuthLayout>
  );
}
