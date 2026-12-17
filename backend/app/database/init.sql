CREATE DATABASE IF NOT EXISTS ase3
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE ase3;

CREATE TABLE IF NOT EXISTS `user` (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    email VARCHAR(255) NOT NULL,
    username VARCHAR(255) NOT NULL,
    password VARCHAR(255) NOT NULL,
    is_admin BOOLEAN NOT NULL DEFAULT FALSE,     -- manages roles on the admin page
    is_reviewer BOOLEAN NOT NULL DEFAULT FALSE,  -- reviews sign corrections (SIGN_REVIEWERS also grants it)
    can_vote BOOLEAN NOT NULL DEFAULT TRUE,  -- votes on editions; an admin may remove it (workbench)
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),  -- new accounts wait a day before voting
    PRIMARY KEY (id),
    CONSTRAINT uq_user_email UNIQUE (email),
    CONSTRAINT uq_user_username UNIQUE (username)
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;

-- No account is created here. For development and tests, dev-seed.sql (mounted by
-- docker-compose.yml only) adds the dev@ase3.com / dev admin; a production database must never
-- load it (backend/app/preflight.py refuses to start while such an account exists).

CREATE TABLE IF NOT EXISTS user_session (
    token_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL,
    expires_at DATETIME(6) NOT NULL,
    INDEX ix_session_expiry (expires_at),
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS analysis (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL,
    created_at DATETIME(6) NOT NULL,
    filename VARCHAR(255) NOT NULL,
    format VARCHAR(4) NOT NULL,
    size_bytes BIGINT UNSIGNED NOT NULL,
    result_schema_version SMALLINT UNSIGNED NOT NULL DEFAULT 1,
    result_json JSON NOT NULL,
    INDEX ix_analysis_user_date (user_id, created_at, id),
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Corrected copies of a tablet's boxes (#83): one per user per upload, several per corpus tablet.
-- Exactly one of analysis_id and tablet_slug is set (the API ensures it: MySQL allows no CHECK on
-- a column with ON DELETE CASCADE). `version` goes up by one per save; an older one is refused.
CREATE TABLE IF NOT EXISTS box_set (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    owner_id BIGINT UNSIGNED NOT NULL,
    analysis_id BIGINT UNSIGNED NULL,
    tablet_slug VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    title VARCHAR(120) NULL,  -- several copies of a tablet per user may each have a title (workbench)
    kind ENUM('copy', 'edition') NOT NULL DEFAULT 'copy',  -- an edition is merged from several versions
    merged_from JSON NULL,  -- an edition's sources: [{key, kind, title, owner, version}]
    start ENUM('model', 'scholar') NOT NULL,
    version INT UNSIGNED NOT NULL DEFAULT 0,
    everyone ENUM('none', 'view', 'comment', 'edit') NOT NULL DEFAULT 'none',  -- access for all logged-in users (#84)
    width INT UNSIGNED NOT NULL,
    height INT UNSIGNED NOT NULL,
    created_at DATETIME(6) NOT NULL,
    updated_at DATETIME(6) NOT NULL,
    CONSTRAINT uq_box_set_analysis UNIQUE (owner_id, analysis_id),
    INDEX ix_box_set_tablet (tablet_slug, updated_at),
    FOREIGN KEY (owner_id) REFERENCES `user`(id) ON DELETE CASCADE,
    FOREIGN KEY (analysis_id) REFERENCES analysis(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Coordinates are fractions of the image size. A deleted box is kept (deleted = TRUE) so
-- that undoing the delete can bring it back.
CREATE TABLE IF NOT EXISTS box (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    set_id BIGINT UNSIGNED NOT NULL,
    x DOUBLE NOT NULL,
    y DOUBLE NOT NULL,
    w DOUBLE NOT NULL,
    h DOUBLE NOT NULL,
    sign VARCHAR(32) NULL,
    deleted BOOLEAN NOT NULL DEFAULT FALSE,
    origin ENUM('model', 'scholar', 'user') NOT NULL,
    -- As the model or the scholars drew it, to tell what the user changed; NULL for drawn boxes.
    original_x DOUBLE NULL,
    original_y DOUBLE NULL,
    original_w DOUBLE NULL,
    original_h DOUBLE NULL,
    model_sign VARCHAR(32) NULL,
    model_confidence DOUBLE NULL,
    candidates JSON NULL,
    -- Where the box came from (workbench): the scholars' or model's sign it started as, or another
    -- copy's box at a version; its author is credited in merged editions. NULL for drawn boxes.
    source_kind ENUM('scholar', 'model', 'copy') NULL,
    source_set_id BIGINT UNSIGNED NULL,
    source_box_id BIGINT UNSIGNED NULL,
    source_version INT UNSIGNED NULL,
    source_author_id BIGINT UNSIGNED NULL,
    marks JSON NULL,  -- epigraphic marks (workbench): certainty, damage, alternatives, word_end, line, seq
    INDEX ix_box_set (set_id, id),
    FOREIGN KEY (set_id) REFERENCES box_set(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- People a corrected copy is shared with (#84), each at one level. The copy's level for
-- everyone logged in is box_set.everyone; a user gets the higher of the two.
CREATE TABLE IF NOT EXISTS box_set_share (
    set_id BIGINT UNSIGNED NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    permission ENUM('view', 'comment', 'edit', 'manage') NOT NULL,
    granted_by BIGINT UNSIGNED NULL,
    created_at DATETIME(6) NOT NULL,
    PRIMARY KEY (set_id, user_id),
    INDEX ix_box_set_share_user (user_id, set_id),
    FOREIGN KEY (set_id) REFERENCES box_set(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE,
    FOREIGN KEY (granted_by) REFERENCES `user`(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Every change to a copy: who, when, and the box before and after ({box, sign, deleted}).
CREATE TABLE IF NOT EXISTS box_change (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    set_id BIGINT UNSIGNED NOT NULL,
    author_id BIGINT UNSIGNED NULL,
    created_at DATETIME(6) NOT NULL,
    version INT UNSIGNED NOT NULL,
    action ENUM('add', 'update', 'delete', 'revert') NOT NULL,
    box_id BIGINT UNSIGNED NOT NULL,
    before_state JSON NULL,
    after_state JSON NOT NULL,
    reverts_id BIGINT UNSIGNED NULL,
    reverted_by_id BIGINT UNSIGNED NULL,
    INDEX ix_box_change_set (set_id, id),
    FOREIGN KEY (set_id) REFERENCES box_set(id) ON DELETE CASCADE,
    FOREIGN KEY (author_id) REFERENCES `user`(id) ON DELETE SET NULL,
    FOREIGN KEY (box_id) REFERENCES box(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Comments on a corrected copy (#86): on one box (box_id), or on the whole copy (NULL).
-- Plain text, 1-2000 characters after trimming (the API checks); created_at is UTC.
CREATE TABLE IF NOT EXISTS box_comment (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    set_id BIGINT UNSIGNED NOT NULL,
    box_id BIGINT UNSIGNED NULL,
    author_id BIGINT UNSIGNED NULL,
    body VARCHAR(2000) NOT NULL,
    created_at DATETIME(6) NOT NULL,
    INDEX ix_box_comment_set (set_id, box_id, id),
    FOREIGN KEY (set_id) REFERENCES box_set(id) ON DELETE CASCADE,
    FOREIGN KEY (box_id) REFERENCES box(id) ON DELETE CASCADE,
    FOREIGN KEY (author_id) REFERENCES `user`(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- One comment is written once and attached to many glyph occurrences.
-- Bodies are plain text, 1-2000 characters after trimming (enforced by the API);
-- created_at is UTC. tablet_id is the URL-safe corpus slug, e.g. 'HT-13'.

CREATE TABLE IF NOT EXISTS glyph_annotation (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    author_id BIGINT UNSIGNED NOT NULL,
    sign_id VARCHAR(12) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    body VARCHAR(2000) NOT NULL,
    created_at DATETIME(6) NOT NULL,
    INDEX ix_glyph_annotation_sign (sign_id, created_at, id),
    INDEX ix_glyph_annotation_author (author_id, created_at),
    FOREIGN KEY (author_id) REFERENCES `user`(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS glyph_annotation_target (
    annotation_id BIGINT UNSIGNED NOT NULL,
    tablet_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    position INT UNSIGNED NOT NULL,
    PRIMARY KEY (annotation_id, tablet_id, position),
    INDEX ix_glyph_target_occurrence (tablet_id, position),
    FOREIGN KEY (annotation_id) REFERENCES glyph_annotation(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sign_correction (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    analysis_id BIGINT UNSIGNED NOT NULL,
    author_id BIGINT UNSIGNED NOT NULL,
    created_at DATETIME(6) NOT NULL,
    sign_id INT UNSIGNED NOT NULL,
    box_x DOUBLE NOT NULL,
    box_y DOUBLE NOT NULL,
    box_w DOUBLE NOT NULL,
    box_h DOUBLE NOT NULL,
    original_sign VARCHAR(32) NULL,
    original_label VARCHAR(64) NOT NULL,
    original_confidence DOUBLE NOT NULL,
    model_version VARCHAR(255) NOT NULL,
    image_width INT UNSIGNED NOT NULL,
    image_height INT UNSIGNED NOT NULL,
    proposed_sign VARCHAR(32) NULL,
    uncertain BOOLEAN NOT NULL DEFAULT FALSE,
    note VARCHAR(500) NULL,
    -- superseded: a later correction of the same detected sign was approved (one label per sign).
    status ENUM('pending', 'approved', 'rejected', 'superseded') NOT NULL DEFAULT 'pending',
    reviewer_id BIGINT UNSIGNED NULL,
    reviewed_at DATETIME(6) NULL,
    INDEX ix_correction_status_date (status, created_at, id),
    INDEX ix_correction_analysis_sign (analysis_id, sign_id),
    FOREIGN KEY (analysis_id) REFERENCES analysis(id) ON DELETE CASCADE,
    FOREIGN KEY (author_id) REFERENCES `user`(id) ON DELETE CASCADE,
    FOREIGN KEY (reviewer_id) REFERENCES `user`(id) ON DELETE SET NULL,
    -- Decided exactly when reviewed (migration-integrity/302).
    CONSTRAINT chk_correction_reviewed CHECK ((status = 'pending') = (reviewed_at IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS analysis_comment (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    analysis_id BIGINT UNSIGNED NOT NULL,
    author_id BIGINT UNSIGNED NOT NULL,
    created_at DATETIME(6) NOT NULL,
    body TEXT NOT NULL,
    INDEX ix_comment_analysis_date (analysis_id, created_at, id),
    INDEX ix_comment_author (author_id),
    FOREIGN KEY (analysis_id) REFERENCES analysis(id) ON DELETE CASCADE,
    FOREIGN KEY (author_id) REFERENCES `user`(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

USE ase3;

-- Existing analyses have no row here: their original pixels cannot be recovered.
CREATE TABLE IF NOT EXISTS analysis_image (
    analysis_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    storage_key VARCHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    FOREIGN KEY (analysis_id) REFERENCES analysis(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS community_discussion (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    analysis_id BIGINT UNSIGNED NOT NULL,
    sign_id BIGINT NULL,
    target_key BIGINT GENERATED ALWAYS AS (COALESCE(sign_id, -1)) STORED,
    author_id BIGINT UNSIGNED NOT NULL,
    title VARCHAR(160) NOT NULL,
    title_key VARCHAR(160) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_as_ci
        GENERATED ALWAYS AS (TRIM(title)) STORED,
    CONSTRAINT ck_discussion_sign CHECK (sign_id IS NULL OR sign_id >= 0),
    UNIQUE KEY uq_discussion_target (analysis_id, target_key),
    UNIQUE KEY uq_discussion_title (title_key),
    INDEX ix_discussion_date (created_at DESC, id DESC),
    INDEX ix_discussion_author_date (author_id, created_at DESC, id DESC),
    created_at DATETIME(6) NOT NULL,
    FOREIGN KEY (analysis_id) REFERENCES analysis(id) ON DELETE CASCADE,
    FOREIGN KEY (author_id) REFERENCES `user`(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS community_comment (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    discussion_id BIGINT UNSIGNED NOT NULL,
    author_id BIGINT UNSIGNED NOT NULL,
    body TEXT NOT NULL,
    created_at DATETIME(6) NOT NULL,
    INDEX ix_community_comment_date (discussion_id, created_at, id),
    FOREIGN KEY (discussion_id) REFERENCES community_discussion(id) ON DELETE CASCADE,
    FOREIGN KEY (author_id) REFERENCES `user`(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- analysis_comment remains private. Do not copy it into community_comment.

CREATE TABLE IF NOT EXISTS community_vote (
    discussion_id BIGINT UNSIGNED NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    value TINYINT NOT NULL,
    created_at DATETIME(6) NOT NULL,
    PRIMARY KEY (discussion_id, user_id),
    INDEX ix_vote_user (user_id),
    CONSTRAINT ck_vote_value CHECK (value IN (-1, 1)),
    FOREIGN KEY (discussion_id) REFERENCES community_discussion(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- Scholars' workbench (story E): edition releases, votes, admin overrides, voting-rights audit.
-- A release is a snapshot of an edition that never changes: votes, citations and exports point
-- at releases, so editing the edition afterwards cannot change what people backed or cited.
CREATE TABLE IF NOT EXISTS edition_release (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    set_id BIGINT UNSIGNED NOT NULL,
    number INT UNSIGNED NOT NULL,  -- 1, 2, ... per edition
    tablet_slug VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    title VARCHAR(120) NULL,
    notes VARCHAR(2000) NULL,
    version INT UNSIGNED NOT NULL,  -- the edition's version when released
    width INT UNSIGNED NOT NULL,
    height INT UNSIGNED NOT NULL,
    boxes JSON NOT NULL,  -- [{id, box, sign, source}]
    merged_from JSON NULL,
    contributors JSON NOT NULL,  -- usernames
    created_by BIGINT UNSIGNED NULL,
    created_at DATETIME(6) NOT NULL,
    CONSTRAINT uq_release_number UNIQUE (set_id, number),
    INDEX ix_release_tablet (tablet_slug, created_at),
    -- Releases are permanent: an edition with releases cannot be deleted (migration-integrity).
    CONSTRAINT fk_release_set FOREIGN KEY (set_id) REFERENCES box_set(id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by) REFERENCES `user`(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- One vote per user per tablet, for one release; changing it replaces it.
CREATE TABLE IF NOT EXISTS edition_vote (
    tablet_slug VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    release_id BIGINT UNSIGNED NOT NULL,
    created_at DATETIME(6) NOT NULL,
    PRIMARY KEY (tablet_slug, user_id),
    INDEX ix_vote_release (release_id),
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE,
    CONSTRAINT fk_vote_release FOREIGN KEY (release_id) REFERENCES edition_release(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- An admin may choose a tablet's accepted edition over the vote, with a reason everyone sees.
-- Rows are kept: the current override is the one not cleared, and there is at most one per
-- tablet (uq_override_active, on a column that is the slug while the row is active).
CREATE TABLE IF NOT EXISTS edition_override (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    tablet_slug VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    release_id BIGINT UNSIGNED NOT NULL,
    admin_id BIGINT UNSIGNED NULL,
    comment VARCHAR(1000) NOT NULL,
    created_at DATETIME(6) NOT NULL,
    cleared_at DATETIME(6) NULL,
    cleared_by BIGINT UNSIGNED NULL,
    clear_comment VARCHAR(1000) NULL,
    active_slug VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin
        GENERATED ALWAYS AS (IF(cleared_at IS NULL, tablet_slug, NULL)) STORED,
    INDEX ix_override_tablet (tablet_slug, created_at),
    CONSTRAINT uq_override_active UNIQUE (active_slug),
    CONSTRAINT fk_override_release FOREIGN KEY (release_id) REFERENCES edition_release(id) ON DELETE RESTRICT,
    FOREIGN KEY (admin_id) REFERENCES `user`(id) ON DELETE SET NULL,
    FOREIGN KEY (cleared_by) REFERENCES `user`(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Every grant and removal of voting rights, with the admin's reason.
CREATE TABLE IF NOT EXISTS vote_right_change (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL,
    admin_id BIGINT UNSIGNED NULL,
    granted BOOLEAN NOT NULL,
    reason VARCHAR(500) NOT NULL,
    created_at DATETIME(6) NOT NULL,
    INDEX ix_vote_right_user (user_id, created_at),
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE,
    FOREIGN KEY (admin_id) REFERENCES `user`(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- When each user last opened each corpus glyph (scholars' workbench, story I), so a glyph shows a
-- bubble with the activity on it since. glyph_key is "<tablet slug>:<position>" (the scholars'
-- transcription position, as glyph annotations use).
CREATE TABLE IF NOT EXISTS glyph_seen (
    user_id BIGINT UNSIGNED NOT NULL,
    glyph_key VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    seen_at DATETIME(6) NOT NULL,
    PRIMARY KEY (user_id, glyph_key),
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Tablets a user bookmarked (scholars' workbench, story K), listed first on the Tablets page.
CREATE TABLE IF NOT EXISTS tablet_bookmark (
    user_id BIGINT UNSIGNED NOT NULL,
    tablet_slug VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    created_at DATETIME(6) NOT NULL,
    PRIMARY KEY (user_id, tablet_slug),
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Notifications (scholars' workbench, story I): a message and a link for each person a change
-- concerns (a share, a comment on their copy, a mention, a vote, an override, a merge of their
-- boxes, their voting rights). Read ones are kept until the user's account is deleted.
CREATE TABLE IF NOT EXISTS notification (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL,
    -- backend/app/notifications.py KINDS (test_state_machine_integrity keeps them in step).
    kind ENUM('share', 'comment', 'mention', 'vote', 'override', 'merge', 'voting_rights', 'invite_request')
        CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    actor_id BIGINT UNSIGNED NULL,
    message VARCHAR(300) NOT NULL,
    link VARCHAR(300) NULL,
    tablet_slug VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
    created_at DATETIME(6) NOT NULL,
    read_at DATETIME(6) NULL,
    INDEX ix_notification_user (user_id, id),
    INDEX ix_notification_unread (user_id, read_at),
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE,
    FOREIGN KEY (actor_id) REFERENCES `user`(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- State-machine invariants the database enforces (migration-integrity/301). ------------------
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

-- Invite-only sign-up (REGISTRATION_MODE=invite): requests for an invite, and the invites.
-- A request is pending until an admin approves or rejects it; one email has at most one pending
-- request (pending_email is NULL once decided, so a unique key allows any number of those).
CREATE TABLE IF NOT EXISTS invite_request (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(255) NOT NULL,  -- lower case, trimmed
    reason VARCHAR(1000) NOT NULL,
    status ENUM('pending', 'approved', 'rejected') NOT NULL DEFAULT 'pending',
    pending_email VARCHAR(255) AS (IF(status = 'pending', email, NULL)) STORED,
    created_at DATETIME(6) NOT NULL,
    decided_by BIGINT UNSIGNED NULL,
    decided_at DATETIME(6) NULL,
    announced_at DATETIME(6) NULL,  -- when the admins were told about it (batched)
    UNIQUE KEY uq_invite_request_pending (pending_email),
    INDEX ix_invite_request_status (status, id),
    INDEX ix_invite_request_announced (announced_at),
    CONSTRAINT ck_invite_request_decided CHECK ((status = 'pending') = (decided_at IS NULL)),
    FOREIGN KEY (decided_by) REFERENCES `user`(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- A single-use invite link for one email address. Only the token's SHA-256 is stored.
CREATE TABLE IF NOT EXISTS invite (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    token_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    email VARCHAR(255) NOT NULL,  -- lower case, trimmed
    created_by BIGINT UNSIGNED NULL,
    created_at DATETIME(6) NOT NULL,
    expires_at DATETIME(6) NOT NULL,
    used_at DATETIME(6) NULL,
    used_by BIGINT UNSIGNED NULL,
    revoked_at DATETIME(6) NULL,
    request_id BIGINT UNSIGNED NULL,
    CONSTRAINT uq_invite_token UNIQUE (token_hash),
    INDEX ix_invite_email (email),
    -- used and revoked exclude each other; a link expires after it was made
    CONSTRAINT ck_invite_not_used_and_revoked CHECK (used_at IS NULL OR revoked_at IS NULL),
    CONSTRAINT ck_invite_expiry CHECK (expires_at > created_at),
    FOREIGN KEY (created_by) REFERENCES `user`(id) ON DELETE SET NULL,
    FOREIGN KEY (used_by) REFERENCES `user`(id) ON DELETE SET NULL,
    FOREIGN KEY (request_id) REFERENCES invite_request(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Admin-made one-time links to set a new password (migration-auth). Only the token's SHA-256 is
-- stored; a link is replaced by the next one for the same account and expires after 24 hours.
CREATE TABLE IF NOT EXISTS password_reset (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    token_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    created_by BIGINT UNSIGNED NULL,
    created_at DATETIME(6) NOT NULL,
    expires_at DATETIME(6) NOT NULL,
    used_at DATETIME(6) NULL,
    CONSTRAINT uq_password_reset_token UNIQUE (token_hash),
    CONSTRAINT ck_password_reset_expiry CHECK (expires_at > created_at),
    INDEX ix_password_reset_user (user_id, used_at),
    FOREIGN KEY (user_id) REFERENCES `user`(id) ON DELETE CASCADE,
    FOREIGN KEY (created_by) REFERENCES `user`(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- migration-privacy/501_privacy_moderation.sql (account deletion, image sharing choice, moderation).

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

-- migration-accounts/601_account_states.sql (suspended accounts; suspensions in the moderation log).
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
