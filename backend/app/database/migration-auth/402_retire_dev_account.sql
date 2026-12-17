-- Rerunnable migration. Select the application database before running.
--
-- The development account (dev@ase3.com / dev) used to be created by init.sql and is now only in
-- dev-seed.sql. Any account still using its published password loses that password and its
-- roles. Nothing is deleted (its work stays), and nothing ever creates the account again; an
-- admin can give it a new password with a reset link from the Admin page if it is needed.
UPDATE `user`
SET password = '!disabled: the published development password was removed',
    is_admin = FALSE,
    is_reviewer = FALSE
WHERE password = 'pbkdf2_sha256$600000$c131c210dfbcd7f1103c170d34f25f56$200b07591435d567598aecf533471cd64e06fefa58c8c1332b56822a8c740c6c';

DELETE FROM user_session
WHERE user_id IN (
    SELECT id FROM `user`
    WHERE password = '!disabled: the published development password was removed'
);
