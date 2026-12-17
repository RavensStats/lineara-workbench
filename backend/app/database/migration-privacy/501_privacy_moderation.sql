-- Additive, rerunnable migration. Select the application database before running.
-- Also appended to init.sql, so a fresh database has it.

-- Account deletion (docs/privacy.md): a deleted account keeps its row, renamed
-- former-member-<id>, so public scholarly records stay attributed to a pseudonym.
SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'user' AND COLUMN_NAME = 'deleted_at') = 0,
    'ALTER TABLE `user` ADD COLUMN deleted_at DATETIME(6) NULL',
    'DO 0');
PREPARE statement FROM @statement;
EXECUTE statement;
DEALLOCATE PREPARE statement;

-- A discussion shows its uploaded image to anonymous visitors only when the uploader chose so.
SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'community_discussion' AND COLUMN_NAME = 'image_public') = 0,
    'ALTER TABLE community_discussion ADD COLUMN image_public BOOLEAN NOT NULL DEFAULT FALSE',
    'DO 0');
PREPARE statement FROM @statement;
EXECUTE statement;
DEALLOCATE PREPARE statement;

-- Soft removal: by its author ('author') or by an admin ('moderator'). A removed comment is
-- listed as a placeholder; a removed discussion or annotation is no longer listed.
SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'community_discussion' AND COLUMN_NAME = 'removed_at') = 0,
    'ALTER TABLE community_discussion ADD COLUMN removed_at DATETIME(6) NULL, ADD COLUMN removed_by BIGINT UNSIGNED NULL, ADD COLUMN removed_reason ENUM(''author'', ''moderator'') NULL, ADD CONSTRAINT fk_discussion_removed_by FOREIGN KEY (removed_by) REFERENCES `user`(id) ON DELETE SET NULL',
    'DO 0');
PREPARE statement FROM @statement;
EXECUTE statement;
DEALLOCATE PREPARE statement;

SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'community_comment' AND COLUMN_NAME = 'removed_at') = 0,
    'ALTER TABLE community_comment ADD COLUMN removed_at DATETIME(6) NULL, ADD COLUMN removed_by BIGINT UNSIGNED NULL, ADD COLUMN removed_reason ENUM(''author'', ''moderator'') NULL, ADD CONSTRAINT fk_community_comment_removed_by FOREIGN KEY (removed_by) REFERENCES `user`(id) ON DELETE SET NULL',
    'DO 0');
PREPARE statement FROM @statement;
EXECUTE statement;
DEALLOCATE PREPARE statement;

SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'glyph_annotation' AND COLUMN_NAME = 'removed_at') = 0,
    'ALTER TABLE glyph_annotation ADD COLUMN removed_at DATETIME(6) NULL, ADD COLUMN removed_by BIGINT UNSIGNED NULL, ADD COLUMN removed_reason ENUM(''author'', ''moderator'') NULL, ADD CONSTRAINT fk_glyph_annotation_removed_by FOREIGN KEY (removed_by) REFERENCES `user`(id) ON DELETE SET NULL',
    'DO 0');
PREPARE statement FROM @statement;
EXECUTE statement;
DEALLOCATE PREPARE statement;

-- Append-only record of every removal (by authors and admins), with what was removed.
-- No code path updates or deletes it.
CREATE TABLE IF NOT EXISTS moderation_action (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    actor_id BIGINT UNSIGNED NULL,
    action ENUM('remove', 'author_delete') NOT NULL,
    content_type ENUM('discussion', 'community_comment', 'glyph_annotation') NOT NULL,
    content_id BIGINT UNSIGNED NOT NULL,
    target_user_id BIGINT UNSIGNED NULL,
    reason VARCHAR(500) NULL,
    snapshot JSON NULL,
    created_at DATETIME(6) NOT NULL,
    INDEX ix_moderation_item (content_type, content_id),
    INDEX ix_moderation_target (target_user_id, created_at),
    FOREIGN KEY (actor_id) REFERENCES `user`(id) ON DELETE SET NULL,
    FOREIGN KEY (target_user_id) REFERENCES `user`(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
