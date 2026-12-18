-- Migration 002: Security Hardening, Encrypted Sessions, Email Verification, Rate Limits & Indexes

-- 1. Upgrade existing users table with email_verified (mark pre-existing accounts verified)
ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN NOT NULL DEFAULT FALSE;
UPDATE users SET email_verified = TRUE WHERE email_verified = FALSE AND created_at < CURRENT_TIMESTAMP;

-- 2. Email verification tokens (SHA-256 hashed 6-digit OTPs)
CREATE TABLE IF NOT EXISTS email_verification_tokens (
    token_id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    consumed BOOLEAN NOT NULL DEFAULT FALSE,
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_email_verif_email ON email_verification_tokens (email);

-- 3. Distributed sliding-window auth rate limit ledger
CREATE TABLE IF NOT EXISTS auth_rate_limits (
    event_id SERIAL PRIMARY KEY,
    identifier TEXT NOT NULL,
    action TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_rate_limits_lookup ON auth_rate_limits (identifier, action, created_at);

-- 4. Remove plaintext jwt_token column from user_sessions and add encrypted_token + user_id + expires_at
ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES users(user_id) ON DELETE CASCADE;
ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS encrypted_token TEXT;
ALTER TABLE user_sessions ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP;
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'user_sessions' AND column_name = 'jwt_token'
    ) THEN
        DELETE FROM user_sessions;
        ALTER TABLE user_sessions DROP COLUMN jwt_token;
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_user_sessions_expires ON user_sessions (expires_at);

-- 5. Upload deduplication & query pushdown indexes + factor recalculation audit column
CREATE INDEX IF NOT EXISTS idx_batches_sha256 ON upload_batches (file_hash_sha256);
CREATE INDEX IF NOT EXISTS idx_batches_user ON upload_batches (ingested_by_user);
CREATE INDEX IF NOT EXISTS idx_activities_status ON standardized_activities (status);

ALTER TABLE factor_change_logs ADD COLUMN IF NOT EXISTS recalculated_rows INTEGER NOT NULL DEFAULT 0;
ALTER TABLE standardized_activities ADD COLUMN IF NOT EXISTS original_unit TEXT;
ALTER TABLE standardized_activities ADD COLUMN IF NOT EXISTS math_column TEXT;
ALTER TABLE standardized_activities ADD COLUMN IF NOT EXISTS calculation_formula TEXT;
ALTER TABLE standardized_activities ADD COLUMN IF NOT EXISTS sent_to_gemini BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE user_activity_logs ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'SUCCESS';
ALTER TABLE user_activity_logs ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'API';

-- 6. Remove legacy hardcoded default admin ONLY if still using the insecure default password '123456'
-- (Admin bootstrap is now strictly controlled via ADMIN_EMAIL / ADMIN_INITIAL_PASSWORD env vars or scripts/create_admin.py)
