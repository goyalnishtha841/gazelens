import { useEffect } from "react";

/**
 * GazeLens is light by default, Apple-style, with dark showcase sections.
 * Dark is scoped, not global: any element with the `dark` class switches the
 * colour tokens (index.css) for its own subtree -- the landing page's hero,
 * demo and feature sections use that. This provider only clears the old
 * page-wide setting.
 */
export function ThemeProvider({ children }) {
  useEffect(() => {
    document.documentElement.classList.remove("dark");
    try {
      localStorage.removeItem("gazelens-theme");
      localStorage.removeItem("fixation-theme");
    } catch {
      // storage blocked: nothing to clean up
    }
  }, []);
  return children;
}
