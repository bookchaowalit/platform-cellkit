# SPEC-004 — Publisher heartbeat

Standard: ADR-0004 (TDD + SDD).

| Field | Value |
|---|---|
| Spec ID / version | SPEC-004 / 1.0 |
| Status | approved |
| Owner (maker) | Claude Code (monitoring coverage audit 2026-11-29) |
| Approver | Owner (bookchaowalit), "ok" to option 1 of the audit follow-ups, 2026-11-29 |
| Requirement links | knowledge store `plans/monitoring-coverage/AUDIT-2026-11-29.md` gap C: the outbox publishers have no heartbeat, so a stopped cron or a failing sweep goes unnoticed |

## 1. Intent

`<cell>-publish` (the hourly outbox sweep to the platform graph) reports each run to the uptime
Worker as heartbeat `<cell>-publisher`, the Railway service name, so the Worker alerts when runs
stop or fail.

## 2. Behaviour

- AC-01: with `MONITOR_URL` and `HEARTBEAT_TOKEN` set, every run POSTs `{ok, failed: [...]}` to
  `<MONITOR_URL>/heartbeat/<cell>-publisher` with the bearer token. `ok` is true only when the run
  exits 0; `failed` names the part: `config` (token or platform URL missing), `publish` (any event
  failed), `crash` (an exception, re-raised unchanged).
- AC-02: without either variable nothing is sent and the run is unchanged.
- AC-03: https only; no redirects (a 3xx never carries the token); its own User-Agent (the edge
  WAF answers 403 to Python-urllib); any error is logged to stderr by type and never changes the
  exit code or masks the original exception.
- AC-04: the request has a 15 s timeout.

## 3. Out of scope

The Worker's heartbeat specs (platform-uptime-worker `src/targets.ts`), Railway variables, cells
with their own publisher (decisions, habits, platform-empire tasks).

## 4. Rollback

Unset `MONITOR_URL` on the publisher service (AC-02), or pin the previous kit.
