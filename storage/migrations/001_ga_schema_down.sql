-- 001_ga_schema_down.sql
--
-- Rollback for plugin-google-analytics v0.1.0 schema. Drops in
-- reverse-create order (no FKs in v0.1.0, but keeps the intent
-- readable for the next migration that adds them).

DROP TABLE IF EXISTS ga_sync_state;
DROP TABLE IF EXISTS ga_landing_pages_daily;
DROP TABLE IF EXISTS ga_sessions_daily;
DROP TABLE IF EXISTS ga_oauth_state;
DROP TABLE IF EXISTS ga_properties;
