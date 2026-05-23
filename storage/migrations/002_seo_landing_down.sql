-- 002_seo_landing_down.sql
--
-- Rollback for plugin v0.1.7 SEO Phase 0. Drops the SEO landing table.
-- ga_sessions_daily and the rest of the v0.1.0 schema are untouched.

DROP TABLE IF EXISTS ga_seo_landing_daily;
