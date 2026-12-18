-- Migration 003: Align data_sources.last_synced and nullable detected_category constraint for Unknown-file review staging

ALTER TABLE data_sources ADD COLUMN IF NOT EXISTS last_synced TIMESTAMP DEFAULT CURRENT_TIMESTAMP;
ALTER TABLE standardized_activities ALTER COLUMN detected_category DROP NOT NULL;
