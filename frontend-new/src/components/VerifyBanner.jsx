import { useState } from "react";
import { useAuth } from "../context/AuthContext.jsx";
import { resendVerification } from "../api/auth.js";

/** Shown to signed-in users who haven't clicked the link in the confirmation
 *  email yet. Everything still works; this is the nudge, with a resend. */
export default function VerifyBanner() {
  const { token, user } = useAuth();
  const [state, setState] = useState({ sending: false, message: null, error: false });

  if (!user || user.email_verified !== false) return null;

  async function resend() {
    setState({ sending: true, message: null, error: false });
    try {
      const res = await resendVerification(token);
      setState({ sending: false, message: res.message.charAt(0).toUpperCase() + res.message.slice(1) + ".", error: false });
    } catch (err) {
      setState({ sending: false, message: err.message, error: true });
    }
  }

  return (
    <div className="mx-auto mt-3 max-w-[1280px] px-4 sm:px-6">
      <div role="status" className="flex flex-wrap items-center justify-between gap-3 rounded-[16px] border border-amber/40 bg-amber/10 px-5 py-3 text-[14px] text-text-primary">
        <span>
          {state.message
            ? <span className={state.error ? "text-coral" : ""}>{state.message}</span>
            : <>Please confirm your email: we sent a link to <strong>{user.email}</strong>.</>}
        </span>
        <button type="button" onClick={resend} disabled={state.sending}
          className="rounded-full border border-text-secondary/25 px-4 py-1.5 text-[13px] font-medium hover:border-accent/50 hover:text-accent disabled:opacity-50">
          {state.sending ? "Sending…" : "Send it again"}
        </button>
      </div>
    </div>
  );
}
