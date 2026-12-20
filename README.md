# APNATVA (अपनात्व) — Calm, Voice-First Elderly Care Coordination

> **AI does the coordination. Humans provide the care.**

APNATVA is a modular Flask + SQLite elderly care platform built across 7 complete software phases: zero hardcoded data, multi-elder isolation (up to 3 elders per caregiver), standalone caregiver signup, approval-gated co-caregiver access (`elder_caregivers`), unique `APN-XXXX` Login IDs + unique 4-digit numeric PINs (`<CodeSlots />`), 3D `<TimeWheel />` medicine confirmations, a noise-hardened Groq Voice Companion with Triple-Lock anti-false-confirmation, deterministic unignorable Emergency SOS, APScheduler 3-stage smart reminder escalation, two-way live notifications, shift handovers, and grounded nightly AI daily care reports.

## Folder Map

```text
apnatva/
├── app.py                         # Slim entry point: create_app(), error handlers, scheduler start
├── config.py                      # .env loader (SECRET_KEY, GROQ_API_KEY, models, DB path)
├── requirements.txt               # Flask, python-dotenv, Werkzeug, groq, APScheduler, tzdata
├── .env.example                   # Environment template
│
├── routes/                        # Flask Blueprints
│   ├── pages.py                   # HTML pages (/, /elderly/*, /caregiver/*) + /api/health
│   ├── auth.py                    # Caregiver wizard, standalone signup & Elderly APN-XXXX login
│   ├── medicines_api.py           # /api/medicines CRUD, approve, respond, undo
│   ├── schedule_api.py            # /api/schedule, tasks, appointments & draft approvals
│   ├── talk_api.py                # /api/talk/greeting, /api/talk/transcribe, /api/talk/chat
│   ├── caregiver_api.py           # Multi-elder (max 3), PIN reset (primary-only), overview, analytics
│   ├── emergency_api.py           # Phase 4 deterministic SOS endpoints
│   ├── reminders_api.py           # Phase 5 proactive reminders, snooze, assist & timing settings
│   ├── notifications_api.py       # Two-way live notifications & quick caregiver note composer
│   └── family_api.py              # Phase 6 approval-gated linking, handovers & daily reports
│
├── agents/                        # Multi-Agent Layer
│   ├── groq_client.py             # Shared Groq client (Whisper STT + JSON-mode LLM + noise guard)
│   ├── prompts.py                 # Multilingual prompts & medical safety guardrails
│   ├── orchestrator.py            # Master router with Triple-Lock anti-false-confirmation
│   ├── voice_companion_agent.py   # Agent 1: warm spoken English / हिंदी / Hinglish replies
│   ├── medication_agent.py        # Agent 2: adherence updates, skip alerts & reminder sync
│   ├── routine_agent.py           # Agent 3: task completion & voice approval drafts
│   ├── reminder_escalation_agent.py # Agent 4 (Deterministic, NO LLM): 3-stage IST reminder ladder
│   ├── family_coord_agent.py      # Agent 5: co-caregiver requests, approvals & shift handovers
│   ├── emergency_agent.py         # Agent 6 (Deterministic, NO LLM): SOS state machine
│   └── reporting_agent.py         # Agent 7: grounded Groq AI daily reports + factual fallback
│
├── services/                      # Shared backend utilities
│   ├── auth_helpers.py            # RBAC decorators, unique numeric PINs & approval-gated authz
│   ├── audit_logger.py            # log_agent_action(...) -> agent_activity_logs
│   ├── notifier.py                # notify_caregiver, notify_elder, notify_all_caregivers
│   └── scheduler.py               # IST APScheduler: 15s reminders, 21:00 reports, 3m SOS re-alert
│
├── database/                      # Clean local SQLite (WAL mode, foreign_keys=ON)
│   ├── db.py
│   ├── schema.sql
│   └── seed.py                    # Disabled by default (zero fake data)
│
├── templates/
│   ├── base.html                  # Global WebGL2 Grainient, Elder Reminder & Live Toast layers
│   ├── index.html                 # Editorial scroll-driven landing page
│   ├── errors/                    # 404.html, 500.html
│   ├── auth/                      # elderly_auth.html (<CodeSlots />), caregiver_auth.html (<Stepper />)
│   ├── elderly/                   # dashboard, medicines (<TimeWheel />), schedule, talk (<SignalOrb />), emergency
│   └── caregiver/                 # dashboard (reorganized 5-section workspace + Analytics <ContextMeter />)
│
└── static/
    ├── css/style.css              # Sharp porcelain & cobalt Linear × Apple-Health design system
    └── js/                        # grainient, pill-nav, signal-orb, activity-ribbon, context-meter,
                                   # time-wheel, code-slots, talk, medicines, schedule, caregiver,
                                   # family_reports, emergency_elder, reminders_elder, elder_notifications
```

## Quick Setup & Run

```powershell
cd "C:\ML PROJECTS\APNATVA"
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env   # Add your GROQ_API_KEY
python app.py
```

Open **http://127.0.0.1:5000** in your browser. Verify live health diagnostics at **http://127.0.0.1:5000/api/health**.

## Security Guarantees

- **Zero hardcoded data or fake credentials** — clean local SQLite (`WAL` mode, `PRAGMA foreign_keys = ON`).
- **Approval-gated co-caregiver privacy** — pending, declined, or removed caregivers receive `403` and zero elder data, schedules, reports, or alerts.
- **Primary-only destructive actions** — approving/declining join requests, removing co-caregivers, and resetting an elder's unique 4-digit numeric PIN require `role = 'primary'`.
- **Deterministic safety paths** — Emergency SOS (`emergency_agent.py`) and Missed-Dose Escalation (`reminder_escalation_agent.py`) contain zero LLM/Groq imports.

---

## 3-Minute Live Hackathon Demo Script

1. **0:00–0:40 — Problem & Family Onboarding:**
   - Open `/` and highlight the live `/api/health` indicator (`database: connected`, `scheduler_running: true`).
   - Open **Caregiver Portal → Set Up Family Account** and show how a caregiver configures the elder profile, medicines (3D `<TimeWheel />`), and routine in one guided flow — generating a unique `APN-XXXX` ID and **unique 4-digit numeric PIN**.
2. **0:40–1:25 — Elderly Login & Noise-Hardened Voice Companion:**
   - In an incognito window, sign in at `/auth/elderly/login` using the animated **`<CodeSlots />`** 4-digit PIN (wrong PIN shakes & drains; right PIN merges into an emerald checkmark).
   - Open **Medicine Reminders**, tap **Yes, Taken** to show the smooth **`<TimeWheel />`** roll animation, then open **Talk to APNATVA** (`<SignalOrb />`) and speak naturally in Hinglish (*"Maine apni dawai le li hai"* vs *"Main baad mein lunga"*) to demonstrate live DB updates with Triple-Lock anti-false-confirmation.
3. **1:25–2:15 — Two-Way Live Sync & Proactive Escalation:**
   - On the Caregiver tab (**Schedule & Notes**), send a quick update (*"Please drink warm water"*). Within ~5 seconds the Elder tab chimes, shows the live toast, and updates the bell badge automatically.
   - Show **Analytics** (`<ActivityRibbon />` + interactive **`<ContextMeter />`** dials) and **Medicines & Reminders** (`nudge_delay_mins` / `escalate_delay_mins` IST ladder).
4. **2:15–3:00 — Multi-Caregiver Team, SOS Safety & Grounded AI Report:**
   - Show **Family & Handover**: demonstrate how a second sibling signs up standalone and requests access via `APN-XXXX` with zero data leaked until the Primary Caregiver clicks **Approve**, then post a shift handover.
   - Open **Reports & Logs → Daily Reports**, click **Generate Report** to produce a grounded Groq AI evening digest strictly from live SQLite records, and trigger **Emergency Help (SOS)** on the Elder tab to show the unignorable red caregiver overlay + siren (suppressing reminders & notes so emergencies always win).
