-- The schema the numbered migrations start from: the first `user` table, before roles (080),
-- the unique username (fix-29) and voting (203). scripts/schema_drift.py builds a database from
-- this file and every migration in order, and checks it matches one built from init.sql.
CREATE TABLE IF NOT EXISTS `user` (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    email VARCHAR(255) NOT NULL,
    username VARCHAR(255) NOT NULL,
    password VARCHAR(255) NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_user_email UNIQUE (email)
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci;
