import { useState } from "react";
import { forgotPassword } from "../api/auth.js";
import AuthLayout, { Field } from "../components/AuthLayout.jsx";

/** "Forgot password?" -- asks for the email and sends a reset link. The answer
 *  is the same whether or not an account exists (the server's rule too). */
export default function ForgotPassword({ onBackToSignin, onBackToHome }) {
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [sent, setSent] = useState(null);
  const [error, setError] = useState(null);

  async function handleSubmit(e) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const res = await forgotPassword(email.trim());
      setSent(res.message);
    } catch (err) {
      setError(err.message || "Couldn't send the email. Try again.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthLayout
      title={<>Forgot your <span className="font-serif font-normal italic text-accent">password?</span></>}
      subtitle="Enter your email and we'll send you a link to choose a new one."
      onBackToHome={onBackToHome}
      footer={<>Remembered it?{" "}<button type="button" onClick={onBackToSignin} className="font-medium text-accent hover:opacity-80">Back to sign in</button></>}
    >
      {sent ? (
        <div role="status" className="rounded-[14px] border border-accent/40 bg-accent/10 px-4 py-4 text-[15px] leading-relaxed text-text-primary">
          {sent} The link works for one hour.
        </div>
      ) : (
        <>
          {error && (
            <div role="alert" className="mb-5 rounded-[14px] border border-coral/40 bg-coral/10 px-4 py-3 text-[14px] text-text-primary">{error}</div>
          )}
          <form onSubmit={handleSubmit} className="flex flex-col gap-5">
            <Field label="Email" type="email" required readOnly={submitting} value={email}
              onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" autoComplete="email" />
            <button type="submit" disabled={submitting || !email.trim()} className="mt-2 h-12 w-full rounded-full bg-accent text-[16px] font-semibold text-[#050507] transition-shadow hover:brightness-110 disabled:opacity-60">
              {submitting ? "Sending…" : "Send reset link"}
            </button>
          </form>
        </>
      )}
    </AuthLayout>
  );
}
