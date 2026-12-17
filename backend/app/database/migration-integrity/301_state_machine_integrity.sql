-- Rerunnable migration. Select the application database before running, with the mysql client
-- (it uses DELIMITER for the triggers), as a user that may create triggers:
--   mysql -u root -p ase3 < backend/app/database/migration-integrity/301_state_machine_integrity.sql
-- Needs migration-workbench/203 and 207 first.
--
-- Database-enforced invariants for the workbench's state machines (docs/state-machines.md):
-- 1. Releases are permanent: an edition with releases cannot be deleted (RESTRICT), and a
--    release row cannot be changed or deleted (triggers).
-- 2. A released edition stays open to everyone for viewing (trigger on box_set).
-- 3. At most one active admin override per tablet (unique key on a generated column).
-- 4. A sign correction can be superseded by a later approval of the same sign.
-- 5. notification.kind is one of the kinds the API knows.

-- 1. Foreign keys to releases: RESTRICT instead of CASCADE. ---------------------------------

-- Drops the foreign key on @table(@column) -> @parent unless it is already called @keep.
SET @table = 'edition_release', @column = 'set_id', @parent = 'box_set', @keep = 'fk_release_set';
SET @fk = (SELECT CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE
           WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = @table AND COLUMN_NAME = @column
             AND REFERENCED_TABLE_NAME = @parent AND CONSTRAINT_NAME <> @keep LIMIT 1);
SET @statement = IF(@fk IS NULL, 'DO 0', CONCAT('ALTER TABLE ', @table, ' DROP FOREIGN KEY `', @fk, '`'));
PREPARE statement FROM @statement; EXECUTE statement; DEALLOCATE PREPARE statement;
SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = @table AND CONSTRAINT_NAME = @keep) = 0,
    'ALTER TABLE edition_release ADD CONSTRAINT fk_release_set FOREIGN KEY (set_id) REFERENCES box_set(id) ON DELETE RESTRICT',
    'DO 0');
PREPARE statement FROM @statement; EXECUTE statement; DEALLOCATE PREPARE statement;

SET @table = 'edition_vote', @column = 'release_id', @parent = 'edition_release', @keep = 'fk_vote_release';
SET @fk = (SELECT CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE
           WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = @table AND COLUMN_NAME = @column
             AND REFERENCED_TABLE_NAME = @parent AND CONSTRAINT_NAME <> @keep LIMIT 1);
SET @statement = IF(@fk IS NULL, 'DO 0', CONCAT('ALTER TABLE ', @table, ' DROP FOREIGN KEY `', @fk, '`'));
PREPARE statement FROM @statement; EXECUTE statement; DEALLOCATE PREPARE statement;
SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = @table AND CONSTRAINT_NAME = @keep) = 0,
    'ALTER TABLE edition_vote ADD CONSTRAINT fk_vote_release FOREIGN KEY (release_id) REFERENCES edition_release(id) ON DELETE RESTRICT',
    'DO 0');
PREPARE statement FROM @statement; EXECUTE statement; DEALLOCATE PREPARE statement;

SET @table = 'edition_override', @column = 'release_id', @parent = 'edition_release', @keep = 'fk_override_release';
SET @fk = (SELECT CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE
           WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = @table AND COLUMN_NAME = @column
             AND REFERENCED_TABLE_NAME = @parent AND CONSTRAINT_NAME <> @keep LIMIT 1);
SET @statement = IF(@fk IS NULL, 'DO 0', CONCAT('ALTER TABLE ', @table, ' DROP FOREIGN KEY `', @fk, '`'));
PREPARE statement FROM @statement; EXECUTE statement; DEALLOCATE PREPARE statement;
SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = @table AND CONSTRAINT_NAME = @keep) = 0,
    'ALTER TABLE edition_override ADD CONSTRAINT fk_override_release FOREIGN KEY (release_id) REFERENCES edition_release(id) ON DELETE RESTRICT',
    'DO 0');
PREPARE statement FROM @statement; EXECUTE statement; DEALLOCATE PREPARE statement;

-- 2. A released edition stays open to everyone (an edition made private before this rule is
--    opened for viewing again, as releasing it did). -------------------------------------------
UPDATE box_set s SET s.everyone = 'view'
WHERE s.everyone = 'none' AND EXISTS (SELECT 1 FROM edition_release r WHERE r.set_id = s.id);

-- 3. One active override per tablet: keep the latest active one, clear any others. ------------
UPDATE edition_override o
JOIN (SELECT tablet_slug, MAX(id) AS keep_id FROM edition_override
      WHERE cleared_at IS NULL GROUP BY tablet_slug) latest ON latest.tablet_slug = o.tablet_slug
SET o.cleared_at = o.created_at, o.clear_comment = 'Replaced by a later override (migration 301).'
WHERE o.cleared_at IS NULL AND o.id <> latest.keep_id;

SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'edition_override' AND COLUMN_NAME = 'active_slug') = 0,
    'ALTER TABLE edition_override ADD COLUMN active_slug VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin '
    'GENERATED ALWAYS AS (IF(cleared_at IS NULL, tablet_slug, NULL)) STORED, '
    'ADD CONSTRAINT uq_override_active UNIQUE (active_slug)',
    'DO 0');
PREPARE statement FROM @statement; EXECUTE statement; DEALLOCATE PREPARE statement;

-- 4. Superseded corrections; an older approval of a sign that has a later one is superseded. --
ALTER TABLE sign_correction
    MODIFY COLUMN status ENUM('pending', 'approved', 'rejected', 'superseded') NOT NULL DEFAULT 'pending';
UPDATE sign_correction c
JOIN (SELECT analysis_id, sign_id, MAX(id) AS keep_id FROM sign_correction
      WHERE status = 'approved' GROUP BY analysis_id, sign_id) latest
  ON latest.analysis_id = c.analysis_id AND latest.sign_id = c.sign_id
SET c.status = 'superseded'
WHERE c.status = 'approved' AND c.id <> latest.keep_id;

-- 5. Notification kinds (backend/app/notifications.py KINDS; a test keeps the three in step).
--    Fails, changing nothing, if a row has another kind: fix or delete that row first.
ALTER TABLE notification
    MODIFY COLUMN kind ENUM('share', 'comment', 'mention', 'vote', 'override', 'merge', 'voting_rights', 'invite_request')
        CHARACTER SET ascii COLLATE ascii_bin NOT NULL;

-- Triggers (1 and 2). -------------------------------------------------------------------------
DROP TRIGGER IF EXISTS edition_release_no_update;
DROP TRIGGER IF EXISTS edition_release_no_delete;
DROP TRIGGER IF EXISTS box_set_released_stays_public;

DELIMITER //
-- A release never changes.
CREATE TRIGGER edition_release_no_update BEFORE UPDATE ON edition_release FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Releases are permanent and cannot be changed.';
END//
-- Nor is it deleted, except by an operator who first runs SET @edition_release_purge = 1 in
-- their session (e.g. a court order, or tests cleaning up their own rows).
CREATE TRIGGER edition_release_no_delete BEFORE DELETE ON edition_release FOR EACH ROW
BEGIN
    IF COALESCE(@edition_release_purge, 0) <> 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Releases are permanent and cannot be deleted.';
    END IF;
END//
-- An edition with releases stays open to everyone for at least viewing.
CREATE TRIGGER box_set_released_stays_public BEFORE UPDATE ON box_set FOR EACH ROW
BEGIN
    IF NEW.everyone = 'none' AND OLD.everyone <> 'none'
       AND EXISTS (SELECT 1 FROM edition_release WHERE set_id = NEW.id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'A released edition stays open to everyone for viewing.';
    END IF;
END//
DELIMITER ;
