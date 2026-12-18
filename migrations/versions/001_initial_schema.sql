-- Migration 001: Baseline Core Schema for Scope 3 Carbon Emission Tracker

CREATE TABLE IF NOT EXISTS users (
    user_id SERIAL PRIMARY KEY,
    full_name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    department TEXT,
    role TEXT NOT NULL DEFAULT 'employee',
    email_verified BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS data_sources (
    id SERIAL PRIMARY KEY,
    source_name TEXT UNIQUE NOT NULL,
    version_year INTEGER NOT NULL,
    url TEXT,
    last_synced TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS emission_factors (
    factor_id SERIAL PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES data_sources(id) ON DELETE CASCADE,
    scope_category INTEGER NOT NULL CHECK (scope_category IN (5, 6, 7)),
    category_name TEXT NOT NULL,
    activity_type TEXT NOT NULL,
    unit TEXT NOT NULL,
    co2e_factor NUMERIC(12, 6) NOT NULL,
    CONSTRAINT uq_factor_scope_activity_unit UNIQUE (scope_category, activity_type, unit)
);
CREATE INDEX IF NOT EXISTS idx_factors_lookup ON emission_factors (scope_category, activity_type);

CREATE TABLE IF NOT EXISTS upload_batches (
    batch_id SERIAL PRIMARY KEY,
    filename TEXT NOT NULL,
    upload_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    total_records INTEGER,
    file_size_bytes INTEGER,
    file_hash_sha256 TEXT,
    raw_columns JSONB,
    ingested_by_user TEXT,
    detected_category TEXT,
    confidence_score DOUBLE PRECISION,
    decided_by TEXT
);

CREATE TABLE IF NOT EXISTS standardized_activities (
    activity_id SERIAL PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES upload_batches(batch_id) ON DELETE CASCADE,
    detected_category INTEGER CHECK (detected_category IS NULL OR detected_category IN (5, 6, 7)),
    confidence_score DOUBLE PRECISION CHECK (confidence_score >= 0.0 AND confidence_score <= 1.0),
    status TEXT NOT NULL DEFAULT 'calculated',
    activity_type TEXT NOT NULL,
    date_occurred DATE,
    department TEXT,
    employee_or_entity TEXT,
    raw_payload JSONB,
    original_unit TEXT,
    standard_value NUMERIC(14, 4),
    standard_unit TEXT,
    math_column TEXT,
    calculation_formula TEXT,
    sent_to_gemini BOOLEAN NOT NULL DEFAULT FALSE,
    review_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_activities_batch ON standardized_activities (batch_id);
CREATE INDEX IF NOT EXISTS idx_activities_type ON standardized_activities (activity_type);

CREATE TABLE IF NOT EXISTS calculated_emissions (
    calc_id SERIAL PRIMARY KEY,
    activity_id INTEGER NOT NULL UNIQUE REFERENCES standardized_activities(activity_id) ON DELETE CASCADE,
    factor_id INTEGER NOT NULL REFERENCES emission_factors(factor_id),
    total_co2e_kg NUMERIC(14, 4) NOT NULL,
    total_co2e_tonnes NUMERIC(14, 6) NOT NULL,
    calculated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_emissions_factor ON calculated_emissions (factor_id);

CREATE TABLE IF NOT EXISTS factor_change_logs (
    log_id SERIAL PRIMARY KEY,
    factor_id INTEGER NOT NULL REFERENCES emission_factors(factor_id),
    activity_type TEXT NOT NULL,
    old_factor NUMERIC(12, 6) NOT NULL,
    new_factor NUMERIC(12, 6) NOT NULL,
    recalculated_rows INTEGER NOT NULL DEFAULT 0,
    changed_by TEXT NOT NULL,
    reason TEXT,
    changed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS calculated_outcomes (
    outcome_id SERIAL PRIMARY KEY,
    activity_id INTEGER NOT NULL UNIQUE REFERENCES standardized_activities(activity_id) ON DELETE CASCADE,
    batch_id INTEGER NOT NULL REFERENCES upload_batches(batch_id) ON DELETE CASCADE,
    filename TEXT,
    ingested_by_user TEXT,
    scope_category INTEGER,
    status TEXT NOT NULL DEFAULT 'calculated',
    raw_activity TEXT,
    activity_type TEXT NOT NULL,
    math_column TEXT,
    original_unit TEXT,
    standard_value NUMERIC(14, 4),
    standard_unit TEXT,
    factor_id INTEGER REFERENCES emission_factors(factor_id),
    co2e_factor NUMERIC(12, 6),
    factor_unit TEXT,
    factor_used TEXT,
    calculation_formula TEXT,
    total_co2e_kg NUMERIC(14, 4),
    total_co2e_tonnes NUMERIC(14, 6),
    sent_to_gemini BOOLEAN NOT NULL DEFAULT FALSE,
    uncalculated_reason TEXT,
    date_occurred DATE,
    department TEXT,
    employee_or_entity TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_outcomes_batch ON calculated_outcomes (batch_id);
CREATE INDEX IF NOT EXISTS idx_outcomes_user ON calculated_outcomes (ingested_by_user);
CREATE INDEX IF NOT EXISTS idx_outcomes_status ON calculated_outcomes (status);

CREATE TABLE IF NOT EXISTS user_activity_logs (
    log_id SERIAL PRIMARY KEY,
    user_email TEXT NOT NULL,
    user_role TEXT,
    action_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'SUCCESS',
    source TEXT NOT NULL DEFAULT 'API',
    target_entity TEXT,
    target_id TEXT,
    details TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_user_logs_email ON user_activity_logs (user_email);
CREATE INDEX IF NOT EXISTS idx_user_logs_action ON user_activity_logs (action_type);
CREATE INDEX IF NOT EXISTS idx_user_logs_status ON user_activity_logs (status);

CREATE TABLE IF NOT EXISTS user_sessions (
    session_id TEXT PRIMARY KEY,
    user_id INTEGER REFERENCES users(user_id) ON DELETE CASCADE,
    encrypted_token TEXT,
    expires_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS revoked_tokens (
    jti TEXT PRIMARY KEY,
    revoked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
