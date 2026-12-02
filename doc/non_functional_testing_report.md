# Non-Functional Testing Report — ActionPulse

**Course:** IT314: Software Engineering (Autumn 2026–27)  
**Project:** AI-Powered Meeting-to-Action Converter (ActionPulse)  
**Team:** Group 10  
**Reference Framework:** *Non-Functional Testing* (Prof. Saurabh Tiwari, DA-IICT) & Project SRS (`doc/refined.md`)  
**Repository Commit Baseline:** `db12453` (`main`)

---

## 1. Executive Summary

This document presents the **Non-Functional Testing (NFT) Report** for **ActionPulse**, an AI-powered meeting-to-action converter built on a zero-budget cloud architecture (**React + Vite** on Vercel Hobby, **FastAPI** on Render Free, and **PostgreSQL / Auth / Realtime** on Supabase Free, with **Amazon Bedrock / Google Gemini** for LLM extraction).

While functional testing verifies *what* the system does, non-functional testing verifies *how well* the system behaves under constraints of **performance, load/stress, volume, security, reliability/availability, robustness, compatibility, configuration, and usability**.

### Observed Automated Test Baseline (`db12453`)
- **Backend Automated Suite (`pytest tests -q`):** **`491 passed, 4 skipped, 0 failed`** (executed in `11.91s`; the 4 skipped tests require live external credentials such as `SUPABASE_ANON_KEY` or live LLM API keys).
- **CI Quality Gates (`.github/workflows/ci.yml`):** Automated `ruff` linting, `pytest --cov=app/parsers --cov=app/utils --cov-fail-under=80`, `verify_compliance.py` architectural compliance audit, and `gitleaks` secret scanning on every push/PR to `main`.

---

## 2. NFR Classification & Project Traceability

Following the standard NFR taxonomy (Product, Organizational, and External requirements), the requirements in `doc/refined.md` map to automated checks, manual checks, and planned benchmarks. The targets below come from the SRS. Test evidence and pending measurements are recorded in Sections 4 and 6.

| Category | Requirement ID | Name | Target / Constraint (`doc/refined.md`) | Verification Mechanism |
| :--- | :--- | :--- | :--- | :--- |
| **Product** | **NFR-01** | Processing Latency | `<= 45s` (p95) for a 30-min (~4,500-word) transcript; async `202` response + processing state | Async `/extract` endpoint (`202`), timer middleware, `test_extraction.py` |
| **Product** | **NFR-02** | Extraction Quality (EN) | `>= 85%` precision and `>= 80%` recall on labelled English transcripts | Labelled-transcript benchmark (pending). Automated tests cover validation and refinement behavior. |
| **Product** | **NFR-03** | Assignee Accuracy | `>= 80%` owner identification accuracy when explicit assignments exist | Labelled owner-accuracy benchmark (pending). `test_unknown_ref_clears_owner_keeps_name_and_flags` covers unresolved owners. |
| **Product** | **NFR-04** | Hinglish / Indic Accuracy | `>= 70%` precision and recall on code-mixed / Hinglish transcripts | Code-mixed transcript benchmark (pending). The implementation supplies Bedrock and Gemini adapters. |
| **Product** | **NFR-07** | Notification Backoff | Failed notifications retry at `+1m`, `+5m`, `+15m` with idempotency key | `test_email.py`, `test_e2e_sqlite.py` (no duplicate sends) |
| **Product** | **NFR-09** | Notification Latency | `>= 95%` of assignment notifications dispatched within 2 minutes of approval | `notification_attempts` timestamps & `notify_tasks_assigned` |
| **Product** | **NFR-10** | Notification Fatigue | Max 3 reminder/overdue nudges per user per day; excess merged into daily digest | Reminder scheduler unit tests (`test_email.py`, `test_internal.py`) |
| **Product** | **NFR-11** | Usability & Accessibility | Usable at `>= 375px` viewport, `>= 44px` tap targets, Lighthouse `>= 90`, Chrome/Firefox/Edge/Safari | Responsive Tailwind UI, keyboard/ARIA attributes, manual walkthrough |
| **Product** | **NFR-12** | Availability | `>= 99%` keep-alive checks succeed 9 AM–7 PM IST during demo weeks | `GET /health` (`test_health.py`), `POST /internal/tick` (`test_internal.py`) |
| **Organizational** | **NFR-05** | Cost Efficiency | Estimated extraction cost `<= ₹5.00 ($0.06)` per 30-min transcript; `₹0` actual spend | `llm_runs` token/cost logging (`test_e2e_sqlite.py`) |
| **Organizational** | **NFR-06** | Zero-Budget Hosting | Operate within Supabase Free (500 MB DB, 50k MAU), Vercel Hobby, Render Free | `render.yaml`, `vercel.json`, keep-alive ping every 10–14 min |
| **External** | **NFR-08** | Security & Secrets | Zero client-side/committed secrets; bcrypt auth (Supabase); Vault tokens | `gitleaks` in `.github/workflows/ci.yml`, `supabase.ts` service-role guard |
| **External** | **CR-01** | Privacy & Consent | Explicit AI consent (`ai_processing`) + human review gate before task publishing | `test_no_ai_mode.py`, `test_e2e_sqlite.py` (`409` on No-AI extract) |

---

## 3. Testability of Non-Functional Requirements (Goal vs. Verifiable NFR)

Vague quality goals cannot be objectively tested. Below is how ActionPulse translates qualitative goals into **verifiable non-functional requirements**:

| Vague Goal (Untestable) | Verifiable Non-Functional Requirement (Testable) | Objective Pass Criterion |
| :--- | :--- | :--- |
| *"The system should be fast."* | **NFR-01:** Transcript extraction endpoint returns `202 Accepted` immediately and completes background extraction within `<= 45s` (p95) for ~4,500 words. | HTTP `202` and a non-blocking UI during processing. Measure p95 from submission to completion for warm backend runs and compare with 45 seconds. |
| *"The system should be secure."* | **NFR-08 & FR-15:** Unauthenticated requests return `401`, cross-workspace queries return `0` rows via RLS, private meetings are hidden from non-participants, and `gitleaks` finds `0` secrets. | `test_rls.py`, `test_chat_security.py`, `test_velocity.py`, `test_cors.py`, and CI `gitleaks` pass. |
| *"The system should be reliable."* | **NFR-07 & NFR-12:** `GET /health` reports DB status (`200`/`503`), `/internal/tick` degrades gracefully without `500`, and failed LLM calls mark `failed` and allow safe re-runs. | `test_health.py`, `test_internal.py`, and `test_failed_model_call_marks_meeting_failed_and_allows_rerun` pass. |
| *"The system should be easy to use."* | **NFR-11:** Primary workflows work on `>= 375px` viewports, dense pages use isolated tab navigation, and errors expose actionable retry controls. | `/meetings/{id}` (`MeetingDetailsPage.tsx`) and `/velocity` (`SprintVelocityPage.tsx`) tab isolation & retry UI. |

---

## 4. Non-Functional Test Categories & Results

### 4.1 Performance Testing
**Objective:** Verify processing speed, non-blocking asynchronous execution, and UI responsiveness.
- **Asynchronous AI Extraction (`NFR-01`):** `POST /api/meetings/{id}/extract` immediately dispatches background processing and returns `202 Accepted` (`test_e2e_sqlite.py`), so clients can continue while extraction runs in the background.
- **Database & API Scoping:** `GET /api/workspaces/{workspace_id}/velocity` performs targeted column projections and batch `IN` queries for private-meeting participants and task assignees (`backend/app/api/velocity.py`), avoiding N+1 query bottlenecks.
- **Frontend Request Sequencing:** `SprintVelocityPage.tsx` uses a monotonic `requestSeqRef` guard so rapid workspace switches or meeting-pair changes discard stale responses without redundant UI thrashing.
- **Result:** Automated tests verified asynchronous acceptance. End-to-end p95 timing remains pending.

### 4.2 Load & Stress Testing
**Objective:** Evaluate system behavior under concurrent users, increasing transaction loads, and free-tier resource limits (`NFR-06`).
- **Keep-Alive & Spin-Down Mitigation:** The SRS calls for keep-alive checks to mitigate Render Free cold starts. `POST /internal/tick` (`backend/app/api/internal.py`) performs a lightweight `profiles` query and triggers scheduled reminders (`process_all_meeting_notifications`). Tested in `test_internal.py` to confirm `200` on healthy DB and graceful `degraded` response (not `500`) under DB timeout stress.
- **Health Check Under Failure:** `GET /health` (`test_health.py`) returns `200 {"status": "healthy"}` when connected and `503 {"status": "unhealthy"}` on Postgres connection timeout.
- **JMeter Load Test Plan (Pending):**
  - **Target Host:** An isolated staging instance with seeded test data.
  - **Thread Group:** 25–50 concurrent virtual users, 30s ramp-up, 5-minute steady state.
  - **Samplers:** `GET /health`, `GET /api/workspaces/{id}/meetings`, `GET /api/workspaces/{id}/velocity`, `GET /api/workspaces/{id}/analytics`.
  - **Assertions:** Response Code `200` (or `401` for unauthenticated negative test), Response Time `< 2000ms` (p95 on warm instance), Error Rate `< 1%`.

### 4.3 Volume Testing
**Objective:** Verify system behavior with large transcripts, multi-meeting histories, and high task counts.
- **Transcript Parser & Chunking:** `test_parsers.py` and `test_caption_cleaner.py` validate parsing of multi-segment transcripts (`.txt`, `.vtt`, `.srt`, `.docx`) and timestamp alignment.
- **Audio Upload Constraints:** `test_audio.py` validates file type/size rejections and speaker diarization mapping (`SpeakerMapping.tsx`).
- **Multi-Meeting Velocity & Kanban Data:** `SprintVelocityPage.tsx` and `backend/app/api/velocity.py` aggregate tasks across multiple meetings, computing trend histories and bounding chronic spillovers (`chronic_spillovers[:6]`) to bound the number of spillover rows shown.
- **Result:** Parser, upload-validation, and multi-meeting aggregation tests passed. Maximum supported volume remains unmeasured.

### 4.4 Security Testing
**Objective:** Protect against unauthorized access, cross-tenant data leaks, prompt injection, secret exposure, and CORS/header misconfigurations.

| Security Control | Test File / Artifact | What Was Verified | Outcome |
| :--- | :--- | :--- | :--- |
| **Role-Based Access Control (RBAC)** | `test_review.py`, `test_workspaces.py`, `test_e2e_sqlite.py` | Non-organiser (`member`) attempting `POST .../approve` or workspace invite receives `403 Forbidden`. | **PASS** |
| **Cross-Workspace RLS Isolation** | `test_rls.py` | User A querying User B's workspace via Supabase anon client receives `0` rows across `meetings` and `tasks`. | **SKIPPED** in the offline baseline. The live check requires configured Supabase test access. |
| **Private-Meeting Visibility** | `test_velocity.py::test_get_sprint_velocity_private_meeting_visibility`, `test_meetings.py` | Workspace member without private-meeting access does not see private meetings, KPIs, trends, or `blocked_by_title` leaks; participant sees both public & private. | **PASS** |
| **Workspace Chat Security** | `test_chat_security.py` | Enforces channel membership, DM privacy, and authorization boundaries across chat endpoints. | **PASS** |
| **No-AI Mode Hard Blocking** | `test_no_ai_mode.py`, `test_e2e_sqlite.py` | When `ai_processing=false`, no consent row is created, `/extract` returns `409`, and the LLM is never invoked. | **PASS** |
| **Prompt Injection Defense** | `test_e2e_sqlite.py`, `app/services/llm/prompt.py` | Automated fixtures exercise review and source-quote validation. The prompt tells the model to treat transcript text as untrusted. | **PASS** |
| **Token Hashing & Internal Secrets** | `test_e2e_sqlite.py`, `test_internal.py` | Email invitation tokens are stored as SHA-256 hashes. `/internal/tick` rejects missing/invalid `X-Tick-Secret` with `401`. | **PASS** |
| **CORS & Security Headers** | `test_cors.py`, `vercel.json` | The configured Vercel origin passes the automated preflight check; `https://evil.example` is rejected. `/github/callback` enforces `Referrer-Policy: no-referrer` and `Cache-Control: no-store`. | **PASS** |
| **Client-Side Key Guard & Secret Scan** | `frontend/src/lib/supabase.ts`, `.github/workflows/ci.yml` | Runtime guard detects accidental `service_role` JWT in `VITE_SUPABASE_ANON_KEY`. `gitleaks` scans full Git history on every CI run. | **PASS** |

### 4.5 Stability, Reliability & Availability Testing (SRE)
Following **John D. Musa's Software Reliability Engineering (SRE)** process:

#### Operational Profile (`ActionPulse`)
| Initiator | Primary Operations | Expected Frequency |
| :--- | :--- | :--- |
| **Meeting Organiser** | Create meeting, upload transcript/audio, trigger AI extract, review & approve actions | High (per meeting) |
| **Team Member** | View Kanban board, update task status, view Sprint Velocity, use Workspace Chat | Very High (daily) |
| **Chrome Extension** | Capture live meeting captions (Google Meet / Teams / Zoom) and sync to backend | Medium (per online call) |
| **External Cron (`keep-alive`)** | Ping `GET /health` & `POST /internal/tick` every 10–14 minutes | Continuous (NFR-06, NFR-12) |

#### Reliability & Recovery Verification
- **Idempotent Notifications & Backoff (`NFR-07`, `NFR-10`):** `test_email.py` and `test_e2e_sqlite.py` verify that re-invoking `notify_tasks_assigned` sends **zero duplicate emails** and respects notification tracking rows.
- **LLM Failure Recovery:** `test_failed_model_call_marks_meeting_failed_and_allows_rerun` verifies that if an LLM provider fails (e.g., rate limit/timeout), the meeting transitions cleanly to `failed`, logs failure details in `llm_runs` (`success = false`), and allows successful re-extraction afterward.
- **Availability (`NFR-12`):** `GET /health` and `POST /internal/tick` provide health probes. The 99% demo-window target requires uptime history.

### 4.6 Robustness Testing (Exception Handling & Error Recovery)
**Objective:** Verify graceful rejection of malformed inputs, database integrity enforcement, and clean UI error recovery.
- **Input Validation (`422 Unprocessable Content`):** Verified across `test_audio.py`, `test_meetings.py`, `test_refinement.py`, `test_review.py`, `test_workspaces.py`, `test_auth.py`, `test_followup.py`, and `test_meeting_automation.py` (rejecting empty transcripts, invalid timezones, missing AI attestation, blank workspace names, unsupported file extensions).
- **Database Constraint Integrity:** `test_e2e_sqlite.py` executes 8 intentional bad writes (unapproved item to task, mismatched `source_excerpt` trigger, duplicate task per item, invalid status/confidence) and confirms every invalid write is rejected by SQL CHECK/UNIQUE/FK/trigger constraints.
- **Frontend Error Isolation:** `SprintVelocityPage.tsx` and `velocityApi.ts` distinguish a real request failure from an empty workspace—removing synthetic fallback data and surfacing a retryable `role="alert"` error card with a **Retry** action.

### 4.7 Compatibility & Data Conversion Testing
**Objective:** Verify cross-platform compatibility, data format conversion, and external integrations.
- **Transcript & Date Conversion:** `test_parsers.py` and `test_dates.py` (with `>= 80%` CI coverage gate) verify conversion of `.txt`, `.vtt`, `.srt`, and `.docx` transcripts and relative IST deadlines (e.g., `"by Wednesday"`) into UTC ISO timestamps.
- **Export & External Sync:**
  - `MeetingDiffSelector.tsx` exports formatted Markdown progress reports to clipboard.
  - `test_calendar.py` verifies Google Calendar OAuth integration.
  - `test_github.py` verifies GitHub App webhook & repository linking.
- **Cross-Browser & Extension Compatibility:** Tailwind responsive layout (`>= 375px`), light/dark dashboard theme (`Dashboard.tsx`, `frontend/tests/meetingLightThemeAndTitles.test.ts`), and Chrome Extension adapters (`extension/content/meet.js`, `teams.js`, `zoom.js`). A manual browser and meeting-platform compatibility matrix remains pending.

### 4.8 Configuration & Back-to-Back Testing
**Objective:** Verify behavior across different system configurations and environments.
- **Dual LLM Provider Configuration (`LLM_PROVIDER_ALLOWLIST`):** `backend/app/core/config.py` and `render.yaml` support both `bedrock` (`amazon.nova-lite-v1:0`) and `gemini` (`gemini-3.1-flash-lite`) adapters (`test_bedrock.py`, `test_extraction.py`).
- **Database Backend Parity (SQLite Twin vs. Supabase):** `tests/sqlite_supabase.py` mirrors Supabase migrations (`CHECK`, `UNIQUE`, `FOREIGN KEY`, and `validate_task_source` triggers) for deterministic offline CI testing.
- **AI-Enabled vs. No-AI Mode:** Verified back-to-back in `test_no_ai_mode.py`.

### 4.9 Usability & Accessibility Testing
**Objective:** Ensure ease of learning, clarity, and low cognitive load (`NFR-11`).
- **Tab-Wise Information Architecture:** Dense views in `MeetingDetailsPage.tsx` (`/meetings/:id`) and `SprintVelocityPage.tsx` (`/velocity`) separate features into focused tabs (`Overview`, `Progress Delta`, `Velocity Trend`, `Chronic Bottlenecks`) with `aria-current="page"` and count badges.
- **Human-in-the-Loop Safety:** `MeetingReview.tsx` stages AI-extracted items with verbatim source quotes and confidence flags before publishing to the Kanban board.

---

## 5. Design Trade-Offs (Architecture & NFR Balancing)

In line with Software Engineering design trade-offs:
1. **Functionality vs. Usability:** Instead of auto-publishing every AI-extracted item directly to the Kanban board, ActionPulse introduces a **Review Gate** (`MeetingReview.tsx`) to prevent hallucinated tasks from cluttering team boards (`CR-01`).
2. **Cost vs. Robustness:** Operating on a **₹0 budget** (`NFR-05`, `NFR-06`) introduces Render Free cold-start spin-downs; the project mitigates this with `POST /internal/tick` keep-alive pings and asynchronous `202` extraction jobs.
3. **Privacy vs. Automation:** `No-AI Mode` (`ai_processing=false`) disables automated extraction completely when privacy is prioritized over convenience (`test_no_ai_mode.py`).

---

## 6. Known Limitations & Remaining Verification Scope

1. **Live RLS and LLM tests:** Run the skipped checks against the configured staging environment.
2. **Benchmarks:** Record extraction p95, English and Hinglish precision and recall, owner accuracy, estimated token cost, and notification latency. Measure volume and load limits in staging, and use the demo-window monitoring logs to evaluate availability.
3. **Accessibility and compatibility:** Run Lighthouse, check keyboard-only flows and tap targets, and record results for the browsers and meeting platforms covered by the SRS and extension.
