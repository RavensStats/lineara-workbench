-- Additive, rerunnable migration. Select the application database before running.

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
