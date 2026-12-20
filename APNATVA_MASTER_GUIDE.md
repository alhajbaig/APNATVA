# APNATVA (अपनात्व) — Complete Master Documentation & Judge Pitch Guide

> *"Care that feels like family. AI does the coordination. Humans provide the care."*
>
> **APNATVA** (*"warmth, belonging, and being cared for like family"*) is a voice-first, hardware-assisted, multi-agent Elderly Care Coordination platform built for real Indian households — combining a **zero-chatbot hands-free Voice Companion**, a **physical ESP32 + OLED bedside SAATHI node with offline flash alarms**, **deterministic medical safety engines**, **live Speech Emotion Recognition (SER)**, **Prescription OCR**, **Clinical PDF Reports**, and a **Caregiver Command Center**.

---

## Table of Contents

1. [The Problem & Why APNATVA Wins](#1-the-problem--why-apnatva-wins)
2. [Complete Verified Tech Stack](#2-complete-verified-tech-stack)
3. [System Architecture & Modular Folder Map](#3-system-architecture--modular-folder-map)
4. [Deep-Dive Spotlight: The SAATHI Voice Agent (Elderly-First Engineering)](#4-deep-dive-spotlight-the-saathi-voice-agent-elderly-first-engineering)
5. [Live Voice Mood & Stress Detection (Leak-Free 1D-CNN SER)](#5-live-voice-mood--stress-detection-leak-free-1d-cnn-ser)
6. [SAATHI Hardware Node (ESP32 + 128×64 OLED + Offline NVS Alarms)](#6-saathi-hardware-node-esp32--12864-oled--offline-nvs-alarms)
7. [Complete Platform Feature Matrix](#7-complete-platform-feature-matrix)
8. [Database Design & Multi-Tenant Security](#8-database-design--multi-tenant-security)
9. [API Blueprint Reference](#9-api-blueprint-reference)
10. [How to Present to Judges (Winning Pitch Playbook)](#10-how-to-present-to-judges-winning-pitch-playbook)
11. [Judge Q&A Cheat Sheet (Tough Questions, Honest Answers)](#11-judge-qa-cheat-sheet-tough-questions-honest-answers)
12. [Pre-Demo Checklist](#12-pre-demo-checklist)

---

## 1. The Problem & Why APNATVA Wins

### The Real-World Gap in Indian Elder Care
Millions of elderly parents live alone or spend long daytime hours alone while working children manage jobs from another city or office. Existing solutions fail because:

| Existing Approach | Why It Fails Seniors & Families |
|---|---|
| Complex mobile reminder apps | Tiny fonts, nested menus, logins, and ads frustrate older adults. |
| Generic voice chatbots | Require typing/tapping, hallucinate medical facts, miss Hinglish/Hindi, or falsely mark doses taken when an elder says *"I'll take it later."* |
| Cloud-only smart speakers | Go completely silent the moment Wi-Fi or the router drops. |
| Fragmented WhatsApp family groups | Nobody clearly knows whether Dada Ji took his morning BP pill, how many tablets remain, or who is covering the evening shift. |

### The APNATVA Answer
APNATVA wraps **real engineering reliability** in **warm human simplicity**:
- **Zero setup for elders:** The Caregiver sets up the profile once, hands over a simple `APN-XXXX` ID + 4-digit numeric PIN, and everything is ready.
- **Voice-first, zero chatbot UI:** Elders just say **"Hey Saathi"** or tap a single serene glowing orb — and speak naturally in **English, हिंदी, or Hinglish**.
- **Physical bedside presence:** A low-cost **ESP32 + 0.96" OLED + LED + Buzzer** node displays live greetings, next medicines, spoken replies, reminders, and SOS alerts — and **keeps ringing medicine alarms from onboard Flash (NVS) even if Wi-Fi fails**.
- **AI strictly inside safe boundaries:** LLMs handle warm conversation, intent parsing, and report writing. **SOS escalation, reminder retries, stock math, and permission checks are 100% deterministic Python.**
- **Zero hardcoded/demo data:** Clean local SQLite database (`WAL` mode + `PRAGMA foreign_keys = ON`) — every record, alert, chart, and mood log is real.

---

## 2. Complete Verified Tech Stack

| Layer | Technologies Used | Purpose |
|---|---|---|
| **Backend Web Framework** | Python `3.14.4`, `Flask >=3.1.0`, Blueprints architecture | Clean modular routing across 17 isolated blueprints |
| **Security & Auth** | `Werkzeug` password/PIN hashing, HTTP-only SameSite session cookies, role guards, strict ownership checks | Zero cross-family leakage; unique 4-digit numeric elder PINs |
| **Database** | SQLite 3 (`database/apnatva.db`), `WAL` mode, `PRAGMA foreign_keys = ON` | Concurrent safe local reads/writes across Elder, Caregiver & ESP32 tabs |
| **Scheduling & Automation** | `APScheduler >=3.10.4` (`BackgroundScheduler`), `ZoneInfo("Asia/Kolkata")`, `tzdata` | 15-second deterministic reminder/escalation polling + nightly reports |
| **Conversational AI & STT** | `Groq API` (`openai/gpt-oss-20b` chat + `whisper-large-v3-turbo` STT), `python-dotenv` | Ultra-fast multilingual Hindi/Hinglish/English voice understanding & vision OCR |
| **Web Audio & Speech** | Web Audio API (`BiquadFilterNode`, `AnalyserNode`), `MediaRecorder`, Web Speech API (`SpeechRecognition`, `speechSynthesis`), WebGL2 `<SignalOrb />` | Hands-free wake word, noise rejection, live volume-reactive orb, crisp TTS |
| **Speech Emotion Recognition (ML)** | `TensorFlow 2.22.0` / `Keras 3.16.0` (1D-CNN), `librosa 1.1.0`, `soundfile 0.14.0`, `scikit-learn 1.10.0`, `numpy 2.5.5`, `joblib 1.6.0`, `seaborn 0.13.2`, `ffmpeg` | Leak-free acoustic mood & stress detection fused with Hinglish risk keywords |
| **Clinical PDF & Vision OCR** | `ReportLab 5.1.3`, `Matplotlib 3.11.2`, `Pillow 13.0.0`, `difflib`, Groq Vision | Branded clinical PDF doctor reports + Indian prescription OCR scanner |
| **IoT Hardware & Firmware** | **ESP32 DevKit**, **0.96" I2C OLED (SSD1306 128×64)**, **LED**, **Active Buzzer**, Arduino C++ (`WiFi.h`, `HTTPClient.h`, `ArduinoJson`, `Preferences.h` NVS, `Adafruit_GFX`, `Adafruit_SSD1306`) | Physical bedside SAATHI node with 1.5s HTTP polling + offline flash alarm engine |
| **Frontend UI & Motion** | Semantic HTML5/Jinja2, custom editorial CSS design system (`#FFFFFF` / `#F6F7F9` / `#0A0F1C` / `#1E40AF`, `tabular-nums`), GSAP scroll smoothness, custom React Bits-inspired vanilla components (`<SignalOrb />`, `<PillNav />`, `<ActivityRibbon />`, `<CodeSlots />`, `<TimeWheel />`, `<ContextMeter />`, `<Grainient />`) | Calm, Apple-Health-meets-Linear clarity with WCAG-friendly senior contrast |

> **Deliberately Excluded:** Zero DHT11 / temperature / humidity sensor clutter anywhere in the codebase or hardware.

---

## 3. System Architecture & Modular Folder Map

### High-Level System Architecture

```mermaid
flowchart TB
    subgraph ELDER["Elder Experience (Zero Clutter)"]
        EW["Hey Saathi Wake-Word<br/>(hey_saathi_wake.js)"]
        ORB["Hands-Free Voice Companion<br/>(talk.js + WebGL2 SignalOrb)"]
        EUI["Simple Big-Tap UI<br/>Dashboard · Medicines · Schedule · SOS"]
    end

    subgraph HW["SAATHI Bedside Hardware Node"]
        ESP["ESP32 DevKit<br/>(saathi_node.ino)"]
        OLED["0.96&quot; SSD1306 OLED<br/>(128×64 I2C)"]
        ACT["LED (GPIO 2) +<br/>Active Buzzer (GPIO 4)"]
        NVS["Onboard NVS Flash<br/>(12-Med Offline Cache + Clock)"]
    end

    subgraph CARE["Caregiver Command Center"]
        CGUI["Executive Multi-Page Dashboard<br/>Overview · Medicines · Routine · Family · Reports · Analytics"]
        CGV["Ask SAATHI Voice Orb<br/>(caregiver_voice.js)"]
        OCR["Prescription OCR +<br/>Clinical PDF Studio"]
        EWBG["Emotional Well-being<br/>7-Day Mood Card"]
    end

    subgraph BACKEND["APNATVA Modular Flask Backend (17 Blueprints)"]
        API["REST API Layer (routes/)"]
        ORCH["Master Orchestrator<br/>(Triple-Lock Safety Engine)"]
        DET["Deterministic Agents<br/>emergency · medication · routine · escalation · family"]
        LLM["Groq AI Layer<br/>whisper-large-v3-turbo · gpt-oss-20b · Vision"]
        SER["SER Mood Engine<br/>1D-CNN Keras + Keyword Risk Fusion"]
        SCHED["APScheduler (15s IST)<br/>Reminder Ladder &amp; Nightly Reports"]
        DB[("SQLite (WAL + FK ON)<br/>database/apnatva.db")]
    end

    EW -->|"Clean Mic Handoff"| ORB
    ORB -->|"Audio Blob"| API
    ORB -.->|"Non-blocking BG POST"| SER
    EUI --> API
    CGUI --> API
    CGV --> API
    OCR --> API
    ESP <-->|"GET /api/saathi/state?code=APN-XXXX<br/>(every 1.5s)"| API
    ESP --- OLED
    ESP --- ACT
    ESP --- NVS

    API --> ORCH
    API --> DET
    API --> SER
    ORCH --> LLM
    ORCH --> DET
    SCHED --> DET
    DET --> DB
    SER --> DB
    API --> DB
    EWBG --> API
```

### Actual Codebase Structure

```text
APNATVA/
├── app.py                          # Slim Flask app factory, blueprint registration, error handlers, scheduler startup
├── config.py                       # .env loader (Groq keys, models, IST/SQLite paths, secure cookie settings)
├── requirements.txt                # Core Flask, Groq, APScheduler, tzdata dependencies
├── train_emotion_model.py          # Leak-free RAVDESS + CREMA-D 1D-CNN SER training pipeline
├── APNATVA_MASTER_GUIDE.md         # This complete documentation & judge presentation playbook
│
├── agents/                         # 1-file-per-agent clean architecture
│   ├── orchestrator.py             # Triple-Lock anti-false-confirmation & refill-first intent router
│   ├── voice_companion_agent.py    # Natural IST greeting + Groq conversational reply engine
│   ├── prompts.py                  # Multilingual system prompts & language auto-detection (EN/HI/Hinglish)
│   ├── groq_client.py              # Resilient Groq API wrapper (chat + Whisper STT + rate-limit handling)
│   ├── medication_agent.py         # Medicine CRUD, confirm/skip, approval status, stock decrement hook
│   ├── routine_agent.py            # Daily tasks, appointments, voice-created caregiver-approval drafts
│   ├── emergency_agent.py          # 100% deterministic SOS state machine (active → ack → resolved) + 60s dedup
│   ├── reminder_escalation_agent.py# 100% deterministic reminder retry & missed-dose escalation ladder
│   ├── family_coord_agent.py       # Approval-gated co-caregiver linking & shift handovers
│   └── reporting_agent.py          # Grounded AI daily care reports (with deterministic fallback)
│
├── routes/                         # 17 modular Flask Blueprints
│   ├── pages.py                    # HTML views (/, /elderly/*, /caregiver/* dedicated sections)
│   ├── auth.py                     # Caregiver signup/login + Elder APN-XXXX & 4-digit PIN login
│   ├── medicines_api.py            # Medicine CRUD, approve, confirm/skip, undo, Set Pending live sync
│   ├── schedule_api.py             # Routine tasks, appointments & draft approvals
│   ├── talk_api.py                 # /api/talk/greeting, /transcribe, /chat (mirrors reply to ESP32 OLED)
│   ├── wake_alert.py               # POST /api/elderly/no_response_alert (2-attempt safety escalation)
│   ├── mood_detection.py           # POST /api/elderly/mood/analyze & GET /api/caregiver/mood/summary
│   ├── caregiver_api.py            # Multi-elder switcher (max 3), PIN reset, analytics & dashboard data
│   ├── caregiver_voice.py          # Floating Ask SAATHI caregiver voice assistant (separate from elder)
│   ├── emergency_api.py            # SOS trigger, acknowledge, resolve, history
│   ├── reminders_api.py            # Remind Now button, snooze, dismiss, active reminder polling
│   ├── notifications_api.py        # Two-way live caregiver ↔ elder notifications
│   ├── family_api.py               # Co-caregiver join requests (APN-XXXX), approve/decline, handovers
│   ├── pill_refill.py              # Smart pill stock counts, low-stock alerts, voice refill notifications
│   ├── prescription_ocr.py         # Groq Vision Rx scan + Indian shorthand parsing + duplicate check
│   ├── health_report.py            # Branded clinical PDF report generator (ReportLab + Matplotlib)
│   └── saathi_api.py               # ESP32 polling API (/api/saathi/state) + offline schedule & epoch sync
│
├── services/                       # Reusable core infrastructure
│   ├── auth_helpers.py             # Role guards, APN-XXXX & unique 4-digit PIN generator, ownership checks
│   ├── scheduler.py                # APScheduler BackgroundScheduler (15s IST polling + nightly jobs)
│   ├── notifier.py                 # Two-way caregiver & elder notification emitter
│   ├── audit_logger.py             # Complete transparent agent audit trail
│   └── ser_features.py             # Shared 182-dim acoustic extractor (zero training-serving skew)
│
├── database/
│   ├── schema.sql                  # Relational SQLite schema
│   └── db.py                       # Connection helper (WAL + PRAGMA foreign_keys = ON) & safe migrations
│
├── iot/
│   └── saathi_node/
│       └── saathi_node.ino         # ESP32 + SSD1306 128×64 OLED + LED + Buzzer + NVS offline alarm firmware
│
├── models/                         # Saved SER ML artifacts (created by train_emotion_model.py)
│   ├── apnatva_ser_1dcnn.keras     # Trained 1D-CNN Keras model (2.41 MB)
│   ├── ser_scaler.pkl              # Train-only StandardScaler
│   ├── ser_labels.json             # Sorted 5 emotion labels
│   ├── confusion_matrix.png        # Speaker-held-out labeled heatmap
│   └── training_metrics.json       # Exact accuracy, Macro-F1, Weighted-F1 & class-wise F1
│
└── static/js/                      # Zero-framework crisp interactive modules
    ├── talk.js                     # Hands-free Elderly Voice Companion
    ├── hey_saathi_wake.js          # "Hey Saathi" wake-word listener (elderly pages only)
    ├── signal-orb.js               # WebGL2 fluid voice orb reacting live to mic volume
    ├── caregiver_voice.js          # Floating Ask SAATHI FLIP-animated caregiver voice orb
    ├── prescription_ocr.js         # Split-screen Rx OCR scanner modal
    ├── code-slots.js               # Animated 4-digit numeric PIN slots for elder login
    └── activity-ribbon.js, pill-nav.js, time-wheel.js, context-meter.js, grainient.js
```

---

## 4. Deep-Dive Spotlight: The SAATHI Voice Agent (Elderly-First Engineering)

> **This is the heart of APNATVA.** Most voice demos fail in real rooms with fans, slow elderly speech, browser TTS freezes, or dangerous misunderstandings. Every single layer below was engineered specifically so an older adult never has to struggle with technology.

### 4.1 Zero-Chatbot Full-Screen Voice Stage
- **No chat bubbles. No typing box. No send button. No scrolling history.**
- One serene **WebGL2 `<SignalOrb />`** (reacts in real time to live microphone amplitude and switches palette cleanly from cobalt blue `idle/listening/thinking` to calm emerald `speaking`).
- **One crisp caption** below the orb (shows only what is currently being said or heard).
- **One live action pill** when APNATVA genuinely updates SQLite (e.g., `✓ Metformin 500mg marked taken`, `✓ Refill request sent to caregiver`).
- **Big, obvious controls:** Tap **"Start Talking"**, tap the orb anytime to interrupt, or say **"Hey Saathi"** from any elderly page.

### 4.2 Hands-Free `"Hey Saathi"` Wake-Word (`static/js/hey_saathi_wake.js`)
- Works across all elderly pages (`Dashboard`, `Medicines`, `Schedule`, `Talk`) — **strictly excluded from Caregiver pages**.
- Uses continuous Web Speech API (`lang = 'en-IN'`) with **phonetic fuzzy matching** tuned for Indian accents and Devanagari STT variants (`"hey saathi"`, `"hey sathi"`, `"a sathi"`, `"hey saadi"`, `"hey sati"`, `"हे साथी"`, `"हाय साथी"`, `"ओ साथी"`).
- **1.5-second debounce** prevents double triggers; **400ms auto-restart** recovers smoothly from silent browser disconnects.
- **Clean mic handoff:** Completely stops `wakeRecognition` *before* launching `talk.js` so two audio listeners never collide.
- Simple single-tap **"Hey Saathi: ON / OFF"** toggle persisted in `localStorage`.

### 4.3 Noise-Immune Real-Time DSP Audio Gate (`static/js/talk.js`)
Real Indian homes have ceiling fans, TVs, coughs, and background chatter. Instead of trusting raw microphone volume, `talk.js` builds a **multi-stage acoustic gate**:

| Guardrail Layer | Exact Engineering Value | What It Prevents |
|---|---|---|
| **Web Audio Bandpass Filter** | High-pass **`180 Hz`** (`Q=0.9`) + Low-pass **`3000 Hz`** (`Q=0.9`) | Strips low ceiling-fan hum, AC rumble & high-frequency clicks before RMS measurement |
| **Strict Speech Threshold** | `SPEECH_RMS_THRESHOLD = 0.062` (`CONTINUE_RMS_RATIO = 0.85`) | Stops distant chatter, breathing & taps from triggering recording |
| **Sustained Onset Gate** | `CONTINUOUS_SPEECH_MS = 380 ms` | Ignores sudden spikes, claps, door slams, or coughs |
| **Natural Elderly Pause Detection** | `END_OF_SPEECH_PAUSE_MS = 1350 ms` | Gives elders unhurried room to breathe mid-sentence without cutting them off |
| **Minimum Utterance Validation** | `MIN_SPEECH_DURATION_MS = 450 ms`, `MIN_AUDIO_BYTES = 5500` | Discards micro-bursts before ever calling Groq Whisper |
| **Whisper Hallucination Blocklist** | Rejects `"thank you for watching"`, `"subscribe"`, `"hmm"`, `"um"`, `"subtitles"`, single filler words — **while whitelisting core commands** (`haan`, `nahi`, `yes`, `help`, `sos`, `madad`, `bachao`, `ruko`, `namaste`) | Eliminates ghost transcripts in quiet rooms |

### 4.4 Rock-Solid Multilingual Speech Synthesis (Zero Mid-Sentence Freezes)
- **Known Chrome/Windows Bug Fixed:** Removed `speechSynthesis.pause()` / `resume()` keep-alive intervals that permanently deadlock `hi-IN` Indian voices on Windows Chrome/Edge.
- **Sentence-Chunked Speech (`<= 140 chars`):** Long replies are split cleanly on `. । ? !` boundaries so voices never hang or truncate.
- **Global GC Anchor:** Keeps `window.__activeUtterance = utterance` alive so Chromium never garbage-collects an utterance mid-sentence.
- **Safe Recovery:** Prefers local OS voices (`localService`) and retries cleanly without pinning a broken voice if `onerror` fires fast.
- **Strict Echo Lock:** `650 ms` cooldown after TTS finishes before reopening the mic so SAATHI **never listens to or interrupts itself**.

### 4.5 Warm Context-Aware Conversations & Auto Language Mirroring
- **IST Time-Aware Greeting:** Opening the companion immediately greets the elder by their real respectful name (`"<First Name> Ji"` / `"जी"`) according to `Asia/Kolkata` time (*Morning / Afternoon / Evening / Night*) and mentions pending medicine if due.
- **Instant Language Mirroring:** Detects whether the elder spoke **English, हिंदी (Devanagari), or Hinglish** and responds naturally in that exact language.
- **Live SQLite Snapshot ("Sab Pata Hona Chahiye"):** Every LLM turn receives a concise real-time JSON snapshot of:
  - Current IST date, day & exact time (*"aaj kya din hai?"*, *"kitne baje hain?"*)
  - Today's medicines (`taken` / `pending` / `skipped` + dosage + remaining stock)
  - Today's tasks & appointments
  - Active SOS status & latest caregiver note / handover
  - Last **8 turns of conversation history** for natural follow-ups
- **OLED Live Mirroring:** Every short spoken reply is pushed to `LATEST_VOICE_TEXT[elderly_id]` (`15s` TTL) so the **physical ESP32 OLED displays what SAATHI just said**!

### 4.6 Triple-Lock Anti-False-Confirmation Engine (`agents/orchestrator.py`)
In elder care, **falsely marking a missed BP pill as "taken" is dangerous.** APNATVA solves this with three independent locks:

1. **Lock 1 — Structured LLM Classification (`temp = 0.2`):** Requires explicit JSON proof (`is_past_completed_action: true`) before treating an utterance as completed.
2. **Lock 2 — Deterministic Future / Delay / Negation Guard:** Regex & phrase rules hard-block phrases like *"Main 5 minute mein dawai lunga"*, *"baad mein khaunga"*, *"I will take it soon"*, *"abhi nahi li"*.
3. **Lock 3 — Pre-Write Database Gate:** Even if the LLM misclassifies, Python checks `!is_future_or_negated` AND explicit past-tense consumption proof before updating SQLite.

### 4.7 Refill-Before-Taken Intent Priority Guard
Real-world bug caught & eliminated:
- When an elder says *"Alhaj ko batao meri Dolo dawai khatam ho gayi hai"*, naive keyword bots match `"dawai"` + `"ho gayi"` and falsely mark the medicine as taken!
- APNATVA enforces **strict refill-first priority**: out-of-stock / inform-caregiver phrases (`khatam`, `nahi bachi`, `kam bachi`, `refill`, `manga`, `bata do`, `bhej`, `out of stock`, `running low`, `empty`, `finished`) **always** route to `notify_caregiver_refill`, leave `last_taken_status` untouched, and instantly send a real `refill_request` alert to all approved caregivers!

### 4.8 2-Attempt No-Response Safety Escalation (Built Into Live Voice)
What if an elder taps "Start Talking" (or says "Hey Saathi"), falls dizzy, and goes silent?
1. Mic opens → **`3,000 ms` silence** → **Gentle Nudge #1** (*"Aap sun rahe hain? Kuch chahiye?"*)
2. Still silent for **`3,000 ms`** → **Careful Warning Nudge #2** (*checks in clearly and warns caregiver alert will be sent*)
3. Final **`4,000 ms` window** with no response → Automatically triggers **`POST /api/elderly/no_response_alert`**, calling the **exact same deterministic `emergency_agent.trigger_sos()` pipeline** — lighting up the Caregiver Command Center red overlay AND ringing the ESP32 **SAATHI** buzzer! (With a 5-minute cooldown so it never spams.)

### 4.9 Companion for Caregivers Too: `Ask SAATHI` (`caregiver_voice.js`)
- A sleek floating **68px WebGL2 `<SignalOrb />`** right on the Caregiver Dashboard.
- Smooth FLIP spring-upward center-stage animation on click.
- **Explicit language lock pill** (`[English | हिंदी | Hinglish]`) so it never randomly switches languages.
- Continuous hands-free loop with `8s` idle guard.
- Answers real SQLite status queries cleanly (explicitly separated `today_medicines_taken`, `today_medicines_pending`, `today_medicines_skipped`), adds notes/reminders, and updates **medicine stock counts** (`update_medicine_stock`) purely by voice!

---

## 5. Live Voice Mood & Stress Detection (Leak-Free 1D-CNN SER)

Every time the elder speaks in `/elderly/talk`, APNATVA fires a **non-blocking background request** (`fetch('/api/elderly/mood/analyze').catch(() => {})`) that **never delays STT, TTS, wake-word, or refill flows** — and silently watches for hidden emotional distress or physical symptoms.

### Shared Feature Extractor (`services/ser_features.py`) — Zero Training-Serving Skew
Both training and live Flask inference import the exact same deterministic function:
- Resample mono to **`22,050 Hz`**, trim silence (`top_db=25`), center-crop/pad to **`3.0s` (`66,150` samples)**, safe peak-normalize.
- **182-dim `float32` vector:** `MFCC (40)` + `Chroma STFT (12)` + `Mel Spectrogram dB (128)` + `Zero-Crossing Rate (1)` + `RMS Energy (1)`.

### Leak-Free Training Pipeline (`train_emotion_model.py`)
- **Datasets:** **RAVDESS** (`1,440` unique clips; `1,440` exact mirror duplicates automatically detected & ignored) + **CREMA-D** (`6,039` clips) = **`7,479` unique valid clips across `98` actors** (`0` corrupt wavs).
- **5 Care-Focused Emotion Classes:** `anxious_fear` (`1,224`), `calm` (`1,170`), `happy` (`1,415`), `sad_lonely` (`1,222`), `stressed_angry` (`2,448`).
- **Zero Data Leakage:**
  - `GroupShuffleSplit(test_size=0.20, random_state=42)` grouped by prefixed `actor_id` (`RAV_` / `CRE_`) **before** any scaling or augmentation (**`78` train actors / `20` test actors, `0` overlap**).
  - Inner validation split for `EarlyStopping` / `ReduceLROnPlateau` is **also speaker-disjoint** (never peeks at test!).
  - **Train-ONLY augmentation** (SNR-scaled Gaussian noise, pitch shift `±1.5` semitones, time stretch `0.92x`/`1.08x`) expands training from `5,964` → **`23,856` samples**, while test stays **100% clean (`1,515` clips)**.
  - Balanced class weights compensate for `stressed_angry` combining angry + disgust.
- **1D-CNN Architecture (`TensorFlow 2.22` / `Keras 3.16`):**
  `Conv1D(256,5) → BN → MaxPool(2) → Dropout(0.3) → Conv1D(128,5) → BN → MaxPool(2) → Dropout(0.3) → Conv1D(64,3) → GlobalAvgPool1D → Dense(64) → Dropout(0.3) → Softmax(5)`.
- **Verified Held-Out Speaker-Independent Metrics** (`models/training_metrics.json`):
  - **Accuracy:** `44.49%` (`0.4449`) | **Macro-F1:** `0.4340` | **Weighted-F1:** `0.4444`
  - **Class-wise F1:** `stressed_angry: 0.5000`, `sad_lonely: 0.4659`, `calm: 0.4530`, `happy: 0.4245`, `anxious_fear: 0.3265`
  - *(Why honesty matters to judges: random-split SER papers report inflated 85–90% by leaking the same actor's voice into train and test. Our speaker-disjoint score is strictly honest — and that's exactly why we fuse acoustic emotion with curated Hinglish/Hindi clinical keywords!)*
  - *(Note: An initial `MLPClassifier` benchmark on the same held-out actors scored `47.19%` accuracy / `0.4511` macro-F1, showing strong potential for future architecture tuning with 2D spectrogram CNNs.)*

### Audio + Hinglish/Hindi Text Risk Fusion (`routes/mood_detection.py`)
- **High-risk keywords:** `"chakkar"`, `"saans"`, `"dard"`, `"seene"`, `"behosh"`, `"gir gaya"`, `"gir gayi"`, `"chest pain"`, `"dizzy"`, `"breathless"`.
- **Medium-risk keywords:** `"neend nahi"`, `"akela"`, `"udaas"`, `"ghabrahat"`, `"thakan"`, `"dard ho raha"`, `"tension"`, `"lonely"`, `"tired"`, `"anxious"`, `"sad"`.
- **Decision rule:**
  - **`high`:** high-risk keyword present **OR** (`anxious_fear`/`stressed_angry` with confidence `≥ 0.72`).
  - **`medium`:** medium-risk keyword present **OR** (`sad_lonely`/`anxious_fear`/`stressed_angry` with confidence `≥ 0.50`).
  - **`low`:** otherwise.
- **Caregiver Well-being Card:** `GET /api/caregiver/mood/summary?days=7` flags `wellbeing_alert: true` whenever negative moods dominate or `high` risk appears across **`≥ 2` distinct days in the last 3 days**.

---

## 6. SAATHI Hardware Node (ESP32 + 128×64 OLED + Offline NVS Alarms)

The **SAATHI bedside node** gives the elder a calm, screen-independent physical companion sitting right beside their medicine box or bed.

### Hardware Bill of Materials & Exact Pinout

| Component | ESP32 Pin | Notes |
|---|---|---|
| **0.96" I2C OLED (SSD1306, 128×64, `0x3C`)** | `SDA → GPIO 21`, `SCL → GPIO 22`, `VCC → 3.3V`, `GND → GND` | Crisp dual-line display for greetings, meds, voice & SOS |
| **Status LED (+)** | `GPIO 2` (via `220Ω` resistor to `GND`) | Mirrors built-in LED for silent visual cues |
| **Active Buzzer (+)** | `GPIO 4` (negative to `GND`) | Distinct patterns for SOS vs. offline medicine alarms |

*Total estimated hardware cost: ultra-affordable (~₹450–₹600 / ~$6–$8 USD).*

### Strict 5-Level Priority State Machine (`GET /api/saathi/state?code=APN-XXXX`, polled every `1.5s`)

| Priority | Mode | Trigger Source | OLED Display | LED | Buzzer |
|---|---|---|---|---|---|
| **1 (Highest)** | `sos` | Active row in `emergency_alerts` | `EMERGENCY SOS` / `Alert Sent!` | Fast blink (`blink_fast`) | **ON** |
| **2** | `reminder` | Active row in `reminder_events` | `TIME FOR MED` / `<Med Name>` | Solid (`solid`) | Off |
| **3** | `voice` | Recent Voice Companion reply (`15s` TTL) | `SAATHI SAYS:` / `<Reply text>` | Off | Off |
| **4** | `notification` | New unread elder notification (`10s` TTL) | Caregiver alert title & short text | Single blink (`blink_once`) | Off |
| **5 (Default)** | `idle` | IST time-based calm ready state | `<Greeting>, <First Name>` / `Next: <Med> @ <HH:MM>` | Off | Off |

### Killer Demo Feature: Offline Fallback + Local NVS Flash Alarm Engine
What if the home Wi-Fi drops or the server laptop is turned off?
1. Every successful online poll includes three additive fields:
   - `"server_epoch"` (UTC Unix time integer — **no external NTP server required**, works even on isolated phone hotspots!)
   - `"tz_offset": 19800` (IST `+05:30`)
   - `"schedule"`: today's approved medicines (up to **12 meds**).
2. The ESP32 persists the schedule automatically into onboard **Non-Volatile Storage (`Preferences` NVS Flash)** so it even survives power cuts!
3. After **3 consecutive failed polls**, SAATHI switches seamlessly into **Offline Fallback Mode**:
   - Keeps ticking IST time accurately in RAM from the last synced epoch.
   - Displays the next upcoming cached medicine on the OLED.
   - The exact minute a dose is due, fires a **non-blocking 2-minute local double-pulse alarm** on the OLED, LED, and buzzer — **with zero internet required**!

---

## 7. Complete Platform Feature Matrix

| Pillar | What It Does | Caregiver Benefit | Elder Benefit |
|---|---|---|---|
| **Caregiver-First Onboarding** | One-time wizard creates caregiver + elder + initial meds/tasks, outputting `APN-XXXX` + unique 4-digit numeric PIN (`<CodeSlots />` animation) | Complete setup in 2 minutes | Zero typing/signup confusion |
| **Multi-Elder Switcher (Max 3)** | One caregiver manages up to 3 strictly isolated elder profiles (e.g., Dada Ji, Dadi Ji, Nana Ji) | One login for the whole family | Profiles, meds & voice never mix |
| **Smart Medicine Reminders & Escalation** | APScheduler (15s IST) deterministic ladder + instant **"Remind Medicine Now"** button + **"Set Pending"** live 5s sync | Instant remote nudge & amber missed-dose banner | Calm large-card reminders with one-tap Taken / Skip / Snooze |
| **Autonomous Smart Pill Refill** | Tracks `stock_count` & `low_stock_threshold`; auto-decrements on Taken; proactive low-stock voice prompt & caregiver refill alert | Never runs out of BP/sugar pills unexpectedly | Just says *"Dolo khatam ho gayi"* |
| **Two-Way Live Notifications** | Instant caregiver quick notes + preset pills delivered with a soft chime to the elder's screen in `<5s` | Reassurance from the office | Feels connected, never alone |
| **Unignorable Emergency SOS** | 100% deterministic `active → acknowledged → resolved` state machine, 60s dedup guard, full-screen caregiver modal + siren + ESP32 buzzer | Cannot be accidentally missed | One tap (or voice SOS / 2x no-response) gets immediate help |
| **Family Co-Caregivers & Shift Handovers** | Standalone caregiver signup + approval-gated join via `APN-XXXX` (requester sees **zero data** until Primary clicks Approve) + team shift notes | Coordinates siblings/nurses with zero duplicate profiles | One consistent routine |
| **Prescription OCR Studio** | Upload/photo a prescription → Groq Vision parses Indian Rx shorthand (`BD`, `TDS`, `OD`, `HS`) + `difflib` duplicate check → split-screen review modal | Converts paper prescriptions to live schedules in seconds | Fewer manual typing errors |
| **Clinical PDF Doctor Reports** | Branded multi-section PDF (7d / 30d / 90d) with adherence charts (`ReportLab` + `Matplotlib`) | Print or WhatsApp straight to the doctor | Data-backed checkups |
| **Grounded AI Daily Care Reports** | Automated nightly summary grounded strictly in SQLite logs (deterministic fallback if LLM offline) | Daily peace-of-mind digest | Nothing fabricated |
| **Live Voice Mood & Stress Detection** | 1D-CNN SER + Hinglish/Hindi symptom keyword fusion + 7-day **Emotional Well-being** card | Spots loneliness, sadness, or hidden pain early | Passive care just by talking naturally |
| **Executive Redesign & Analytics** | Dedicated sidebar pages (`Overview`, `Medicines`, `Schedule`, `Family`, `Reports`, `Analytics`, `Notifications`, `Access`), interactive `<ActivityRibbon />`, real Audit Log | Zero clutter, instant scanning | Calm, warm, trustworthy branding |

---

## 8. Database Design & Multi-Tenant Security

### SQLite Tables (`database/apnatva.db` — `WAL` Mode, `PRAGMA foreign_keys = ON`)
1. `users` (both roles, unique `login_code`, hashed passwords/4-digit PINs)
2. `elderly_profiles` (`primary_caregiver_id`, medical notes, emergency contact, nudge/escalate delays)
3. `caregivers` (linked caregiver profiles & relationships)
4. `elder_caregivers` (approval-gated co-caregiver access table: `pending` / `approved` / `declined`)
5. `medication_schedules` (approved/draft doses + `stock_count`, `low_stock_threshold`, `refill_alerted`)
6. `tasks` (daily routine tasks + approval drafts)
7. `appointments` (doctor visits & schedules)
8. `emergency_alerts` (SOS state machine log)
9. `reminder_events` (APScheduler active/snoozed/missed/escalated reminders)
10. `notifications` (two-way `recipient_role`: `'caregiver'` or `'elderly'`)
11. `caregiver_handovers` (family shift notes)
12. `daily_reports` (grounded daily care summaries)
13. `agent_activity_logs` (complete transparent audit trail)
14. `mood_logs` (additive SER emotion, confidence, risk level, text signal, truncated snippet)
15. *(Legacy unused `sensor_readings` table tolerated cleanly without crashes; zero active sensor code.)*

### Security Guarantees
- **Zero hardcoded credentials or demo accounts.**
- **Strict ownership enforcement:** Every caregiver API validates via `get_authorized_elder_id()` / `caregiver_owns_elder()`, returning `403 Forbidden` on any cross-family access attempt.
- **Approval-gated privacy:** A co-caregiver who requests to join via `APN-XXXX` sees **zero medical records, schedules, alerts, or mood logs** until the Primary Caregiver explicitly clicks **Approve**.
- **Server-side secrets only:** `GROQ_API_KEY` never leaves `.env` / Flask.
- **Honest error handling:** Failed DB/network actions return genuine HTTP error codes — never fake success messages.

---

## 9. API Blueprint Reference

| Blueprint | Key Endpoints | Auth |
|---|---|---|
| `talk_api` | `GET /api/talk/greeting`, `POST /api/talk/transcribe`, `POST /api/talk/chat` | Elderly session |
| `wake_alert` | `POST /api/elderly/no_response_alert` | Elderly session |
| `mood_detection` | `POST /api/elderly/mood/analyze`, `GET /api/caregiver/mood/summary` | Login / Caregiver (`403` isolated) |
| `saathi_api` | `GET /api/saathi/state?code=APN-XXXX` | Device code (read-only) |
| `emergency_api` | `POST /api/sos/trigger`, `POST /api/sos/<id>/ack`, `POST /api/sos/<id>/resolve` | Elder / Caregiver |
| `medicines_api` | `GET/POST /api/medicines`, approve, respond, undo, pending toggle | Role-guarded |
| `pill_refill` | Stock update, refill reset, low-stock proactive alert check | Role-guarded |
| `reminders_api` | Remind Now, active reminders, snooze, escalate | Role-guarded |
| `caregiver_voice` | `POST /api/caregiver/voice/transcribe`, `POST /api/caregiver/voice` | Caregiver session |
| `prescription_ocr` | `POST /api/caregiver/prescription/scan`, `/confirm` | Caregiver session |
| `health_report` | `GET /api/caregiver/report/pdf?days=30` | Caregiver session |
| `family_api` | Co-caregiver join requests, approve/decline, shift handovers | Caregiver session |
| `notifications_api` | Two-way live notification feed & mark read | Role-guarded |

---

## 10. How to Present to Judges (Winning Pitch Playbook)

### Golden Rule for Judges
**Do NOT read a feature list.** Lead with *one emotional story*, then prove **four unforgettable live moments** using:
1. **Laptop** → Caregiver Command Center
2. **Phone / 2nd Window** → Elderly Voice Companion (`<SignalOrb />`)
3. **Table Centerpiece** → **Physical ESP32 + 0.96" OLED SAATHI Node** (powered up right in front of the judges!)

---

### The 3-Minute Live Stage Demo Choreography

#### Beat 1 — The Hook (`0:00 – 0:25`)
> *"Meet a problem every Indian family knows. Your parents are at home. You are at work. You install a reminder app — they can't read the tiny buttons. You buy a smart speaker — it fails the moment Wi-Fi drops, and it doesn't know if a missed BP pill was actually taken. That's why we built **APNATVA** — warmth, belonging, and care — combining a hands-free AI Voice Companion, a ₹500 bedside OLED hardware node, and deterministic safety engines."*

#### Beat 2 — Live Voice Agent + OLED Mirroring (`0:25 – 1:15`) — *First WOW Moment!*
1. Point at the **ESP32 OLED** on the table showing `Good Afternoon, <Name>` + `Next: <Med> @ <Time>`.
2. On the Elder screen, say **"Hey Saathi"** (or tap the glowing `<SignalOrb />`).
3. Speak naturally in **Hinglish**:
   - **Say #1 (Triple-Lock Demo):** *"Main dawai 5 minute mein lunga."*
     - **Point out to judges:** *"Watch closely — APNATVA understands future tense! It refuses to falsely mark the medicine taken. Look at the Caregiver dashboard: still Pending!"*
   - **Say #2 (Refill-First Demo):** *"Caregiver ko batao meri Dolo khatam ho gayi hai."*
     - **Point out:** *"It didn't fall for 'ho gayi' — it sent a live refill alert instead of marking taken!"*
   - **Say #3 (OLED Live Mirror + Mood Check):** *"Aaj thoda akela aur thakan lag raha hai."*
     - **Point at the OLED:** *"SAATHI's reply mirrors live onto the bedside OLED screen — AND in the background, our leak-free 1D-CNN Speech Emotion Recognition model silently fused voice tone with Hinglish keywords and updated the caregiver's Emotional Well-being card!"*

#### Beat 3 — Caregiver Command Center + Powerhouse Features (`1:15 – 2:00`) — *Second WOW Moment!*
1. Switch to the **Caregiver Dashboard** on the projector:
   - Show the live **Refill Alert**, **Emotional Well-being card**, and **Remind Medicine Now** button.
   - Click **Remind Medicine Now** → instantly watch the **ESP32 OLED flip to `TIME FOR MED` and the LED turn solid!**
   - Briefly show **Prescription OCR** (`Scan Prescription`) and **Download Doctor Report (PDF)** (clinical-grade one-click export!).
   - Click the floating **Ask SAATHI** caregiver orb and ask: *"Aaj kaun kaun si dawai li gayi?"*

#### Beat 4 — Emergency SOS + Offline Hardware Proof (`2:00 – 2:45`) — *Showstopper Finale!*
1. Trigger **SOS** (either tap the Elder SOS button OR describe the 2-attempt no-response auto-escalation).
   - **Unignorable red modal + siren** erupts on the Caregiver screen.
   - **Simultaneously**, the **ESP32 OLED flashes `EMERGENCY SOS`**, LED blinks fast, and **buzzer rings!**
   - Click **Acknowledge** → buzzer silences cleanly!
2. **Pull the Wi-Fi / Hotspot off** (or describe the 3-fail threshold):
   - *"Most IoT projects die right here when Wi-Fi drops. Watch SAATHI — it synced its IST clock and today's 12-medicine schedule into onboard Flash (NVS). Even with ZERO internet, your parents' medicine alarm still rings on time!"*

#### Beat 5 — The Closer (`2:45 – 3:00`)
> *"Zero hardcoded data. Strict multi-family privacy. Honest speaker-disjoint ML. Offline-resilient ₹500 hardware. Because AI should do the coordination — so humans can provide the care. This is APNATVA."*

---

### Ready-to-Speak Hinglish Pitch Script (3–4 Minutes)

> *"Namaste judges. Har Indian family ka ek common darr hota hai — jab hum office ya doosre shehar mein hote hain, kya humare parents ne time par dawai li? Unki tabiyat kaisi hai? Agar ghar ka Wi-Fi chala jaye toh kya hoga?*
>
> *Traditional apps mein chhote buttons aur complex menus hote hain jo elders use nahi kar pate. Generic chatbots kabhi-kabhi galat samajh lete hain — jaise agar Papa bolein **'main dawai 5 minute mein lunga'**, toh normal bot use **taken** mark kar deta hai.*
>
> *Isi problem ko solve karne ke liye humne banaya hai **APNATVA** — ek voice-first, hardware-connected Elderly Care platform.*
>
> *Yahan elderly user ko koi app seekhne ki zaroorat nahi hai. Sirf **'Hey Saathi'** bolo ya is glowing **Voice Orb** par tap karo. Ismein **180Hz–3000Hz bandpass filter** laga hai, isliye pankhe aur room noise ko ye completely ignore karta hai. Aur ye automatically ussi language mein jawab deta hai jisme elder baat kare — English, Hindi ya Hinglish.*
>
> *Safety ke liye humne **Triple-Lock Engine** banaya hai. *(Live demo: 'Main dawai 5 minute mein lunga')* Dekhiye — isne future tense pakad liya, dawai ko taken mark nahi kiya. Aur jab bola **'Dolo khatam ho gayi'**, toh isne galti se taken mark karne ke bajaye caregiver ko live **refill alert** bhej diya!*
>
> *Saath hi, jab bhi elder baat karte hain, background mein hamara **leak-free 1D-CNN Speech Emotion Recognition model** — jo humne **RAVDESS + CREMA-D** par bina actor leakage ke train kiya hai — aur Hinglish distress keywords ko fuse karke **Emotional Well-being** track karta hai, bina conversation ko ek millisecond bhi slow kiye.*
>
> *Aur ye hai hamara **SAATHI ESP32 Hardware Node** — sirf lagbhag ₹500 ka bedside companion with a **128×64 OLED screen**, LED aur buzzer. Jaise hi caregiver **Remind Medicine Now** dabata hai, OLED par medicine dikh jaati hai. Voice replies bhi live mirror hote hain. Emergency SOS pe laptop pe red unignorable overlay aata hai AUR hardware ka buzzer + fast-blinking LED bajne lagta hai! Sabse badi baat — agar **Wi-Fi band bhi ho jaye**, ye onboard **NVS Flash memory** mein 12 medicines aur synced IST time save rakhta hai aur bina internet ke bhi local alarm bajata hai!*
>
> *Caregiver ke liye bhi sab kuch ek clean Command Center mein hai — up to **3 elders** per account, approval-gated co-caregiver sharing, **Prescription OCR**, one-click **Clinical PDF Doctor Report**, aur floating **Ask SAATHI** voice assistant. Zero hardcoded data, 100% real SQLite, deterministic safety logic.*
>
> *Kyunki technology ka kaam hai coordination karna — aur care hamesha family karti hai. Thank you!"*

---

## 11. Judge Q&A Cheat Sheet (Tough Questions, Honest Answers)

| Likely Judge Question | Crisp, Winning Answer |
|---|---|
| **"Why is your SER accuracy ~44.5% instead of 85–90%?"** | *"Great question — and we're proud to report an **honest, strictly leak-free score**. Many repos report 85–90% because they randomly split clips from the **same actor** into train and test. We ran `GroupShuffleSplit` by `actor_id` (78 train / 20 completely unseen test actors, zero overlap) AND even used a speaker-disjoint inner validation split. On top of acoustic tone, we fuse curated Hindi/Hinglish clinical keywords (`chakkar`, `saans`, `akela`, `thakan`) and look for multi-day patterns across 3 days so caregivers get reliable early warnings without false panic."* |
| **"What if the LLM hallucinates or marks the wrong medicine taken?"** | *"LLMs never hold safety authority in APNATVA. SOS escalation, reminder retry ladders, stock math, and permission checks are **100% deterministic Python**. For voice confirmations, our **Triple-Lock Engine** pairs strict JSON classification with deterministic future/negation/refill-first Python guards before any SQLite write."* |
| **"What happens when the elderly person's Wi-Fi drops?"** | *"Every online poll returns `server_epoch` (no external NTP needed), IST offset, and up to 12 approved medicines. The ESP32 persists them in onboard **NVS Flash (`Preferences`)**. After 3 missed polls, it enters offline fallback mode and rings local double-pulse alarms right on schedule with zero internet."* |
| **"Can a random family member spy on Dada Ji using his `APN-XXXX` ID?"** | *"Never. Co-caregiver access is strictly **approval-gated**. Requesting access via `APN-XXXX` creates a `pending` row — the requester sees **zero** medicines, tasks, alerts, or mood logs until the Primary Caregiver explicitly clicks **Approve**. All APIs return `403 Forbidden` otherwise."* |
| **"How does it handle Indian accents & noisy Indian homes?"** | *"Groq's `whisper-large-v3-turbo` handles Hindi, English, and code-switched Hinglish naturally. On the browser side, we filter mic audio through a `180Hz–3000Hz` bandpass filter, enforce a strict `0.062` RMS threshold + `380ms` continuous speech gate, and filter known Whisper hallucinations — while whitelisting urgent commands like `help`, `sos`, `madad`, `bachao`, `haan`, and `nahi`."* |
| **"Why not use a Raspberry Pi instead of ESP32?"** | *"Cost, power, and reliability. An ESP32 + 0.96\" OLED + LED + buzzer costs ~₹500, boots in under a second, runs cleanly on a simple USB adapter, stores schedules in persistent NVS Flash, and has zero SD-card corruption risk — making it actually deployable across everyday Indian homes."* |
| **"What happens if an elder says 'Hey Saathi', feels dizzy, and stops replying?"** | *"Our 2-attempt no-response safety ladder catches it: `3s` silence → gentle nudge #1 → `3s` silence → warning nudge #2 → final `4s` window → automatic `POST /api/elderly/no_response_alert`, which fires the exact same deterministic SOS pipeline to both the Caregiver Command Center and the ESP32 buzzer."* |

---

## 12. Pre-Demo Checklist

- [ ] Laptop server running (`.\.venv\Scripts\python.exe app.py`) on `0.0.0.0:5000` with `GROQ_API_KEY` set in `.env`.
- [ ] Phone/second browser window connected to same Wi-Fi/hotspot and logged into the **Elder account** (`APN-XXXX` + 4-digit PIN).
- [ ] **Caregiver Dashboard** open on laptop/projector with browser audio unmuted (for SOS siren).
- [ ] **ESP32 `saathi_node.ino`** flashed with current laptop LAN IP, Wi-Fi/hotspot credentials, and the exact same `ELDER_CODE` (`APN-XXXX`).
- [ ] Verify OLED shows `Good <TimeOfDay>, <FirstName>` and next scheduled medicine before calling judges over.
- [ ] Have one medicine with `stock_count` set (e.g., `2` or `3`) and one medicine `pending` so you can demonstrate **Triple-Lock**, **Refill-First**, **Remind Medicine Now**, **Mood Detection**, **SOS**, and **Offline NVS fallback** seamlessly in under 3 minutes.
- [ ] Confirm `models/apnatva_ser_1dcnn.keras`, `ser_scaler.pkl`, `ser_labels.json`, and `confusion_matrix.png` exist (keep `confusion_matrix.png` handy in case a judge asks about ML evaluation!).

---

*Built with warmth, rigor, and zero shortcuts — **APNATVA (अपनात्व)**.*
