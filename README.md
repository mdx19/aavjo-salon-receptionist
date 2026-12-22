# Aavjo Salon Receptionist

A browser-based appointment receptionist for a fictional salon. It takes typed requests in Gujarati, Hindi and English, asks for missing details, and saves a demo booking after an explicit confirmation. There is no real salon, payment, calendar provider, phone number, LLM call, or API key.

![Gujarati browser test: the 17:00 sample is taken and a 17:30 haircut is confirmed.](docs/gujarati-booking.png)

[Hindi screenshot](docs/hindi-booking.png) · [Gujarati and Hindi browser transcripts](docs/transcripts.md)

## Run locally

Use Python 3.10+ and a recent browser. On macOS or Linux:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app:app --reload
```

On Windows PowerShell, activate with `.\.venv\Scripts\Activate.ps1` instead. Open `http://127.0.0.1:8000`. The local SQLite file is created automatically. To change its path, set `SALON_DB` before starting the server; see `.env.example`.

Try typing **મારે કાલે સાંજે પાંચ વાગ્યે haircut કરાવવો છે**. It asks which date "કાલે" means. Reply **આવતીકાલે** and it offers an alternative to the seeded 17:00 booking. No slot is saved until you say **હા, બુક કરો** or use the confirmation button. In Hindi, try **परसों facial करवाना है, शाम चार बजे** and clarify the date when asked.

## Architecture

```mermaid
flowchart LR
    B[Browser: HTML and JS] -->|Turn text| A[FastAPI]
    A --> I[LangGraph: interpret]
    I -->|Missing detail| R[Reply]
    I -->|Complete or revised request| C[Check availability]
    I -->|Explicit confirmation| V[Recheck and propose save]
    C --> R
    V -->|Commit| D[(SQLite)]
    D --> R
    R -->|Transcript and schedule| B
```

- `app.py` serves the UI and session API from one process. SQLite stores the booking draft and confirmed slots, not the text transcript. Each browser demo session has its own seeded schedule; visitors do not see one another’s bookings. An immediate write transaction reads the current state, runs the graph, and saves the confirmation together, so duplicate confirmation requests do not create duplicate bookings.
- `dialogue.py` runs the LangGraph workflow. It recognizes configured service names, date phrases, and time phrases, then routes to a follow-up, availability check, or final recheck. The rules are explicit so the receptionist never fabricates an open slot.
- `schedule.py` handles date and duration math in IST, using one stylist, half-hour starts and a rolling two-week window. A facial takes an hour, so it cannot overlap another appointment even if its start is free. The nearest available slot wins; an exact tie favors the later one.
- `web/` is plain HTML, CSS and JavaScript. It renders transcripts and the saved schedule and owns the microphone and speaker controls. When the mic returns a transcript, it stays editable until you press Send.

## What works and what still needs testing

- **Text:** Gujarati, Hindi and English, with common mixed-language phrases such as `haircut` inside a Gujarati sentence. Standalone `kal` and `parso` are treated as ambiguous. It can ask for a date, take a correction before confirmation, and offer a different slot. The parser handles a bounded vocabulary, not arbitrary conversation or every romanized spelling.
- **Microphone:** optional Web Speech recognition, one selected locale per turn. Browser permission, an available mic, and the browser’s speech service are required. In the Chrome test environment, Gujarati on-device recognition reported `unavailable` and both Gujarati and Hindi microphone attempts failed, so working speech input is **unverified**. Use the text box for a reliable demo. Mixed-script text working does not imply mixed-language audio recognition works.
- **Spoken replies:** turn on Sound. The app tries a matching browser voice and falls back to bundled synthetic Gujarati, Hindi and English clips rendered with [eSpeak NG](https://github.com/espeak-ng/espeak-ng). The Gujarati fallback started playback in Chrome with no matching installed voice. The fallback is synthetic, not a natural-sounding cloud voice. The browser may send microphone audio to its own speech provider if you choose to use the mic.
- **Demo data:** a 17:00 appointment for tomorrow is seeded in each new session so the conflict flow is easy to demo. No personal details are needed. SQLite persists across local app restarts if its file is kept. On [Render’s free tier](https://render.com/docs/free), SQLite is on ephemeral storage, so bookings can disappear after the instance sleeps, restarts, or redeploys. This is not a production scheduling system.

## Accounts, guest booking and the admin board

Booking without an account still works and is the default path. Signing in is what attaches bookings to an account: a booking made in the same browser before signing up moves to the new account, and the account keeps its history across visits.

- Sign up with an email and a password of at least 10 characters, or sign in. Passwords are stored as PBKDF2-HMAC-SHA256 with 240,000 iterations and a per-user salt. Sessions are rows in the database, referenced by a random token in an `HttpOnly`, `SameSite=Lax` cookie that is `Secure` when the page is served over HTTPS. Sign-in attempts are limited to five per email and twenty per client in five minutes.
- **Demo admin:** `admin@aavjo.demo` with the password `Aavjo-demo-admin-2026`, or whatever `SALON_ADMIN_PASSWORD` sets. The admin board lists a day's bookings with the customer email, cancels a booking, blocks a half-hour start, and edits service prices. This account exists so the public link can be shared; treat it as a demo, not a real staff login.
- Google sign-in is **off on this deployment**: the flow exists but the button only appears once client credentials are set, so nothing pretends to work. Email and password is the way in today.
- Guests see the salon schedule but no names: the schedule endpoint returns customer emails only to a signed-in admin.

The live demo keeps everything in SQLite on Render's free tier, which wipes its filesystem when the instance sleeps, so accounts and bookings there are not durable. Set `DATABASE_URL` to a Postgres URL and install the `psycopg` driver to move the same code onto a hosted database; `repository.py` holds every query and translates placeholders per engine. Nothing else changes.

### Google sign-in (optional, off until configured)

Google sign-in is wired but stays hidden until the deployment has credentials, so the page never shows a button that cannot work. Set these on the host and restart:

- `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` from the Google Cloud console OAuth client.
- `GOOGLE_REDIRECT_URI` (or `PUBLIC_BASE_URL`) so the callback matches what the console lists, e.g. `https://aavjo-salon-receptionist.onrender.com/auth/google/callback`.

The consent screen is in Testing, so only accounts added as test users can get through. Anyone else is sent back to the page with a plain message pointing at email and password instead of a dead end. Google sign-in only attaches bookings to an account; guest booking keeps working without it.

## Tests

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Fifteen tests cover Gujarati date clarification and an alternate slot, Hindi code-switching and a changed booking, duration overlap, cancel-before-confirm, Indic numerals, two simultaneous confirmations, guest booking without an account, signup claiming a guest booking, weak-password and duplicate-email rejection, sign-in throttling, sign-out, admin-only access, blocked slots, and admin cancel and price edits.

## Optional speech adapters (local development)

This working version can select browser speech, a local open Whisper model, or Sarvam. The public release stays browser-only. The backend returns an editable transcript and cannot book an appointment on its own.

- For local speech, install `requirements-local.txt`, set `SALON_SPEECH_MODES=local`, and restart Uvicorn. First use downloads the pinned BhashaScribe model or uses `SALON_WHISPER_DIR` if set. Use your own computer, not a 512 MB free web instance. No key is needed.
- For Sarvam, set `SALON_SPEECH_MODES=sarvam` and provide `SARVAM_API_KEY` in the local server's private environment. `local,sarvam` enables the chooser for both. Each recording is at most 15 seconds. The optional `SALON_SARVAM_MAX_SECONDS` test cap is process-local and resets on restart. Do not turn this on for public visitors or treat the cap as a billing guarantee. Never commit the key.
- The small benchmark used the same clips for each model. Sarvam preserved 9/10 selected numeric or date values on human FLEURS recordings; the local candidate preserved 1/10. Both got 0/8 complete booking requests on the separate synthetic set. This does not establish accuracy on live customer audio. Check every transcription and keep the confirmation step.
