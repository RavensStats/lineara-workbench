-- Rerunnable migration. Select the application database before running:
--   mysql -u root -p ase3 < backend/app/database/migration-integrity/302_state_machine_followups.sql
-- Needs migration-workbench/203 and migration-integrity/301 first.
--
-- More database-enforced invariants for the workbench's state machines (docs/state-machines.md):
-- 1. Every account has a creation time: user.created_at is NOT NULL. Accounts made before the
--    column existed get a fixed old date, which is what NULL meant ("old enough to vote").
-- 2. A sign correction is decided exactly when it has a review time:
--    CHECK ((status = 'pending') = (reviewed_at IS NULL)).

-- 1. user.created_at NOT NULL. ---------------------------------------------------------------
UPDATE `user` SET created_at = '2000-01-01 00:00:00' WHERE created_at IS NULL;
ALTER TABLE `user` MODIFY COLUMN created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6);

-- 2. Pending exactly when not reviewed. Rows that disagree are brought in line first: a pending
--    row forgets a stray review time, and a decided row without one takes its creation time.
UPDATE sign_correction SET reviewed_at = NULL WHERE status = 'pending' AND reviewed_at IS NOT NULL;
UPDATE sign_correction SET reviewed_at = created_at WHERE status <> 'pending' AND reviewed_at IS NULL;
-- Dropped and added again so the file can be rerun. The ADD is a plain statement, not a
-- prepared one, so its 'pending' has the client's character set, as in init.sql.
SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'sign_correction'
       AND CONSTRAINT_NAME = 'chk_correction_reviewed') = 0,
    'DO 0',
    'ALTER TABLE sign_correction DROP CHECK chk_correction_reviewed');
PREPARE statement FROM @statement; EXECUTE statement; DEALLOCATE PREPARE statement;
ALTER TABLE sign_correction ADD CONSTRAINT chk_correction_reviewed
    CHECK ((status = 'pending') = (reviewed_at IS NULL));
