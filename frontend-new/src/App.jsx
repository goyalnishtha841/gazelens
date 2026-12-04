import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence } from "framer-motion";
import { findUsableCalibration, screenMatches } from "./api/calibration.js";
import { AuthProvider, useAuth } from "./context/AuthContext.jsx";
import Nav from "./components/Nav.jsx";
import PageTransition from "./components/PageTransition.jsx";
import LeaveTestDialog from "./components/LeaveTestDialog.jsx";
import Landing from "./views/Landing.jsx";
import SignIn from "./views/SignIn.jsx";
import SignUp from "./views/SignUp.jsx";
import Calibration from "./views/Calibration.jsx";
import Home from "./views/Home.jsx";
import Dashboard from "./views/Dashboard.jsx";
import SessionReport from "./views/SessionReport.jsx";
import LiveSession from "./views/LiveSession.jsx";
import SystemStatus from "./views/SystemStatus.jsx";
import GazeMap from "./views/GazeMap.jsx";
import Analytics from "./views/Analytics.jsx";
import Insights from "./views/Insights.jsx";
import Reports from "./views/Reports.jsx";
import Account from "./views/Account.jsx";
import ForgotPassword from "./views/ForgotPassword.jsx";
import EmailLink from "./views/EmailLink.jsx";
import Privacy from "./views/Privacy.jsx";
import VerifyBanner from "./components/VerifyBanner.jsx";

const VIEWS = {
  dashboard: Dashboard,
  gazemap: GazeMap,
  analytics: Analytics,
  insights: Insights,
  reports: Reports,
};

// Logged-out visitors see the marketing area. Signed-in users land on Home
// and can browse every past session and report without a camera; only
// starting a new test needs a usable calibration, and that is restored from
// the server on load rather than forgotten on every refresh.
// /privacy is a real address (Google's sign-in consent screen links to it);
// every other view lives in state, so leaving the page drops the path.
const openedAtPrivacy = () => window.location.pathname.replace(/\/+$/, "") === "/privacy";
const leavePrivacyPath = () => {
  if (openedAtPrivacy()) window.history.replaceState(null, "", "/");
};

function PublicArea() {
  const [authView, setAuthView] = useState(() => (openedAtPrivacy() ? "privacy" : "landing")); // landing | signin | signup | forgot | privacy
  const [privacyBack, setPrivacyBack] = useState("landing");
  const showPrivacy = () => {
    setPrivacyBack(authView);
    setAuthView("privacy");
    window.scrollTo(0, 0);
  };

  return (
    <div className="min-h-screen bg-bg text-text-primary">
      {authView === "landing" && (
        <Nav active="landing" onNavigate={() => {}} onSignIn={() => setAuthView("signin")} loggedOut />
      )}
      <PageTransition viewKey={authView}>
        {authView === "signin" && (
          <SignIn onSwitchToSignup={() => setAuthView("signup")} onBackToHome={() => setAuthView("landing")}
            onForgotPassword={() => setAuthView("forgot")} />
        )}
        {authView === "signup" && (
          <SignUp onSwitchToSignin={() => setAuthView("signin")} onBackToHome={() => setAuthView("landing")}
            onShowPrivacy={showPrivacy} />
        )}
        {authView === "forgot" && (
          <ForgotPassword onBackToSignin={() => setAuthView("signin")} onBackToHome={() => setAuthView("landing")} />
        )}
        {authView === "privacy" && <Privacy onBack={() => { leavePrivacyPath(); setAuthView(privacyBack); }} />}
        {authView === "landing" && <Landing onNavigate={() => setAuthView("signin")} onShowPrivacy={showPrivacy} />}
      </PageTransition>
    </div>
  );
}

function AuthenticatedApp() {
  const { logout, token } = useAuth();
  const [view, setView] = useState(() => (openedAtPrivacy() ? "privacy" : "home"));
  // { id, screenWidth, screenHeight } -- the screen it was recorded on, since
  // a live session refuses a calibration from a differently sized window.
  const [calibration, setCalibration] = useState(null);
  // Where Calibration goes when it finishes (next) or is left (back).
  const [calibrationFlow, setCalibrationFlow] = useState({ next: "home", back: "home" });
  // A real session whose report is open -- distinct from `view`, since it
  // can be reached either by clicking a row in Dashboard or by finishing a
  // Live Session recording, and should show over whatever view was active.
  const [openSessionId, setOpenSessionId] = useState(null);
  const restoring = useRef(null);
  const [restoreDone, setRestoreDone] = useState(false);
  const [, setWindowSize] = useState(null);
  // Set by LiveSession while a test is recording ({ finish, discard }), so
  // leaving it is a choice rather than an accident. `pendingLeave` is what the
  // user was trying to do when the dialog opened.
  const leaveGuard = useRef(null);
  const [pendingLeave, setPendingLeave] = useState(null);
  const registerLeaveGuard = useCallback((guard) => { leaveGuard.current = guard; }, []);
  const guarded = (action) => (...args) => {
    if (leaveGuard.current) {
      setPendingLeave(() => () => action(...args));
      return;
    }
    action(...args);
  };

  // Pick up the latest calibration that would still work here, so a reload
  // or a fresh sign-in doesn't mean sitting through the setup again.
  useEffect(() => {
    let cancelled = false;
    restoring.current = findUsableCalibration(token)
      .catch(() => null)
      .then((found) => {
        if (!cancelled) {
          if (found) setCalibration((current) => current ?? found);
          setRestoreDone(true);
        }
        return found;
      });
    return () => { cancelled = true; };
  }, [token]);

  // Resizing the window can make the calibration unusable (or usable again).
  useEffect(() => {
    const onResize = () => setWindowSize(`${window.innerWidth}x${window.innerHeight}`);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const usable = (c) => !!c && screenMatches(c.screenWidth, c.screenHeight);
  const hasCalibration = usable(calibration);
  // For Home / System status copy: null while the restore is still running.
  const calibrationStatus = hasCalibration ? true : restoreDone ? false : null;

  const openCalibration = (next, back) => {
    setCalibrationFlow({ next, back });
    setView("calibration");
  };

  const navigateNow = async (target) => {
    leavePrivacyPath();
    setOpenSessionId(null);
    if (target === "calibration") {
      const from = view === "calibration" ? "home" : view;
      openCalibration(from, from);
      return;
    }
    if (target === "session" && !hasCalibration) {
      // The restore may still be in flight right after sign-in.
      const restored = calibration ?? (await restoring.current);
      if (!usable(restored)) {
        openCalibration("session", view === "session" ? "home" : view);
        return;
      }
    }
    setView(target);
  };
  const navigate = guarded(navigateNow);
  const openSession = guarded(setOpenSessionId);
  const signOut = guarded(logout);

  if (view === "calibration") {
    return (
      <Calibration
        onComplete={(id) => {
          setCalibration({ id, screenWidth: window.innerWidth, screenHeight: window.innerHeight });
          setView(calibrationFlow.next);
        }}
        onExit={() => setView(calibrationFlow.back === "session" ? "home" : calibrationFlow.back)}
      />
    );
  }

  let body;
  if (openSessionId) {
    body = <SessionReport sessionId={openSessionId} onBack={() => setOpenSessionId(null)} />;
  } else if (view === "home") {
    body = <Home onNavigate={navigate} onOpenSession={openSession} hasCalibration={calibrationStatus} />;
  } else if (view === "session") {
    body = (
      <LiveSession
        calibrationSessionId={hasCalibration ? calibration.id : null}
        onNavigate={navigate}
        registerLeaveGuard={registerLeaveGuard}
        onSessionEnd={(sessionId) => {
          setOpenSessionId(sessionId);
          setView("dashboard");
        }}
      />
    );
  } else if (view === "account") {
    body = <Account onNavigate={navigate} />;
  } else if (view === "privacy") {
    body = <Privacy onBack={() => { leavePrivacyPath(); navigate("account"); }} />;
  } else if (view === "status") {
    body = <SystemStatus hasCalibration={calibrationStatus} onNavigate={navigate} />;
  } else if (view === "dashboard") {
    body = (
      <Dashboard
        onNavigate={navigate}
        onOpenSession={openSession}
        hasCalibration={hasCalibration}
      />
    );
  } else {
    const Active = VIEWS[view] ?? Dashboard;
    body = <Active onNavigate={navigate} onOpenSession={openSession} />;
  }

  return (
    <div className="relative isolate min-h-screen bg-bg text-text-primary">
      <Nav active={openSessionId ? null : view} onNavigate={navigate} onLogout={signOut} />
      {view !== "session" && <VerifyBanner />}
      <PageTransition viewKey={openSessionId ? `report-${openSessionId}` : view}>{body}</PageTransition>
      <AnimatePresence>
        {pendingLeave && (
          <LeaveTestDialog
            onStay={() => setPendingLeave(null)}
            onFinish={async () => {
              setPendingLeave(null);
              // Ends the recording and opens its report (LiveSession.onSessionEnd).
              await leaveGuard.current?.finish();
            }}
            onDiscard={async () => {
              const next = pendingLeave;
              await leaveGuard.current?.discard();
              leaveGuard.current = null;
              setPendingLeave(null);
              next();
            }}
          />
        )}
      </AnimatePresence>
    </div>
  );
}


// Links in our emails: /?verify=<token> or /?reset=<token> (backend/api/mailer.py).
function readEmailLink() {
  const params = new URLSearchParams(window.location.search);
  for (const kind of ["verify", "reset"]) {
    const token = params.get(kind);
    if (token) return { kind, token };
  }
  return null;
}

function AppShell() {
  const { user, loading } = useAuth();
  const [emailLink, setEmailLink] = useState(readEmailLink);

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-bg">
        <div className="h-2 w-2 animate-pulse rounded-full bg-accent" />
      </div>
    );
  }

  if (emailLink) {
    return (
      <div className="min-h-screen bg-bg text-text-primary">
        <EmailLink
          kind={emailLink.kind}
          token={emailLink.token}
          onDone={() => {
            // Drop the token from the address bar and history.
            window.history.replaceState(null, "", window.location.pathname);
            setEmailLink(null);
          }}
        />
      </div>
    );
  }

  return user ? <AuthenticatedApp /> : <PublicArea />;
}

export default function App() {
  return (
    <AuthProvider>
      <AppShell />
    </AuthProvider>
  );
}
