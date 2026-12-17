-- Additive, rerunnable migration. Select the application database before running.
-- Also appended to init.sql, so a fresh database has it.

-- Account states (docs/state-machines.md, "Accounts"): an admin can suspend an account and lift
-- the suspension, with a reason. A suspended account cannot log in, its sessions and unused
-- password reset links are ended, and its roles and voting rights cannot be changed until the
-- suspension is lifted. This replaces suspending by editing the password hash by hand.
SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'user' AND COLUMN_NAME = 'suspended_at') = 0,
    'ALTER TABLE `user` ADD COLUMN suspended_at DATETIME(6) NULL, ADD COLUMN suspended_by BIGINT UNSIGNED NULL, ADD COLUMN suspended_reason VARCHAR(500) NULL, ADD CONSTRAINT fk_user_suspended_by FOREIGN KEY (suspended_by) REFERENCES `user`(id) ON DELETE SET NULL',
    'DO 0');
PREPARE statement FROM @statement;
EXECUTE statement;
DEALLOCATE PREPARE statement;

-- Suspending and lifting a suspension are logged in the moderation log, like removals: the
-- account is the item (content_type 'user', content_id = the account's id). MODIFY with the
-- full list is safe to run again.
ALTER TABLE moderation_action
    MODIFY COLUMN action ENUM('remove', 'author_delete', 'suspend', 'unsuspend') NOT NULL,
    MODIFY COLUMN content_type ENUM('discussion', 'community_comment', 'glyph_annotation', 'user') NOT NULL;
