# TASK-046 Request confirmation after registration

Status: DONE

Queue the first confirmation link after a successful HTTPS registration when
confirmation delivery is enabled. Keep the existing registration response
independent of the mail provider. Do not send on conflicts or outcome reads.
Reuse the existing token lifetime. If a link has already been issued,
the automatic request leaves it intact. Manual resend retains its cooldown. The queue is bounded
and in memory. A restart, overload or provider failure can leave delivery
unconfirmed. The user can request another link in account settings.
