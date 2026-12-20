# APNATVA (अपनात्व): The Story of Building Care That Feels Like Family

> *"AI does the coordination. Humans provide the care."*

---

## Prologue — The Quiet Problem in Every Home

It usually begins with a small, ordinary moment.

It is 8:15 AM on a Tuesday. Across the city—or in another time zone—a son is rushing into a morning meeting, and a daughter is on a call. At home, their parent is making tea with the ceiling fan humming overhead. On the kitchen counter sit three strips of blood pressure and diabetes tablets. Yesterday's reminder was buried somewhere in a WhatsApp chat between a forwarded greeting and a grocery list.

Did Amma take her morning tablet? Or did she mean *"I'll take it in five minutes"*—and forget? If she feels dizzy or needs help right now, can she unlock a tiny phone screen, navigate four apps, and type a message? If the family wants to divide morning and evening care between two siblings, how do they hand off what actually happened without ten frantic phone calls?

And when you do build an app to solve this, most elderly care software fails in the exact same predictable ways:

- **Too fragile for real homes:** Voice assistants trigger on fan noise, coughs, or TV chatter—or worse, cut off mid-sentence and stop listening.
- **Too literal for real language:** Families don't speak textbook English. They speak warm, fluid **English, हिंदी, and Hinglish**—often switching mid-sentence. Locking speech recognition to English turns *"Maine dawai le li"* into gibberish.
- **Dangerously gullible:** If an elder says *"Main paanch minute mein goli lunga"* ("I will take the pill in five minutes"), a naive AI hears the word *"medicine"* and falsely marks the dose as **taken**.
- **Too chaotic for caregivers:** Alerts get dumped into one flat feed, siblings accidentally overwrite or peek at private data before approval, and missed-dose emergencies get buried behind trivial notifications.
- **Trapped behind glass:** A phone charging in the next room doesn't tap you on the shoulder when it's time for medicine or flash when someone calls for help.

**APNATVA** (अपनात्व — Hindi for *warmth, belonging, and deep emotional closeness*) was built to solve all of these problems at once—quietly, reliably, and with respect for human dignity.

---

## Chapter 1 — The Philosophy Behind APNATVA

Before writing a single route or wiring a single LED, we grounded the project in five non-negotiable rules:

1. **AI handles coordination; humans hold authority.** AI can listen, remind, draft a doctor's visit, and summarize the day—but it never prescribes medicine, never silently approves a schedule, and never replaces a caregiver's judgment.
2. **Deterministic safety where lives are at stake.** Emergency SOS (`emergency_agent.py`) and Missed-Dose Escalation (`reminder_escalation_agent.py`) contain **zero LLM or Groq calls**. Timeouts, retries, deduplication, and escalation follow pure, predictable Python rules.
3. **Honest data only.** Zero fake users, zero hardcoded names, zero dummy demo rows baked into startup. Every record lives in a clean local SQLite database (`database/apnatva.db`) running in `WAL` mode with `PRAGMA foreign_keys = ON`. If there's no medicine scheduled yet, APNATVA says so calmly instead of pretending.
4. **Dignity in accessibility.** Elders never wrestle with complex sign-up forms, passwords with symbols, or cluttered chat threads. Caregivers do the setup once; elders tap a huge button, enter a simple 4-digit numeric PIN, or just speak naturally.
5. **One source of truth, from browser to bedside.** Whether you look at the Caregiver Command Center, the Elder Companion screen, the Voice Companion, or the tiny glowing **SAATHI** OLED on the table—they all reflect the exact same live state.

---

## Chapter 2 — How APNATVA Solves the Problem

Instead of building a noisy chatbot, we built a **two-portal, hardware-linked care loop** that mirrors how real Indian families actually operate.

### 1. Caregiver-First Onboarding (Zero Setup Burden on Elders)
A family starts with the caregiver. Using a smooth animated **`<Stepper />`** wizard on `/auth/caregiver/signup`, the caregiver enters:
- Their own account details (or signs up standalone first to join an existing family later).
- Their elder's profile (name, age, blood group, language preference, emergency contact, medical notes).
- Initial approved medicines using a tactile **3D `<TimeWheel />`** picker.
- Initial daily routine tasks.

In one atomic database transaction, APNATVA creates the accounts and hands back a unique **`APN-XXXX` Login ID** plus a **unique 4-digit numeric PIN**. One caregiver can manage up to **3 separate, strictly isolated elderly profiles**—for example, Dada Ji, Dadi Ji, and Nana Ji—without a single medicine, task, or voice reply ever crossing between them.

### 2. Effortless Elder Sign-In & Daily Care
When the elder opens `/auth/elderly/login`, there are no email addresses or tricky passwords to remember. They type their `APN-XXXX` ID and tap their 4 digits into **`<CodeSlots />`**—a responsive numeric PIN animation that shakes and clears gently on a wrong entry and merges into a calm emerald checkmark on success.

Inside the Elder Portal:
- **Medicine Reminders (`/elderly/medicines`):** Large, legible cards for today's approved doses. Tapping **Yes, Taken** triggers a satisfying `<TimeWheel />` confirmation roll and immediately updates the caregiver's dashboard. Tapping **Skip** notifies the caregiver right away.
- **Today's Schedule (`/elderly/schedule`):** A clean chronological timeline of approved tasks and upcoming appointments—never unapproved voice drafts—with one-tap listen (TTS) and Done/Undo toggles.
- **Two-Way Live Updates:** When a caregiver adds a medicine, assigns a task, approves a voice draft, or sends a quick care note (*"Please drink warm water"*), the elder's screen chimes softly within ~5 seconds, updates the bell badge, and refreshes live data automatically.
- **Unignorable Emergency SOS (`/elderly/emergency`):** One clear path triggers an atomic `active → acknowledged → resolved` state machine with a 60-second deduplication guard, pushing an unignorable red overlay and siren to approved caregivers—while automatically suppressing trivial reminders and notes so emergencies always win.

### 3. Proactive Reminders Without Alert Fatigue
Behind the scenes, an IST-aware **`APScheduler`** background engine (`Asia/Kolkata`) polls every **15 seconds** and runs a respectful 3-stage escalation ladder for any approved medicine or pending task still unconfirmed today:
1. **`due_1` (0 min overdue):** Gentle reminder on the elder's screen and SAATHI desk node. **Caregivers are NOT alerted yet**—preserving the elder's independence.
2. **`due_2` (+`nudge_delay_mins`, default 5 min):** A warm follow-up nudge for the elder if still unconfirmed.
3. **`escalated_caregiver` (+`escalate_delay_mins`, default 10 min):** Only now do approved caregivers receive an amber Missed-Dose Escalation banner and notification.

Caregivers can also tap **`Remind Medicine`** at any moment (`POST /api/reminders/send-now`) to send an immediate manual reminder straight to the elder's screen and ESP32 OLED.

### 4. Multi-Sibling Teamwork & Grounded Nightly Reports
Care is rarely a solo job. With **Approval-Gated Co-Caregiver Access** (`elder_caregivers`):
- A second sibling signs up standalone and requests access using the elder's `APN-XXXX` ID.
- While `status = 'pending'`, they receive **HTTP 403** and see **zero** medical data, schedules, reports, or alerts.
- Only when the **Primary Caregiver** clicks **Approve** does the co-caregiver gain full shared live access, shift handovers (`family_coord_agent.py`), and alerts.

Every night at **21:00 IST**, APNATVA automatically generates a **Grounded AI Daily Care Report** (`reporting_agent.py`) summarizing real adherence numbers, skipped doses, tasks completed, and alerts strictly from SQLite—with a deterministic factual fallback if the LLM is ever unreachable.

---

## Chapter 3 — How It Is Made (Architecture & Engineering Craft)

APNATVA is intentionally clean, modular, and fast to run locally—built with **Python Flask**, **SQLite (`WAL`)**, **APScheduler**, **Groq AI**, **vanilla ES modules + Web Audio/WebGL2**, and an **ESP32 microcontroller**.

```mermaid
flowchart TB
    subgraph Clients["Real-World Interfaces"]
        ELDER["Elder Portal<br/>Medicines · Schedule · Talk · SOS"]
        CARE["Caregiver Command Center<br/>5-Section Workspace · Analytics · Team"]
        ESP["SAATHI Hardware Node<br/>ESP32 + SSD1306 OLED + LED + Buzzer"]
    end

    subgraph API["Flask Modular Blueprints (routes/)"]
        AUTH["auth · caregiver_api · family_api"]
        CORE["medicines_api · schedule_api · notifications_api"]
        LIVE["talk_api · reminders_api · emergency_api"]
        IOT["saathi_api<br/>GET /api/saathi/state?code=APN-XXXX"]
    end

    subgraph Brain["Multi-Agent & Safety Layer (agents/)"]
        ORCH["Master Orchestrator<br/>Triple-Lock Verification"]
        AI["AI Agents (Groq)<br/>voice_companion · reporting"]
        DOMAIN["Domain Agents<br/>medication · routine · family_coord"]
        DET["Zero-LLM Deterministic Safety<br/>emergency_agent · reminder_escalation_agent"]
    end

    subgraph Infra["Persistence & Automation"]
        DB[("SQLite (WAL Mode)<br/>14 Relational Tables")]
        SCHED["APScheduler (IST)<br/>15s Reminders · 21:00 Reports · 3m SOS Re-Alert"]
        GROQ["Groq API<br/>whisper-large-v3-turbo · openai/gpt-oss-20b"]
    end

    ELDER --> CORE & LIVE
    CARE --> AUTH & CORE & LIVE
    ESP -- "Wi-Fi HTTP Poll (1.5s)" --> IOT

    LIVE --> ORCH
    ORCH --> AI & DOMAIN & DET
    AI --> GROQ
    CORE --> DOMAIN
    SCHED --> DET & AI
    AUTH & CORE & LIVE & IOT & Brain --> DB
```

### The Backend Blueprint Map (`routes/`)
Eleven focused Flask Blueprints keep every responsibility crisp:
`pages.py` · `auth.py` · `medicines_api.py` · `schedule_api.py` · `talk_api.py` · `caregiver_api.py` · `emergency_api.py` · `reminders_api.py` · `notifications_api.py` · `family_api.py` · `saathi_api.py`

### The 7-Agent Architecture (`agents/`)
| Agent | File | Powered By | Responsibility |
| --- | --- | --- | --- |
| **Master Orchestrator** | `orchestrator.py` | Hybrid (Rules + LLM) | Intent routing & **Triple-Lock** anti-false-confirmation |
| **1. Voice Companion** | `voice_companion_agent.py` | Groq (`openai/gpt-oss-20b`) | Warm, concise replies in English / हिंदी / Hinglish |
| **2. Medication Agent** | `medication_agent.py` | Deterministic DB logic | Confirm/skip doses, caregiver skip alerts, reminder sync |
| **3. Routine Agent** | `routine_agent.py` | Deterministic DB logic | Task completion & caregiver-approval drafts from voice |
| **4. Reminder Escalation** | `reminder_escalation_agent.py` | **Zero-LLM Python** | 3-stage IST reminder ladder (`due_1 → due_2 → escalated`) |
| **5. Family Coordinator** | `family_coord_agent.py` | Deterministic DB logic | Co-caregiver requests, approvals & shift handovers |
| **6. Emergency Response** | `emergency_agent.py` | **Zero-LLM Python** | Atomic SOS state machine (`active → acknowledged → resolved`) |
| **7. Daily Reporting** | `reporting_agent.py` | Groq JSON-mode + fallback | Grounded nightly care summaries from live SQLite stats |

### The 14-Table Local SQLite Database (`database/schema.sql`)
Running on local disk in **`WAL` mode** (so concurrent reads/writes from Caregiver, Elder, Scheduler, and ESP32 stay fast and conflict-free) with strict **`PRAGMA foreign_keys = ON`**:
1. `users` · 2. `elderly_profiles` · 3. `caregivers` · 4. `tasks` · 5. `medication_schedules` · 6. `appointments` · 7. `emergency_alerts` · 8. `sensor_readings` *(retained for schema compatibility)* · 9. `caregiver_handovers` · 10. `agent_activity_logs` · 11. `notifications` · 12. `reminder_events` · 13. `elder_caregivers` · 14. `daily_reports`

### The Visual Craft (Zero Generic "AI Template" Look)
We built a sharp, calm **Linear × Apple Health** editorial design system:
- Pure porcelain canvas (`#FFFFFF`), calm stone bands (`#F6F7F9`), deep navy ink (`#0A0F1C`), refined cobalt primary (`#1E40AF`), crisp `1px` hairline borders, and `Plus Jakarta Sans` + `Inter` (`tabular-nums`).
- Custom vanilla JS/WebGL2 craft components (zero heavy npm bundler): **`<Grainient />`** subtle ambient canvas, **`<PillNav />`** navigation, **`<SignalOrb />`** live WebGL2 voice orb, **`<Stepper />`** onboarding wizard, **`<ActivityRibbon />`** trend scrubber, **`<ContextMeter />`** interactive analytics dials, **`<TimeWheel />`** 3D time selector/confirmation roll, and **`<CodeSlots />`** animated 4-digit PIN entry.

---

## Chapter 4 — Inside the Voice Companion (`/elderly/talk`)

The Voice Companion is the heart of APNATVA—and the piece we engineered hardest to feel **human, calm, and unbreakable in real homes**.

### Why We Threw Away the Chatbot
Early versions looked like a messaging app: scrolling bubbles, text boxes, and cluttered buttons. For an elderly person, that's friction. We redesigned `/elderly/talk` into a **hands-free, single-stage live voice studio**:
- One serene, glowing **WebGL2 `<SignalOrb />`** that shifts smoothly across `idle`, `calibrating`, `listening`, `thinking`, and `speaking`, reacting in real time to actual microphone energy.
- One crisp caption line below the orb—no scrolling history.
- One clean action pill when APNATVA updates the database (e.g., confirmed medicine or draft sent to caregiver).
- Tap **Start Talking** once, speak naturally, pause briefly, hear the reply aloud, and APNATVA automatically reopens the mic for the next turn.

### The Ear: Noise-Resistant Web Audio DSP Pipeline (`static/js/talk.js`)
Real Indian living rooms aren't recording studios. Ceiling fans spin, pressure cookers whistle, and elders pause thoughtfully between words. So we built a dedicated browser DSP pipeline before a single byte ever reaches the cloud:

1. **Strict Mono Capture:** `echoCancellation`, `noiseSuppression`, and `autoGainControl` enabled with `channelCount: 1`.
2. **Human Speech Bandpass Filter:** Two `BiquadFilterNode` stages—a **150 Hz highpass** filter (`Q = 0.85`) cuts fan hum, AC rumble, and table bumps, while a **3200 Hz lowpass** filter (`Q = 0.85`) strips harsh high-frequency hiss.
3. **Per-Turn Ambient Calibration (`520ms`):** Before listening begins, APNATVA samples room sound for half a second and computes a **lower-80% median noise floor**.
4. **Adaptive Threshold + Anti-Spike Gate:**
   - Speech threshold: `min(0.20, max(0.056, ambientNoiseFloor × 3.2))` with `0.80` continuation hysteresis.
   - **Sustained speech requirement (`340ms`):** Coughs, clicks, or stray taps don't trigger a turn.
   - **Silence auto-send (`1500ms`):** Gives elders comfortable breathing room to speak slowly and naturally.
   - **Minimum clip guard (`680ms` & `1800` bytes):** Drops tiny accidental bursts right on the client.

### The Translator & Brain: True Multilingual Intelligence (`agents/groq_client.py`)
Once a clean audio clip finishes, it is sent to **Groq Whisper (`whisper-large-v3-turbo`)**:
- **Never locked to English:** Locking STT to `"en"` destroys Hindi and Hinglish speech. APNATVA lets Whisper auto-detect the spoken language (passing `"hi"` only when the user explicitly picks pure Hindi).
- **Silence & Hallucination Shield:** Any segment where Whisper reports average `no_speech_prob >= 0.72`—or outputs classic silence hallucinations like *"thank you for watching"* or *"subtitles by"*—is silently rejected.
- **Short-Command Awareness:** One-word noise fragments are ignored, *except* meaningful core words like `haan`, `nahi`, `ji`, `yes`, `no`, `help`, `sos`, `madad`, `bachao`, `ruko`, or `namaste`.

The transcript then flows to **Groq (`openai/gpt-oss-20b`)**, grounded in the elder's live profile, real approved medicines, today's tasks, and the last 6 conversation turns—automatically mirroring the language the elder actually spoke.

### The Guardrail: Triple-Lock Anti-False-Confirmation (`agents/orchestrator.py`)
Marking a medicine as "taken" when it wasn't taken is a dangerous healthcare bug. That's why every confirmation passes through **three independent locks**:

```mermaid
flowchart LR
    U["Elder speaks:<br/>'Main dawai 5 min mein lunga'"] --> L1["Lock 1: LLM JSON Check<br/>temp=0.2 · is_past_completed_action?"]
    L1 --> L2["Lock 2: Deterministic Phrase Guard<br/>Blocks future / delay / negation<br/>in English, हिंदी & Hinglish"]
    L2 --> L3["Lock 3: Pre-Write Safety Gate<br/>Requires past-tense proof AND<br/>!is_future_or_negated"]
    L3 -- "PASS" --> OK["Mark Taken in SQLite<br/>+ Live Action Pill"]
    L3 -- "BLOCK" --> SAFE["Keep Pending<br/>Warm encouraging reply only"]
```

- **Lock 1:** Structured JSON intent classification (`temperature=0.2`) requiring explicit `is_past_completed_action: true`.
- **Lock 2:** Deterministic English/Hindi/Hinglish phrase & regex guard catching future intent, delays, and negations (`lunga`, `baad mein`, `abhi nahi`, `will take`, `in 5 min`, `लूंगा`, `बाद में`, `अभी नहीं`, etc.).
- **Lock 3:** Final pre-write gate before calling `medication_agent` or `routine_agent`. No proof = no mutation.

### The War Story: Solving the Browser Voice Freeze
Every voice app built on browser `speechSynthesis` eventually hits the ugly edge cases. We fixed them systematically—documented in full in [VOICE_FIX_REPORT.md](file:///c:/ML%20PROJECTS/APNATVA/VOICE_FIX_REPORT.md):

- **Self-interruption fix:** Strict turn-taking lock (`lockMicForTurn()`) suspends the `AudioContext`, disables the mic track, and stops the VAD loop the instant speech ends. The mic stays locked during `thinking` and `speaking`, reopening only after a **`700ms` echo-decay cooldown**.
- **Long-sentence cutoff fix:** Replies longer than `160` characters are split along natural sentence boundaries (`.`, `।`, `?`, `!`) and queued sequentially, guarded by a `120ms` delay after `speechSynthesis.cancel()` and anchored to `window.__activeUtterance` so Chromium garbage collection never kills audio mid-sentence.
- **The Windows `hi-IN` silent freeze fix:** Calling `speechSynthesis.pause()` followed by `resume()` permanently deadlocks Indian/cloud `hi-IN` voices on Windows Chrome/Edge, leaving the orb stuck on `Speaking... · Hinglish`. We removed `pause()`/`resume()` completely, tightened the fallback watchdog to `max(3000, chunk.length × 75)` ms, tightened the `400ms` heartbeat to check strictly `window.speechSynthesis.speaking` (advancing after 2 quiet ticks = `800ms`), guaranteed `unlockAndReopenMic()` always clears locks and logs `[VOICE] Reopening mic`, and added a one-shot safe retry without `u.voice` if a selected voice errors in `< 500ms`.

And every time the Voice Companion speaks—whether it's the greeting or a turn reply—`routes/talk_api.py` calls **`set_latest_voice_text()`** so the spoken line also beams straight onto the physical desk screen beside the elder.

---

## Chapter 5 — Meet SAATHI, the ESP32 Bedside Companion

Even the best web app has one blind spot: **sometimes the phone isn't in your hand.** It's charging on a shelf, lying face down, or silenced in another room.

So in **Phase 8**, we gave APNATVA a physical body: **SAATHI** (साथी — Hindi for *companion*).

SAATHI is a small, calm, low-cost desk node built on an **ESP32 DevKit**—no DHT11 temperature/humidity clutter, no bloated sensor wiring, no complicated MQTT broker setup. Just the essential human signals right where an elder sits.

### Hardware & Exact Wiring (`iot/saathi_node/saathi_node.ino`)

| Component | ESP32 Pin | Purpose |
| --- | --- | --- |
| **0.96" I2C OLED (SSD1306, `128×64`, `0x3C`) — `SDA`** | `GPIO 21` | Crisp status, greetings, reminders & live voice replies |
| **0.96" I2C OLED — `SCL`** | `GPIO 22` | I2C clock line |
| **OLED `VCC` / `GND`** | `3.3V` / `GND` | Power & common ground |
| **Status LED (`+` via 220Ω resistor)** | `GPIO 2` | Visual glanceable cue (mirrors built-in ESP32 LED) |
| **Active Buzzer (`+`)** | `GPIO 4` | Urgent audio alert strictly reserved for **SOS** |

Firmware uses built-in `WiFi.h`, `HTTPClient.h`, and `Wire.h`, plus `ArduinoJson`, `Adafruit GFX Library`, and `Adafruit SSD1306`.

### How SAATHI Talks to APNATVA (Simple, Resilient Wi-Fi Polling)
Flask binds to **`host="0.0.0.0"`** on port **`5000`** so any ESP32 on the same Wi-Fi network or laptop hotspot can reach it directly.

Every **`1500ms`**, SAATHI executes a lightweight non-blocking `GET` request:

```http
GET http://<LAPTOP_IP>:5000/api/saathi/state?code=APN-XXXX
```

It uses `millis()` timers instead of blocking `delay()` loops, so even while waiting between polls, its SOS blink and beep rhythm stays razor-sharp at **180ms toggles**—and the OLED only redraws when the screen text or mode actually changes (zero flicker).

On the backend (`routes/saathi_api.py`), `_oled_safe_text()` sanitizes every string to crisp ASCII printable characters for the `128×64` SSD1306 GFX font, truncating gracefully so lines never wrap awkwardly off-screen. (Pure Devanagari strings fall back cleanly to readable greetings like `"Namaste!"`.)

### The 5-Level Strict Priority Ladder
When multiple things happen at once, SAATHI never gets confused. `routes/saathi_api.py` evaluates state in strict life-safety order:

| Priority | Mode | Trigger Condition | OLED Display | LED (`GPIO 2`) | Buzzer (`GPIO 4`) |
| :---: | --- | --- | --- | --- | --- |
| **1** | **`sos`** | Active alert in `emergency_alerts` | Inverted urgent header: `!! EMERGENCY SOS !!` / `Alert!` / `Alert Sent!` | Fast blink (`180ms`) | **ON** (`180ms` beep pattern) |
| **2** | **`reminder`** | Active event in `reminder_events` (today IST) | `TIME FOR MED` (or `TIME FOR TASK`) + medicine/task name + `Please respond on app` | **Solid ON** | Off |
| **3** | **`voice`** | Reply saved in `LATEST_VOICE_TEXT` (last **15s**) | `SAATHI SAYS:` + live truncated companion reply (up to 4 wrapped lines) | Off | Off |
| **4** | **`notification`** | Unread elder notification (last **10s**) | `NEW UPDATE` + notification title | **One-shot blink** (`450ms`, once per unique `notif_id`) | Off |
| **5** | **`idle`** | Calm default ready state | **IST Greeting** (`Good Morning/Afternoon/Evening/Night, <First Name>`, max 21 chars) + **Next Medicine** (`Next: <Med>\n@ <Time>` / `All meds done today!` / `No meds scheduled`) + `ID: APN-XXXX` | Off | Off |

### How SAATHI Brings the Whole System Together

```mermaid
sequenceDiagram
    participant E as Elder (Browser / Mic)
    participant C as Caregiver Dashboard
    participant S as Flask + SQLite (APNATVA)
    participant D as SAATHI (ESP32 Desk Node)

    Note over D,S: Every 1500ms over local Wi-Fi
    D->>S: GET /api/saathi/state?code=APN-XXXX
    S-->>D: mode: "idle" | "Good Afternoon, ..." | "Next: Med @ 02:00 PM"

    E->>S: Speaks Hinglish ("Maine dawai le li")
    S->>S: Triple-Lock verifies past tense -> marks taken
    S->>S: Saves reply in LATEST_VOICE_TEXT (15s TTL)
    D->>S: GET /api/saathi/state?code=APN-XXXX
    S-->>D: mode: "voice" | "SAATHI SAYS: ..."

    C->>S: Clicks "Send Note" / "Remind Medicine"
    S->>S: Inserts notification / reminder_event
    D->>S: GET /api/saathi/state?code=APN-XXXX
    S-->>D: mode: "notification" (1x LED blink) or "reminder" (solid LED)

    E->>S: Triggers Emergency SOS
    S->>S: Deterministic SOS state machine -> status='active'
    D->>S: GET /api/saathi/state?code=APN-XXXX
    S-->>D: mode: "sos" | inverted header | fast blink + buzzer ON
```

*Notice one small honest engineering detail in `idle` mode:* if an earlier dose from today is still `unconfirmed`, SAATHI displays that open dose instead of falsely claiming `"All meds done today!"`.

---

## Chapter 6 — Security, Privacy & Reliability

APNATVA treats family health records like they matter—because they do:

- **Zero hardcoded credentials or fake records** on startup.
- **Strict session & RBAC security** (`HttpOnly`, `SameSite=Lax`, hashed passwords/PINs via Werkzeug, custom `@login_required` & `@role_required` decorators).
- **Multi-tenant elder isolation** (max 3 elders per caregiver) via centralized `get_authorized_elder_id()`.
- **Approval-gated co-caregiver privacy wall:** pending, declined, or removed caregivers receive `403` and zero data.
- **Primary-only destructive actions:** approving/declining join requests, removing co-caregivers, and resetting an elder's unique 4-digit numeric PIN require `role = 'primary'`.
- **Clean error handling & live diagnostics:** custom `404`/`500` pages for browsers, clean JSON errors for `/api/*`, and live health verification at `GET /api/health` (database connectivity + APScheduler status).

---

## Epilogue — One Ordinary Day, Transformed

It is 8:00 AM on a Tuesday.

On the small wooden table beside the teacup, **SAATHI** glows softly: *`Good Morning, ... / Next: Blood Pressure @ 08:00 AM`*.

At 8:00 AM sharp, the IST scheduler quietly activates `due_1`. SAATHI's LED glows solid blue-white with `TIME FOR MED`. No one at the office gets buzzed unnecessarily.

The elder taps **Start Talking** on the calm glowing orb and says in comfortable Hinglish: *"Haan, maine apni subah ki dawai le li."* Behind the scenes, fan noise vanishes in the bandpass filter, Whisper transcribes the Hinglish faithfully, the **Triple-Lock** confirms genuine past tense, SQLite updates in milliseconds, the companion responds warmly aloud without freezing, and SAATHI briefly mirrors `SAATHI SAYS:` on the desk screen before settling peacefully back to the next medicine.

Across town, the caregiver glances at the Command Center between meetings. Adherence ticked up. Their sibling is already logged in as an approved co-caregiver for the evening shift. At 21:00 IST, the grounded nightly summary arrives automatically.

And if one day something truly urgent happens—one tap on **SOS** turns SAATHI's screen sharp inverted white, triggers its urgent beep and blink, raises the unignorable red overlay with siren on every approved caregiver's dashboard, and re-alerts every 3 minutes until a human clicks **Acknowledge**.

No clutter. No fake cheerfulness. No waiting for a miracle app.

Just technology stepping quietly into the background—so **families can stay close**.

---

*Built with care across 8 phases: Foundation & Medicine Reminders · Multilingual Voice Companion · Family Onboarding & Routine · Deterministic Emergency SOS · Proactive Smart Reminders · Co-Caregiver Teams & Grounded Daily Reports · Dashboard Craft, Nightly Automation & Hardening · SAATHI ESP32 Hardware Integration.*
