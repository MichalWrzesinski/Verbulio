# TASK-047 Use Brevo SMTP for transactional mail

Status: DONE

Match the existing VPS relay setup with Brevo SMTP on port 2525 and required
STARTTLS. Share the transport across registration, manual confirmation and
password reset. Accept SMTP credentials from Actions through the existing
deployment channel and preserve the preceding runtime config on rollback.
Check each message and the SMTP settings without external delivery in CI.
