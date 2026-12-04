# TASK-048 Require account email confirmation after seven days

Status: DONE

Give each account seven days from its creation timestamp to confirm the
address. The deadline applies to existing accounts. The server checks current
confirmation status before category and session operations, including
operations on a previously started session. The account and its saved
progress remain intact. Guests and account management remain available.

Show the deadline on the learning entry page, and use the K-08 confirmation
layout when learning is paused. Link to the existing settings action to
request another message. Recheck access after confirmation without requiring
a fresh login. The CI fixture verifies owner isolation and the transition
from grace to blocked to confirmed without outbound email.
