-- APNATVA (अपनात्व) — Phase 1 Full 11-Table Relational SQLite Schema
-- Foreign keys are enforced per connection via PRAGMA foreign_keys = ON.

PRAGMA foreign_keys = ON;

-- 1. Core Users (Elderly residents, family caregivers, admins)
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    login_code TEXT UNIQUE COLLATE NOCASE, -- Friendly unique elderly login ID (e.g. APN-XXXX)
    password_hash TEXT NOT NULL,
    phone TEXT,
    role TEXT NOT NULL CHECK (role IN ('elderly', 'caregiver', 'admin')),
    language_pref TEXT NOT NULL DEFAULT 'hinglish' CHECK (language_pref IN ('english', 'hindi', 'hinglish')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 2. Elderly Profiles
CREATE TABLE IF NOT EXISTS elderly_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE,
    primary_caregiver_id INTEGER, -- 1-to-many owner link (users.id of caregiver, max 3 elders)
    display_name TEXT NOT NULL,
    age INTEGER CHECK (age IS NULL OR (age >= 0 AND age <= 130)),
    blood_group TEXT,
    location TEXT,
    medical_conditions TEXT,
    allergies TEXT,
    mobility_notes TEXT,
    daily_routine_notes TEXT,
    emergency_contact_phone TEXT,
    nudge_delay_mins INTEGER NOT NULL DEFAULT 5,
    escalate_delay_mins INTEGER NOT NULL DEFAULT 10,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'away', 'hospitalized', 'inactive')),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (primary_caregiver_id) REFERENCES users (id) ON DELETE SET NULL
);

-- 3. Caregivers
CREATE TABLE IF NOT EXISTS caregivers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    elderly_id INTEGER NOT NULL,
    relationship TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0, 1)),
    can_approve_meds INTEGER NOT NULL DEFAULT 1 CHECK (can_approve_meds IN (0, 1)),
    availability_status TEXT NOT NULL DEFAULT 'available' CHECK (availability_status IN ('available', 'busy', 'on_call', 'offline')),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (user_id, elderly_id),
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE CASCADE
);

-- 4. Care Coordination Tasks
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER NOT NULL,
    assigned_caregiver_id INTEGER,
    title TEXT NOT NULL,
    description TEXT,
    category TEXT NOT NULL DEFAULT 'general',
    priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
    due_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('draft', 'pending', 'in_progress', 'completed', 'cancelled')),
    completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE CASCADE,
    FOREIGN KEY (assigned_caregiver_id) REFERENCES caregivers (id) ON DELETE SET NULL
);

-- 5. Medication Schedules (Feature 1 — Live)
CREATE TABLE IF NOT EXISTS medication_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER NOT NULL,
    approved_by_caregiver_id INTEGER,
    medication_name TEXT NOT NULL,
    dosage TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT 'Daily Care',
    scheduled_time TEXT NOT NULL, -- 24h HH:MM for chronological sorting
    scheduled_time_label TEXT NOT NULL, -- Human-friendly e.g. 08:00 AM
    frequency TEXT NOT NULL DEFAULT 'Daily',
    instructions TEXT NOT NULL,
    instructions_hi TEXT,
    instructions_hinglish TEXT,
    approval_status TEXT NOT NULL DEFAULT 'pending' CHECK (approval_status IN ('approved', 'pending')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    last_taken_status TEXT NOT NULL DEFAULT 'unconfirmed' CHECK (last_taken_status IN ('unconfirmed', 'confirmed', 'skipped')),
    last_taken_at TEXT,
    last_note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (elderly_id, medication_name, scheduled_time),
    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE CASCADE,
    FOREIGN KEY (approved_by_caregiver_id) REFERENCES caregivers (id) ON DELETE SET NULL
);

-- 6. Medical Appointments (Phase 3 preview)
CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER NOT NULL,
    caregiver_id INTEGER,
    doctor_name TEXT NOT NULL,
    specialty TEXT NOT NULL,
    clinic_name TEXT,
    appointment_at TEXT NOT NULL,
    notes TEXT,
    status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN ('draft', 'scheduled', 'confirmed', 'completed', 'cancelled', 'rescheduled')),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE CASCADE,
    FOREIGN KEY (caregiver_id) REFERENCES caregivers (id) ON DELETE SET NULL
);

-- 7. Emergency Alerts (Phase 4 preview)
CREATE TABLE IF NOT EXISTS emergency_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER NOT NULL,
    resolved_by_caregiver_id INTEGER,
    alert_type TEXT NOT NULL CHECK (alert_type IN ('sos_button', 'fall_detected', 'missed_critical_med', 'vital_anomaly', 'manual')),
    source TEXT NOT NULL DEFAULT 'web_ui',
    severity TEXT NOT NULL DEFAULT 'high' CHECK (severity IN ('low', 'medium', 'high', 'critical')),
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'acknowledged', 'resolved', 'false_alarm')),
    acknowledged_by INTEGER,
    acknowledged_at TEXT,
    triggered_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    resolved_at TEXT,
    resolution_notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE CASCADE,
    FOREIGN KEY (resolved_by_caregiver_id) REFERENCES caregivers (id) ON DELETE SET NULL,
    FOREIGN KEY (acknowledged_by) REFERENCES users (id) ON DELETE SET NULL
);

-- 8. Ambient Sensor Readings (Future ESP32 Integration)
CREATE TABLE IF NOT EXISTS sensor_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER NOT NULL,
    sensor_type TEXT NOT NULL,
    location TEXT NOT NULL,
    reading_value REAL NOT NULL,
    unit TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'normal' CHECK (status IN ('normal', 'warning', 'critical')),
    recorded_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE CASCADE
);

-- 9. Caregiver Handovers
CREATE TABLE IF NOT EXISTS caregiver_handovers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER NOT NULL,
    from_caregiver_id INTEGER NOT NULL,
    to_caregiver_id INTEGER,
    summary TEXT NOT NULL,
    next_actions TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'completed')),
    handed_over_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    acknowledged_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE CASCADE,
    FOREIGN KEY (from_caregiver_id) REFERENCES caregivers (id) ON DELETE CASCADE,
    FOREIGN KEY (to_caregiver_id) REFERENCES caregivers (id) ON DELETE SET NULL
);

-- 10. Agent Activity Audit Logs
CREATE TABLE IF NOT EXISTS agent_activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER,
    agent_name TEXT NOT NULL,
    action_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    related_table TEXT,
    related_record_id INTEGER,
    metadata_json TEXT,
    status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('completed', 'pending', 'failed', 'escalated')),
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE SET NULL
);

-- 11. Caregiver & Resident Notifications
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient_user_id INTEGER NOT NULL,
    recipient_role TEXT NOT NULL DEFAULT 'caregiver' CHECK (recipient_role IN ('caregiver', 'elderly')),
    elderly_id INTEGER,
    notification_type TEXT NOT NULL CHECK (notification_type IN ('medication_skipped', 'medication_reminder', 'appointment', 'task', 'emergency', 'system')),
    notif_type TEXT NOT NULL DEFAULT 'general',
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'in_app' CHECK (channel IN ('in_app', 'voice', 'sms', 'push')),
    priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'sent' CHECK (status IN ('queued', 'sent', 'read', 'dismissed')),
    related_table TEXT,
    related_record_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    read_at TEXT,
    FOREIGN KEY (recipient_user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (elderly_id) REFERENCES elderly_profiles (id) ON DELETE SET NULL
);

-- 12. Proactive Smart Reminder & Missed-Dose Escalation Events (Phase 5)
CREATE TABLE IF NOT EXISTS reminder_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER NOT NULL REFERENCES elderly_profiles(id) ON DELETE CASCADE,
    item_type TEXT CHECK(item_type IN ('medicine', 'task')) NOT NULL,
    item_id INTEGER NOT NULL,
    item_title TEXT NOT NULL,
    item_meta TEXT,
    due_date TEXT NOT NULL,
    scheduled_time TEXT NOT NULL,
    stage TEXT CHECK(stage IN ('due_1', 'due_2', 'escalated_caregiver')) DEFAULT 'due_1',
    status TEXT CHECK(status IN ('active', 'snoozed', 'confirmed', 'skipped', 'missed', 'resolved_by_caregiver')) DEFAULT 'active',
    snooze_count INTEGER DEFAULT 0,
    snooze_until TEXT,
    last_notified_at TEXT,
    escalated_at TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(item_type, item_id, due_date)
);

-- 13. Many-to-Many Family Access Control (Phase 6)
CREATE TABLE IF NOT EXISTS elder_caregivers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER NOT NULL REFERENCES elderly_profiles(id) ON DELETE CASCADE,
    caregiver_id INTEGER NOT NULL REFERENCES caregivers(id) ON DELETE CASCADE,
    role TEXT CHECK(role IN ('primary', 'co_caregiver')) NOT NULL DEFAULT 'co_caregiver',
    status TEXT CHECK(status IN ('pending', 'approved', 'declined', 'removed')) NOT NULL DEFAULT 'pending',
    requested_at TEXT DEFAULT CURRENT_TIMESTAMP,
    responded_at TEXT,
    responded_by INTEGER REFERENCES users(id),
    UNIQUE(elderly_id, caregiver_id)
);

-- 14. Grounded AI Daily Care Reports (Phase 6)
CREATE TABLE IF NOT EXISTS daily_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elderly_id INTEGER NOT NULL REFERENCES elderly_profiles(id) ON DELETE CASCADE,
    report_date TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    stats_json TEXT NOT NULL,
    model_used TEXT NOT NULL DEFAULT 'deterministic_fallback',
    generated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(elderly_id, report_date)
);

-- Indexes for fast lookups
CREATE INDEX IF NOT EXISTS idx_users_email ON users (email);
CREATE INDEX IF NOT EXISTS idx_users_login_code ON users (login_code);
CREATE INDEX IF NOT EXISTS idx_elderly_primary_cg ON elderly_profiles (primary_caregiver_id);
CREATE INDEX IF NOT EXISTS idx_caregivers_elderly ON caregivers (elderly_id);
CREATE INDEX IF NOT EXISTS idx_meds_elderly_time ON medication_schedules (elderly_id, scheduled_time);
CREATE INDEX IF NOT EXISTS idx_meds_approval ON medication_schedules (elderly_id, approval_status);
CREATE INDEX IF NOT EXISTS idx_tasks_elderly_status ON tasks (elderly_id, status);
CREATE INDEX IF NOT EXISTS idx_appointments_elderly_at ON appointments (elderly_id, appointment_at);
CREATE INDEX IF NOT EXISTS idx_alerts_elderly_status ON emergency_alerts (elderly_id, status);
CREATE INDEX IF NOT EXISTS idx_sensors_elderly_recorded ON sensor_readings (elderly_id, recorded_at);
CREATE INDEX IF NOT EXISTS idx_agent_logs_created ON agent_activity_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_recipient_status ON notifications (recipient_user_id, is_read, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_elder_role ON notifications (elderly_id, recipient_role, is_read, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reminders_elderly_status ON reminder_events (elderly_id, status);
CREATE INDEX IF NOT EXISTS idx_reminders_due_date ON reminder_events (due_date, status);
CREATE INDEX IF NOT EXISTS idx_elder_cg_status ON elder_caregivers (elderly_id, status);
CREATE INDEX IF NOT EXISTS idx_daily_reports_elder_date ON daily_reports (elderly_id, report_date DESC);
