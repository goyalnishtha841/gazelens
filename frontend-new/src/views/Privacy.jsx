/**
 * Privacy notice. Every statement here describes what the code actually does
 * (backend/api, backend/calibration, backend/cv, components/CameraConsent.jsx);
 * change them together. The contact address comes from VITE_CONTACT_EMAIL at
 * build time.
 */
const CONTACT = import.meta.env.VITE_CONTACT_EMAIL || "";

const SECTIONS = [
  {
    title: "What we collect",
    items: [
      "Your account: your name, your email address, and your password stored only as a one-way hash (bcrypt). If you sign in with Google, Google's account id for you.",
      "Camera setup: measurements of your eyes taken while you follow the dots (iris position, eyelid openness, head angle). These are used to build an eye-tracking model just for you.",
      "Tests: where on the page you looked and when (gaze points), the page you tested (a sample page, a screenshot of the website you entered, or the image you uploaded), any notes you type, and the report we produce.",
    ],
  },
  {
    title: "Your camera",
    items: [
      "The camera turns on only after you agree in our own dialog, and turns off when you finish or leave the page.",
      "Each camera frame is sent to the GazeLens server, measured, and discarded straight away. We never save video or photos of you.",
    ],
  },
  {
    title: "Who can see your data",
    items: [
      "Only you. Every test, report, camera setup and eye-tracking model is tied to your account and refused to anyone else.",
      "The people running this site have an admin page listing each account's email, when it joined, and its tests (which page or website, when, and how many problems the report found). It doesn't show your gaze data, reports or camera measurements.",
      "If this site has an AI writing service turned on, the numbers in your report (such as how long each part of the page was looked at) and the names of page elements are sent to that service (Groq or Anthropic) to word the findings. No images and no camera data are sent.",
      "To capture a website you enter, our server opens it in a browser. That website sees a visit from our server, not from you.",
    ],
  },
  {
    title: "Email",
    items: [
      "We email you only about your account: confirming your address, resetting your password, and telling you when your password changes. No newsletters, no marketing.",
    ],
  },
  {
    title: "How long we keep it",
    items: [
      "Your data stays until you delete it. Deleting a test removes its gaze data, report, heatmap, PDF and page screenshot.",
      "Website previews you don't use are deleted after two hours. Email links stop working after 48 hours (confirm email) or one hour (password reset).",
    ],
  },
  {
    title: "Deleting everything",
    items: [
      "Account settings → Delete account removes your account and all of the above, including your camera setups and eye-tracking models, permanently.",
    ],
  },
];

export default function Privacy({ onBack }) {
  return (
    <div className="mx-auto max-w-[760px] px-5 py-12 sm:px-8 sm:py-16">
      {onBack && (
        <button onClick={onBack} className="mb-10 rounded-full border border-border bg-surface/50 px-4 py-2 text-[14px] text-text-secondary backdrop-blur transition-colors hover:text-text-primary">
          ← Back
        </button>
      )}
      <h1 className="text-[40px] font-bold leading-[1.05] tracking-[-0.03em] text-text-primary sm:text-[48px]">
        Your <span className="font-serif font-normal italic text-accent">privacy</span>
      </h1>
      <p className="mt-4 text-[17px] leading-relaxed text-text-secondary">
        GazeLens uses your webcam to see where you look on a page. Here is exactly what that means for your data.
      </p>
      <div className="mt-10 space-y-10">
        {SECTIONS.map((s) => (
          <section key={s.title}>
            <h2 className="text-[21px] font-semibold text-text-primary">{s.title}</h2>
            <ul className="mt-3 space-y-3">
              {s.items.map((t) => (
                <li key={t} className="flex gap-3 text-[15px] leading-relaxed text-text-secondary">
                  <span aria-hidden="true" className="mt-[9px] h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />
                  <span>{t}</span>
                </li>
              ))}
            </ul>
          </section>
        ))}
        <section>
          <h2 className="text-[21px] font-semibold text-text-primary">Questions</h2>
          <p className="mt-3 text-[15px] leading-relaxed text-text-secondary">
            {CONTACT
              ? <>Write to <a className="text-accent hover:opacity-80" href={`mailto:${CONTACT}`}>{CONTACT}</a>.</>
              : "Contact the team that runs this site."}
          </p>
        </section>
      </div>
    </div>
  );
}
