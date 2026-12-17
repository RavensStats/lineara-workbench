-- DEVELOPMENT AND TESTS ONLY. Never load this into a production database.
--
-- docker-compose.yml mounts it after init.sql, so a fresh local or CI database gets this account:
--   email: dev@ase3.com   username: dev   password: dev   (admin and reviewer)
-- The plaintext password is not stored. With APP_ENV=production the backend refuses to start
-- while an account with this email or password exists (backend/app/preflight.py), and
-- migration-auth/402_retire_dev_account.sql disables it on databases that are migrated.

USE ase3;

INSERT IGNORE INTO `user` (email, username, password, is_admin, is_reviewer)
VALUES (
    'dev@ase3.com',
    'dev',
    'pbkdf2_sha256$600000$c131c210dfbcd7f1103c170d34f25f56$200b07591435d567598aecf533471cd64e06fefa58c8c1332b56822a8c740c6c',
    TRUE,
    TRUE
);
