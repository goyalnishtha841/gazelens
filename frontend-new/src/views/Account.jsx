import { useState } from "react";
import { useAuth } from "../context/AuthContext.jsx";
import { updateProfile, changePassword, deleteAccount } from "../api/auth.js";
import { Field } from "../components/AuthLayout.jsx";
import { PageHeader, PageShell } from "../components/AppPage.jsx";
import { cleanName, nameOk, passwordChecks, passwordOk } from "../lib/passwordRules.js";

const panel = "rounded-[22px] border border-border bg-surface/60 p-6 backdrop-blur sm:p-7";
const btn = "h-11 rounded-full bg-accent px-6 text-[15px] font-semibold text-[#050507] transition-shadow hover:brightness-110 disabled:opacity-50";

function Status({ ok, error }) {
  if (error) return <p role="alert" className="mt-4 text-[14px] text-coral">{error}</p>;
  if (ok) return <p role="status" className="mt-4 text-[14px] text-accent">{ok}</p>;
  return null;
}

function ProfileCard() {
  const { token, user, updateUser } = useAuth();
  const [name, setName] = useState(user?.full_name || "");
  const [saving, setSaving] = useState(false);
  const [state, setState] = useState({});

  const changed = cleanName(name) !== (user?.full_name || "");
  async function save(e) {
    e.preventDefault();
    setSaving(true);
    setState({});
    try {
      const u = await updateProfile(token, { fullName: cleanName(name) });
      updateUser(u);
      setName(u.full_name || "");
      setState({ ok: "Saved." });
    } catch (err) {
      setState({ error: err.message });
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} className={panel}>
      <h2 className="text-[20px] font-semibold text-text-primary">Profile</h2>
      <p className="mt-1 text-[14px] text-text-secondary">Signed in as {user?.email}{user?.has_google ? " · linked to Google" : ""}.</p>
      <div className="mt-5 max-w-md">
        <Field label="Your name" value={name} maxLength={80} autoComplete="name" onChange={(e) => setName(e.target.value)} />
        {name && !nameOk(name) && <p className="mt-2 text-[13px] text-coral">Enter at least 2 characters, including letters.</p>}
      </div>
      <button type="submit" disabled={saving || !changed || !nameOk(name)} className={`mt-5 ${btn}`}>
        {saving ? "Saving…" : "Save name"}
      </button>
      <Status {...state} />
    </form>
  );
}

function PasswordCard() {
  const { token, user, replaceSession } = useAuth();
  const hasPassword = user?.has_password !== false;
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saving, setSaving] = useState(false);
  const [state, setState] = useState({});

  const checks = passwordChecks(next, user?.email);
  const ready = passwordOk(next, user?.email) && next === confirm && (!hasPassword || current);

  async function save(e) {
    e.preventDefault();
    setSaving(true);
    setState({});
    try {
      const result = await changePassword(token, { currentPassword: current, newPassword: next });
      // Every older token is now refused, so switch this tab to the new one.
      replaceSession(result.access_token, result.user);
      setCurrent("");
      setNext("");
      setConfirm("");
      setState({ ok: hasPassword
        ? "Password changed. Any other devices signed in to your account have been signed out."
        : "Password set. You can now also sign in with your email and this password." });
    } catch (err) {
      setState({ error: err.message });
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} className={panel}>
      <h2 className="text-[20px] font-semibold text-text-primary">{hasPassword ? "Change password" : "Set a password"}</h2>
      <p className="mt-1 text-[14px] text-text-secondary">
        {hasPassword
          ? "Changing it signs you out everywhere else."
          : "Your account uses Google to sign in. Add a password to also sign in with your email."}
      </p>
      <div className="mt-5 grid max-w-md gap-4">
        {hasPassword && (
          <Field label="Current password" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        )}
        <Field label="New password" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
        {next && (
          <ul className="grid grid-cols-1 gap-1.5 text-[13px] sm:grid-cols-2">
            {checks.map((c) => (
              <li key={c.label} className={c.ok ? "text-accent" : "text-text-secondary"}>{c.ok ? "✓" : "·"} {c.label}</li>
            ))}
          </ul>
        )}
        <Field label="Confirm new password" type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
        {confirm && next !== confirm && <p className="text-[13px] text-coral">The two passwords don't match.</p>}
      </div>
      <button type="submit" disabled={saving || !ready} className={`mt-5 ${btn}`}>
        {saving ? "Saving…" : hasPassword ? "Change password" : "Set password"}
      </button>
      <Status {...state} />
    </form>
  );
}

function DeleteCard() {
  const { token, user, logout } = useAuth();
  const hasPassword = user?.has_password !== false;
  const [open, setOpen] = useState(false);
  const [secret, setSecret] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState(null);

  const ready = hasPassword ? secret.length > 0 : secret.trim().toLowerCase() === (user?.email || "").toLowerCase();

  async function remove(e) {
    e.preventDefault();
    setDeleting(true);
    setError(null);
    try {
      await deleteAccount(token, hasPassword ? { password: secret } : { confirmEmail: secret });
      logout();
    } catch (err) {
      setError(err.message);
      setDeleting(false);
    }
  }

  return (
    <div className={`${panel} border-coral/30`}>
      <h2 className="text-[20px] font-semibold text-text-primary">Delete account</h2>
      <p className="mt-1 max-w-2xl text-[14px] leading-relaxed text-text-secondary">
        Permanently deletes your account and everything in it: every test and report (heatmaps, eye paths, PDFs),
        every page screenshot, and your camera setups and eye-tracking models. This can't be undone.
      </p>
      {!open ? (
        <button type="button" onClick={() => setOpen(true)} className="mt-5 h-11 rounded-full border border-coral/50 px-6 text-[15px] font-medium text-coral hover:bg-coral/10">
          Delete my account…
        </button>
      ) : (
        <form onSubmit={remove} className="mt-5 max-w-md">
          {hasPassword ? (
            <Field label="Enter your password to confirm" type="password" autoComplete="current-password" value={secret} onChange={(e) => setSecret(e.target.value)} />
          ) : (
            <Field label={`Type your email (${user?.email}) to confirm`} type="email" value={secret} onChange={(e) => setSecret(e.target.value)} />
          )}
          <div className="mt-5 flex flex-wrap gap-3">
            <button type="submit" disabled={deleting || !ready} className="h-11 rounded-full bg-coral px-6 text-[15px] font-semibold text-[#050507] disabled:opacity-50">
              {deleting ? "Deleting…" : "Delete everything"}
            </button>
            <button type="button" disabled={deleting} onClick={() => { setOpen(false); setSecret(""); setError(null); }} className="h-11 rounded-full px-6 text-[15px] font-medium text-text-secondary hover:bg-text-primary/[0.06] hover:text-text-primary">
              Cancel
            </button>
          </div>
          {error && <p role="alert" className="mt-4 text-[14px] text-coral">{error}</p>}
        </form>
      )}
    </div>
  );
}

export default function Account({ onNavigate }) {
  return (
    <PageShell>
      <PageHeader title="Your" accent="account" subtitle="Your name, your password, and your data." />
      <div className="mt-10 grid gap-5">
        <ProfileCard />
        <PasswordCard />
        <DeleteCard />
      </div>
      <p className="mt-8 text-[14px] text-text-secondary">
        What we keep and why:{" "}
        <button type="button" onClick={() => onNavigate?.("privacy")} className="font-medium text-accent hover:opacity-80">privacy notice</button>.
      </p>
    </PageShell>
  );
}
