---
description: What to do when a release or a gateway connection breaks
---

# Incident Response Runbook

For maintainers. It covers a broken release and the gateway problems that users
report most. The release steps themselves are in
[Release Operations](RELEASE_OPERATIONS.md).

## Severity

| Level | Meaning                                             | Example                                                                  | Aim                       |
| ----- | --------------------------------------------------- | ------------------------------------------------------------------------ | ------------------------- |
| P0    | The integration breaks Home Assistant or every user | Crash on startup, login fails for everyone, lights switch off on restart | Same day: fix or withdraw |
| P1    | A main feature is broken, a workaround exists       | Covers stop responding after a reconnect                                 | Within days               |
| P2    | Minor bug or wrong state in one setup               | Wrong unit on one sensor                                                 | Next release              |
| P3    | Documentation, enhancement                          | Typo                                                                     | When convenient           |

## A release is broken

A published release and its tag are immutable. Do not delete or move them.

1. Open an issue that says which version is affected and what users should do
   (for example "stay on 1.2.2" or "use Redownload in HACS to go back").
2. Fix the problem through a normal pull request.
3. Publish a new patch version as a release candidate and then a stable release,
   as in [Release Operations](RELEASE_OPERATIONS.md). Skip the candidate only
   for a P0 where the fix is a one-line revert, and say so in the pull request.
4. Edit the notes of the broken release on GitHub and add a line that points to
   the fixed version.
5. Comment on the affected issues. Reporters or the maintainer close them.

## Gateway problems

**Entities unavailable, log shows connection errors**

1. Look at the `luxor_living` log (Settings → System → Logs). Enable debug
   logging in the options if the cause is not obvious.
2. Call `luxor_living.reload` (Developer tools → Actions). This logs in again,
   releases stale tunneling sessions and rebuilds the connection.
3. If it keeps failing, restart the IP1 gateway. The IP1 has few tunneling
   slots, and stale sessions can lock it up (see
   [#141](https://github.com/phismith91/luxorliving/issues/141)). The
   integration refreshes its session every 4 hours and recovers a tunnel that
   reports connected but acknowledges nothing, but a stuck gateway can still
   need a restart.

**Login fails or Home Assistant shows a repair**

The gateway rejected the credentials. Check the REST API user name and password,
then use the repair or reauthentication prompt to enter new ones.

**Circuit breaker stays open**

The breaker opens after repeated failures when enabling tunneling or connecting.
It closes by itself after a cooldown. If the cause is gone and it stays open,
call `luxor_living.reload`. Look for `rejected by circuit breaker` in the log to
confirm.

**Values are old after an outage**

Telegrams sent while the connection was down are not read again
([#269](https://github.com/phismith91/luxorliving/issues/269)). Toggling the
device or calling `luxor_living.reload` refreshes the state.

**Setup form hangs or entities are missing after adding a new `.lxp` file**

Check the log for parser errors, use **Reconfigure** to upload the file again,
and raise **Discovery timeout** in the options if entities are missing at
startup.

## What to ask a reporter for

- Integration version and Home Assistant version.
- The `luxor_living` log with debug level, from the start of the problem.
- The diagnostics download (enable **Allow diagnostics** first). Passwords are
  redacted.
- Whether `Tunneling` or `Routing` is used and how many gateways exist.

Never ask for the `.lxp` file in public. It contains personal data. Ask for the
smallest anonymised excerpt that shows the problem.

## After the incident

Write a short postmortem in `docs/postmortems/`: what happened, why, how it was
found, what changes so it does not repeat. Add a test for the cause.
