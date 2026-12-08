-- Replace the email with the account you want to inspect.
SELECT
    user_id,
    fullname,
    email,
    role,
    two_factor_enabled,
    two_factor_verified,
    two_factor_generation,
    CASE
        WHEN two_factor_secret_enc IS NULL THEN 'No authenticator secret'
        ELSE 'Authenticator secret exists'
    END AS secret_state
FROM users
WHERE LOWER(email) = LOWER('agent@example.com');
