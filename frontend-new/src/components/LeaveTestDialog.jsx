import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";

/**
 * Shown when someone clicks away from a test that is still recording.
 * Leaving used to silently abandon it: the camera stopped, nothing was
 * analysed, and the test sat on "Recording" in the list. Now they choose:
 * keep going, end it and get the report, or throw it away.
 */
export default function LeaveTestDialog({ onStay, onFinish, onDiscard }) {
  const stayRef = useRef(null);
  const [busy, setBusy] = useState(null);       // "finish" | "discard" | null
  const [error, setError] = useState(null);

  useEffect(() => {
    stayRef.current?.focus();
    const onKey = (e) => {
      if (e.key === "Escape" && !busy) onStay();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onStay, busy]);

  const run = (kind, fn) => async () => {
    setBusy(kind);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err.message || "Something went wrong. Try again.");
      setBusy(null);
    }
  };

  return (
    <motion.div
      className="fixed inset-0 z-[100] flex items-center justify-center bg-black/70 px-4 backdrop-blur-sm"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      onClick={() => !busy && onStay()}
    >
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-labelledby="leave-test-title"
        className="w-full max-w-[460px] rounded-[24px] border border-border bg-surface p-7 text-left shadow-[0_30px_80px_-20px_rgba(0,0,0,0.3)]"
        initial={{ opacity: 0, y: 12, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: 8, scale: 0.98 }}
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id="leave-test-title" className="text-[22px] font-semibold text-text-primary">Your test is still recording</h2>
        <p className="mt-2 text-[15px] leading-relaxed text-text-secondary">
          End it now to get a report from what's been recorded so far, or discard it to delete the recording.
        </p>
        {error && <p className="mt-4 text-[14px] text-coral">{error}</p>}
        <div className="mt-6 flex flex-col gap-3">
          <button
            type="button"
            disabled={!!busy}
            onClick={run("finish", onFinish)}
            className="h-11 rounded-full bg-accent px-6 text-[15px] font-semibold text-[#050507] transition-shadow hover:brightness-110 disabled:opacity-60"
          >
            {busy === "finish" ? "Ending…" : "End test and see report"}
          </button>
          <button
            ref={stayRef}
            type="button"
            disabled={!!busy}
            onClick={onStay}
            className="h-11 rounded-full border border-border px-6 text-[15px] font-medium text-text-primary hover:border-text-secondary/40 disabled:opacity-60"
          >
            Keep recording
          </button>
          <button
            type="button"
            disabled={!!busy}
            onClick={run("discard", onDiscard)}
            className="h-11 rounded-full px-6 text-[15px] font-medium text-coral hover:bg-coral/10 disabled:opacity-60"
          >
            {busy === "discard" ? "Discarding…" : "Discard this test"}
          </button>
        </div>
      </motion.div>
    </motion.div>
  );
}
