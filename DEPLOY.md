# Deploying GazeLens

Frontend on **Vercel**, API on a **Hugging Face Docker Space** (or Render, see the
end). Neither needs Docker on your machine.

> **Status (October 2026): not hosted yet.** Everything below is set up and the
> deploy workflow pushes successfully, but Hugging Face set our account's free CPU
> quota to 0, so the Space won't start ("Quota exceeded for flavor cpu-basic …
> limit=0"; some new accounts get this). To actually host it, either use Hugging
> Face PRO (paid) for the same Space, or Render with [`render.yaml`](render.yaml)
> (paid instance + disk). The steps below are unchanged either way. Until then,
> GazeLens runs locally (README, *Getting started*).

```
browser ──HTTPS──► Vercel  (frontend-new, static)
   │
   └─────HTTPS──► Hugging Face Space  (backend/Dockerfile, built by Hugging Face)
                     ▲
                     └── pushed automatically by .github/workflows/deploy-hf.yml
```

Both halves are HTTPS, which browsers require for webcam access. The frontend
calls the API directly: its URL is a Vercel setting (`VITE_API_BASE_URL`) and the
API allows the frontend's origin (`GAZELENS_CORS_ORIGINS`).

**Why a Space for the API:** the CPU tier gives 2 vCPU and 16 GB RAM, which is
enough for MediaPipe plus headless Chromium, and is free on accounts that have the
free quota. Vercel functions are too small for them (250 MB limit), and Render's
free tier has 512 MB of RAM and no disk.

## The catch: free storage is temporary

A free Space has no persistent disk. Accounts, calibrations, sessions and reports
are kept until the Space restarts, which happens:
- on every deploy, meaning every push to `main` that touches the backend;
- after about 48 hours with no visitors, when the Space sleeps.

For a demo, run the whole flow in one sitting: sign up, calibrate, test, then
download the PDF. After a restart, sign up again. Paid persistent storage
mounts at `/data`, where the app already keeps everything, so upgrading needs no
code change.

## 1. API on Hugging Face (one-time setup, ~10 min)

1. Sign up at **huggingface.co** and verify your email.
2. Click **New → Space**:
   - Space name: `gazelens-api`
   - SDK: **Docker** → *Blank*
   - Hardware: **CPU basic · free**
   - Visibility: **Public**. A private Space needs a login to reach, so the
     website couldn't call it.
3. In the Space, open **Settings → Variables and secrets** and add:
   - **Secret** `GAZELENS_SECRET_KEY`: the output of
     `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`.
     The API refuses to start without it.
   - **Secret** `GROQ_API_KEY` (optional): turns on LLM-written report text.
   - **Variable** `GAZELENS_CORS_ORIGINS`: fill this in after step 2 below.
4. Create a token: your avatar → **Settings → Access Tokens → Create new token**,
   type **Write**. Copy it.
5. In GitHub, open the repo's **Settings → Secrets and variables → Actions**:
   - **Secrets** tab → `HF_TOKEN` = the token from step 4.
   - **Variables** tab → `HF_SPACE` = `<your-hf-username>/gazelens-api`.
6. Open GitHub's **Actions** tab → *Deploy API to Hugging Face* → **Run workflow**.
   It pushes the backend to the Space, and Hugging Face builds it (~10 min the
   first time; watch the Space's **Logs** tab).
7. Open `https://<your-hf-username>-gazelens-api.hf.space/health` and check that
   `"cv_available": true`.

After this, every push to `main` that changes the backend redeploys it
automatically.

## 2. Frontend on Vercel

1. Vercel → **Add New → Project**, then import the repo.
2. **Root Directory: `frontend-new`**. Vercel detects Vite.
3. **Environment Variables:** `VITE_API_BASE_URL` =
   `https://<your-hf-username>-gazelens-api.hf.space` (no trailing slash).
4. **Deploy.** Note the URL, for example `https://gazelens.vercel.app`.
5. Back in the Space's **Settings → Variables and secrets**:
   - `GAZELENS_CORS_ORIGINS` = that URL (comma-separate several).
   - Optional, so Vercel preview deployments work too: `GAZELENS_CORS_ORIGIN_REGEX` =
     `^https://gazelens(-[a-z0-9-]+)?\.vercel\.app$`.

   Saving the settings restarts the Space.

## 3. Check it

Open the Vercel URL, then:
1. Sign up.
2. Calibrate and pass the accuracy check.
3. Run a session on a test page and on a URL.
4. Open the report and download the PDF.

If something fails, the Space's **Logs** tab shows the API's errors.

## Before you deploy: checklist

Your local `.env` lists every backend setting with comments; `.env.example` is the
same file without secrets. Go through it once and copy these to the hosts:

**API host** (Hugging Face Space / Render / any Docker host):
- [ ] `GAZELENS_SECRET_KEY`: a **new** key, not your local one:
      `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`
- [ ] `GAZELENS_CORS_ORIGINS`: the web app's address, e.g. `https://gazelens.vercel.app`
- [ ] `GOOGLE_CLIENT_ID`: the same client ID as locally (if you use Google sign-in)
- [ ] Email, so people can confirm their address and reset a forgotten password:
      `GAZELENS_SMTP_HOST`, `GAZELENS_SMTP_PORT`, `GAZELENS_SMTP_USER`,
      `GAZELENS_SMTP_PASSWORD`, `GAZELENS_MAIL_FROM` from any SMTP provider (Brevo,
      SendGrid, Resend, Mailgun, ...). Verify your sending domain with the provider
      (SPF/DKIM) or the emails land in spam.
- [ ] `GAZELENS_PUBLIC_URL`: the web app's `https://` address (used in email links)
- [ ] `GAZELENS_ADMIN_PASSWORD`: a long password (or leave unset to keep admin off)
- [ ] `GROQ_API_KEY` or `ANTHROPIC_API_KEY`: optional, for AI-written report text
- [ ] Storage on a **persistent disk** (the image already uses `/data`; see above)
- [ ] At least ~2 GB RAM (MediaPipe, headless Chromium and the OCR model)

**Vercel** (web app), then redeploy so the build picks them up:
- [ ] `VITE_API_BASE_URL`: the API's `https://` address
- [ ] `VITE_ADMIN_PATH`: optional, a less guessable admin address
- [ ] `VITE_CONTACT_EMAIL`: the address shown on the privacy page for questions

**Google Cloud** (only if you use Google sign-in):
- [ ] Add the web app's `https://` address under **Clients → Authorized JavaScript origins**
- [ ] **Audience → Publish app**, so any Google account can sign in (not just test users)

**Then check:** `https://<api>/health` answers (with `"email_configured": true`),
a new account receives its confirmation email, "Forgot password?" sends a link, the web app signs in (password and
Google), and the camera works (webcams need HTTPS everywhere except localhost).

## Configuration reference

All configuration is environment variables. [`.env.example`](.env.example) lists every
one with its default; the table below is the deployment view.

| Variable | Where | Default | Purpose |
|---|---|---|---|
| `GAZELENS_SECRET_KEY` | Space secret | none | JWT signing key. **Required in production.** (`FIXATION_SECRET_KEY` still works.) |
| `GAZELENS_CORS_ORIGINS` | Space variable | `http://localhost:5180` | Comma-separated frontend origins |
| `GAZELENS_CORS_ORIGIN_REGEX` | Space variable | none | Extra origins by regex, e.g. Vercel previews |
| `GAZELENS_LOGIN_MAX_FAILURES` | Space variable | `10` | Failed logins per client IP per window before `429` |
| `GAZELENS_LOGIN_WINDOW_SECONDS` | Space variable | `900` | That window |
| `GAZELENS_ADMIN_PASSWORD` | Space secret | none | Turns on the private admin page (`/admin`) and sets its password. Unset = admin routes return 404 |
| `VITE_ADMIN_PATH` | Vercel env var (build time) | `/admin` | Address of the admin page; set a less guessable path for production |
| `GROQ_API_KEY` / `ANTHROPIC_API_KEY` | Space secret | none | Optional LLM writing for the report agents |
| `GAZELENS_LLM_PROVIDER`, `GAZELENS_LLM_MODEL`, `GAZELENS_LLM_EFFORT`, `GAZELENS_LLM` | Space variable | see `.env.example` | Choose / override / switch off the LLM |
| `FIXATION_TOKEN_TTL_MINUTES` | Space variable | `720` | Login length |
| `GAZELENS_ADMIN_TOKEN_TTL_MINUTES`, `GAZELENS_ADMIN_MAX_FAILURES`, `GAZELENS_ADMIN_WINDOW_SECONDS` | Space variable | `120` / `5` / `900` | Admin login length and lockout |
| `GAZELENS_ANALYSIS_TIMEOUT_SECONDS` | Space variable | `600` | When a stuck report counts as failed |
| `GOOGLE_CLIENT_ID` | Space variable | none | Turns on "Sign in with Google". Add the deployed web app's address to the OAuth client's *Authorized JavaScript origins* in Google Cloud |
| `GAZELENS_SMTP_HOST`, `GAZELENS_SMTP_PORT`, `GAZELENS_SMTP_USER`, `GAZELENS_SMTP_PASSWORD`, `GAZELENS_SMTP_TLS`, `GAZELENS_MAIL_FROM` | Space secrets | none (emails saved to `/data/outbox`) | Sending account emails over SMTP: confirm address, reset password, password-changed notice |
| `GAZELENS_PUBLIC_URL` | Space variable | `http://localhost:5180` | The web app's address, used in email links |
| `VITE_CONTACT_EMAIL` | Vercel env var (build time) | none | Contact address on the privacy page |
| `GAZELENS_ENV` | set in the image | `production` | Refuses to start without a secret key |
| `FIXATION_DATABASE_URL`, `FIXATION_DATA_DIR`, `GAZELENS_CALIBRATION_DIR`, `GAZELENS_GAZE_MODEL_DIR` | set in the image | everything under `/data` | Storage locations |
| `VITE_API_BASE_URL` | Vercel, build time | empty, same origin | The API's URL |
| `VITE_PROXY_TARGET` | local `npm run dev` only | `http://localhost:8000` | Where the dev server proxies `/api` |

## Notes

- **One process.** The API runs one uvicorn worker on purpose. SQLite, the
  in-memory login rate limiter and the gaze-model cache all assume a single process.
- **Participant data.** Calibrations and gaze streams are recordings of real
  people's eyes. Use the hosted demo with test participants, or check that your
  consent forms cover hosted storage.
- **Latency.** Every webcam frame is a round trip to the Space. If the live cursor
  feels slow, run the API locally for real study sessions.
- **Paid alternative with a persistent disk:** [`render.yaml`](render.yaml) deploys
  the same image to Render with a `/data` disk. That needs a paid Render instance.

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every push to `main`
and on every PR:
- all backend test suites, each run from inside its own folder;
- `ruff`;
- the frontend build;
- a build of the API image.

[`deploy-hf.yml`](.github/workflows/deploy-hf.yml) does the deploy, and skips itself
until `HF_SPACE` is set.
