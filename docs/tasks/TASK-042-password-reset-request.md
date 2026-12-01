# TASK-042 Password reset link requests

Status: DONE

Accept password reset requests behind the existing HTTPS, client and IP guards. A bounded in-process queue keeps account lookup and email delivery outside the HTTP response, so matching and unknown addresses take the same response path. Disabled delivery returns a generic unavailable response. Enabled delivery acknowledges requests even when the queue is full to keep overload from exposing worker activity. Requests in memory can be lost when a process is replaced. An acknowledgement does not promise email delivery. Issuance reuses the database cooldown and no transport retry is performed.

Enable only with PasswordReset__SendEnabled, PasswordReset__PageUrl and the existing EmailConfirmation Brevo sender credentials. Keep delivery disabled on shared staging until the intended recipient and real delivery tests are configured.
