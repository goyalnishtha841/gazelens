import { createContext, useContext, useState, useEffect, useCallback } from "react";
import * as authApi from "../api/auth.js";

const AuthContext = createContext(null);
const TOKEN_STORAGE_KEY = "fixation_token";

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_STORAGE_KEY));
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!token) {
      setLoading(false);
      return;
    }
    authApi
      .fetchCurrentUser(token)
      .then((u) => setUser(u))
      .catch(() => {
        localStorage.removeItem(TOKEN_STORAGE_KEY);
        setToken(null);
        setUser(null);
      })
      .finally(() => setLoading(false));
  }, [token]);

  const login = useCallback(async (email, password) => {
    setError(null);
    const result = await authApi.login({ email, password });
    localStorage.setItem(TOKEN_STORAGE_KEY, result.access_token);
    setToken(result.access_token);
    setUser(result.user);
  }, []);

  const signup = useCallback(async (email, password, fullName) => {
    setError(null);
    const result = await authApi.signup({ email, password, fullName });
    localStorage.setItem(TOKEN_STORAGE_KEY, result.access_token);
    setToken(result.access_token);
    setUser(result.user);
  }, []);

  const loginWithGoogle = useCallback(async (credential) => {
    setError(null);
    const result = await authApi.googleLogin(credential);
    localStorage.setItem(TOKEN_STORAGE_KEY, result.access_token);
    setToken(result.access_token);
    setUser(result.user);
  }, []);

  const logout = useCallback(() => {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    setToken(null);
    setUser(null);
  }, []);

  // Account settings: a renamed user, or a new token after a password change
  // (the server signs out every older token, this device's included).
  const updateUser = useCallback((u) => setUser(u), []);
  const replaceSession = useCallback((accessToken, u) => {
    localStorage.setItem(TOKEN_STORAGE_KEY, accessToken);
    setUser(u);
    setToken(accessToken);
  }, []);

  return (
    <AuthContext.Provider value={{ user, token, loading, error, setError, login, signup, loginWithGoogle, logout, updateUser, replaceSession }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside an AuthProvider");
  return ctx;
}
