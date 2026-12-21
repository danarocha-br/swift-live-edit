"""The control socket's contract, as a number the helper reports in `status` (slice 10 step 14).

A plugin update leaves the helper that was already running in place, so the new launcher can reach an older helper. It
checks this number before `start` and `rebuild` and never sends either to a helper below it: an older helper would run the
old setup. A helper that reports no number is 0. Bump it when a `start` or `rebuild` sent to an older helper would do
something the user wasn't told about, and add a line here.

1: setup asks before it forces the app closed (`app-didnt-close`; TERM only with `force`, after the user's yes).
"""
CTL_PROTOCOL = 1
