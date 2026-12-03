// Mirrors backend/api/security.py (PASSWORD_RULES, validate_new_password).
// The API enforces these too; this list only shows them as the user types.
// Shared by sign-up and account settings so the two can't drift apart.
export function passwordChecks(password, email) {
  const local = ((email || "").split("@")[0] || "").toLowerCase();
  return [
    { label: "At least 8 characters", ok: password.length >= 8 },
    { label: "An uppercase letter", ok: /[A-Z]/.test(password) },
    { label: "A lowercase letter", ok: /[a-z]/.test(password) },
    { label: "A number", ok: /\d/.test(password) },
    { label: "A symbol, like ! @ # $", ok: /[^A-Za-z0-9\s]/.test(password) },
    {
      label: "Doesn't contain your email name",
      ok: password.length > 0 && !(local.length >= 3 && password.toLowerCase().includes(local)),
    },
  ];
}

export function passwordOk(password, email) {
  return passwordChecks(password, email).every((c) => c.ok) && password === password.trim();
}

/** Same tidy-up and rules as backend/api/schemas.py _clean_full_name. */
export function cleanName(name) {
  return name.split(/\s+/).filter(Boolean).join(" ");
}

export function nameOk(name) {
  const n = cleanName(name);
  return n.length >= 2 && /\p{L}/u.test(n);
}
