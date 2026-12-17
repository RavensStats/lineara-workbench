USE ase3;

SELECT username, COUNT(*) AS account_count
FROM `user`
GROUP BY username
HAVING COUNT(*) > 1;

DELETE duplicate_account
FROM `user` AS duplicate_account
INNER JOIN `user` AS kept_account
    ON duplicate_account.username = kept_account.username
    AND duplicate_account.id > kept_account.id;

SELECT ROW_COUNT() AS deleted_duplicate_accounts;

-- DDL commits implicitly in MySQL; a later ALTER failure does not undo DELETE.
-- Rerunnable: the constraint is added only if it is not there yet (the schema drift check
-- applies every migration twice).
SET @statement = IF(
    (SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'user' AND CONSTRAINT_NAME = 'uq_user_username') = 0,
    'ALTER TABLE `user` ADD CONSTRAINT uq_user_username UNIQUE (username)',
    'DO 0');
PREPARE statement FROM @statement;
EXECUTE statement;
DEALLOCATE PREPARE statement;
