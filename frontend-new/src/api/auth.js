/**
 * auth.js -- ported unchanged from frontend/src/api/auth.js. Same backend
 * contract (backend/api/auth_routes.py), so this is a straight copy rather
 * than a reimplementation.
 */

import { apiUrl } from "./base.js";

const BASE = apiUrl("/api/auth");

function extractErrorMessage(body, status) {
  const { detail } = body;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const first = detail[0];
    if (first?.msg) {
      const field = Array.isArray(first.loc) ? first.loc[first.loc.length - 1] : null;
      return field ? `${field}: ${first.msg}` : first.msg;
    }
  }
  return `Request failed (${status})`;
}

async function handleResponse(res) {
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(extractErrorMessage(body, res.status));
  }
  return res.json();
}

export async function signup({ email, password, fullName }) {
  const res = await fetch(`${BASE}/signup`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password, full_name: fullName || null }),
  });
  return handleResponse(res);
}

export async function login({ email, password }) {
  const res = await fetch(`${BASE}/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  return handleResponse(res);
}

/** Sign in or sign up with the ID token Google's button gave us. */
export async function googleLogin(credential) {
  const res = await fetch(`${BASE}/google`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ credential }),
  });
  return handleResponse(res);
}

/** Which sign-in options this server offers ({ google_client_id } or null). */
export async function fetchAuthConfig() {
  const res = await fetch(`${BASE}/config`);
  return handleResponse(res);
}

export async function fetchCurrentUser(token) {
  const res = await fetch(`${BASE}/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return handleResponse(res);
}

function authed(token, method, body) {
  return {
    method,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: body === undefined ? undefined : JSON.stringify(body),
  };
}

/** Change the display name. Returns the updated user. */
export async function updateProfile(token, { fullName }) {
  const res = await fetch(`${BASE}/me`, authed(token, "PATCH", { full_name: fullName }));
  return handleResponse(res);
}

/**
 * Change (or, for a Google account without one, set) the password. Returns
 * { access_token, user }: every older token -- other devices included -- is
 * signed out, so the caller must switch to the new token.
 */
export async function changePassword(token, { currentPassword, newPassword }) {
  const res = await fetch(`${BASE}/me/password`, authed(token, "POST", {
    current_password: currentPassword || null,
    new_password: newPassword,
  }));
  return handleResponse(res);
}

/** Delete the account and all its data. Password, or for a Google-only account the email. */
export async function deleteAccount(token, { password, confirmEmail }) {
  const res = await fetch(`${BASE}/me`, authed(token, "DELETE", {
    password: password || null,
    confirm_email: confirmEmail || null,
  }));
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(extractErrorMessage(body, res.status));
  }
}

/** Confirm the address with the token from the emailed link. Returns the user. */
export async function verifyEmail(token) {
  const res = await fetch(`${BASE}/verify-email`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token }),
  });
  return handleResponse(res);
}

/** Send the confirmation email again (signed in). */
export async function resendVerification(token) {
  const res = await fetch(`${BASE}/verify-email/resend`, authed(token, "POST"));
  return handleResponse(res);
}

/** Email a reset link. Same answer whether or not the account exists. */
export async function forgotPassword(email) {
  const res = await fetch(`${BASE}/forgot-password`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });
  return handleResponse(res);
}

/** Set a new password with the emailed link. Returns { access_token, user }. */
export async function resetPassword(token, newPassword) {
  const res = await fetch(`${BASE}/reset-password`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token, new_password: newPassword }),
  });
  return handleResponse(res);
}
