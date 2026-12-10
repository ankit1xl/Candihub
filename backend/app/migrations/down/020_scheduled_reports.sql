-- featureos:scheduled-reports-module@1.0.10
-- Rollback of 020_scheduled_reports.sql. Not run by the migration runner (it reads migrations/*.sql only).
-- By hand, against the owner role:  psql "$DATABASE_URL" -f backend/app/migrations/down/020_scheduled_reports.sql
-- Removes every report, run and delivery record. audit_logs rows are untouched (only two indexes are dropped).
BEGIN;
DROP INDEX IF EXISTS audit_logs_login_user_idx;
DROP INDEX IF EXISTS audit_logs_login_company_idx;
DROP TABLE IF EXISTS scheduled_report_deliveries;
DROP TABLE IF EXISTS scheduled_report_runs;
DROP TABLE IF EXISTS scheduled_reports;
DELETE FROM schema_migrations WHERE version = '020_scheduled_reports';
COMMIT;
