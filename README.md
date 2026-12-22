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

## Tests

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Tests cover Gujarati date clarification and an alternate slot, Hindi code-switching and a changed booking, duration overlap, cancel-before-confirm, Indic numerals, session isolation, and two simultaneous confirmations.
