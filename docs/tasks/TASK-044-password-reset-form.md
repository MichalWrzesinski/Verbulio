# TASK-044 Password reset request form

Status: DONE

Expose the password reset request from sign-in and from an expired reset link.
Use the K-01 and K-02 prototype layouts. Submit only over HTTPS and display the
same acknowledgement for all HTTP 202 responses, without echoing the address
or promising delivery. Preserve the form when a request fails.

Verify validation, duplicate-submit protection, generic acknowledgement,
retry after failure, and staging navigation.
