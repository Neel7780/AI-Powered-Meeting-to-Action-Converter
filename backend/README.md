# ActionPulse Backend (Python 3.11+ / FastAPI)

> **Role:** Ingestion parsers, Amazon Bedrock extraction, meeting summaries, chat, follow-up drafts, review/approval endpoints, and task creation.

---

## 1. Quick Start

### Step 1: Create and Activate Virtual Environment
Inside `backend/`:
```bash
python3 -m venv venv
source venv/bin/activate
```

### Step 2: Install Core Dependencies
Install the existing requirements (including `langchain-aws`):
```bash
pip install -r requirements.txt
```

### Step 3: Configure Environment Variables
Copy `.env.example` to `.env`:
```bash
cp .env.example .env
```
Fill in `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, the Bedrock settings, and the optional Gemini fallback key:

```dotenv
AWS_BEARER_TOKEN_BEDROCK=your-bedrock-api-key
AWS_REGION=us-east-1
BEDROCK_MODEL_ID=amazon.nova-lite-v1:0
LLM_PROVIDER_ALLOWLIST=bedrock,gemini
GEMINI_API_KEY=your-gemini-api-key
GEMINI_MODEL=gemini-3.1-flash-lite
```

Generate the key in the Amazon Bedrock console under **API keys**. It is a bearer
API key, not an AWS access-key/secret-key pair. Keep it in `backend/.env` locally
and the backend's environment settings on Render; never put it in frontend variables.
Gemini is called only when Bedrock fails and Gemini is allow-listed and configured.
Keep both keys in backend environment settings; never put them in frontend variables.

Bedrock is the primary provider. All AI features share its `ChatBedrockConverse` client in
`app/services/llm/bedrock.py`, with Gemini used as the configured failure fallback. The Bedrock model must support the Converse API
and tool calling for structured extraction, summaries, and chat. Use a model ID
or inference profile ID available to your account in the configured region;
for example, `us.amazon.nova-lite-v1:0` is a US inference profile alternative.
The client caps responses at 4,096 tokens and uses a 60-second read timeout with
up to two SDK retries. Existing transcript grounding, consent checks, review gates,
and deterministic fallbacks remain in place.

Bedrock is billed by usage; AWS credits have account-specific eligibility and expiry.
Confirm that your selected model is covered before using real meetings. Token usage
and the Bedrock model ID are recorded in `llm_runs`; `est_cost_inr` is left null
because the previous Gemini rates do not apply. Check AWS Billing for actual charges.

References: [AWS API-key setup](https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys-use.html),
[LangChain Bedrock integration](https://docs.langchain.com/oss/python/integrations/chat/bedrock).

Offline checks: `python -m pytest tests`. Live Bedrock tests are opt-in:
set `RUN_LIVE_BEDROCK_TESTS=1` and a real `AWS_BEARER_TOKEN_BEDROCK` to run them.

### Step 4: Run FastAPI Development Server
```bash
uvicorn main:app --reload --port 8000
```
- API will run at: `http://localhost:8000`
- Interactive Swagger API docs: `http://localhost:8000/docs`

---

## 2. Core Architectural Responsibilities

1. **Privileged Supabase Client:**
   The backend uses the Supabase **Service-Role Key** to perform verified mutations that the frontend RLS blocks:
   ```python
   import os
   from supabase import create_client, Client

   url = os.environ.get("SUPABASE_URL")
   key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
   supabase: Client = create_client(url, key)
   ```

2. **Endpoints to Build in Sprint 1:**
   * `POST /api/meetings/{id}/extract`
     * Reads canonical transcript text.
     * Calls Amazon Bedrock through LangChain with structured schema output.
     * Inserts candidate items into `public.extracted_items` (defaults to `review_status = 'needs_review'`).
   * `POST /api/meetings/{id}/approve`
     * Receives item approval request from organiser.
     * Updates `extracted_items` (sets `review_status = 'approved'`, `reviewed_by = user_id`, `reviewed_at = now()`).
     * Inserts confirmed task into `public.tasks` and assignees into `public.task_assignees`.
     * (Optional) Sends immediate assignment email via SMTP.
   * `GET /health`
     * Uptime check endpoint queried every 10 min to keep Render from sleeping.

3. **Check Constraint Gotcha:**
   When updating `extracted_items`, remember the `extracted_review_chk` constraint: `review_status = 'approved'` **requires** `reviewed_by` and `reviewed_at` to be non-null in the same update!

---

## 3. Supabase Auth Configuration (Required)
When setting up a new Supabase project for this backend, you must manually configure the following in the dashboard:
- Providers: **Email (password + magic link)** and **Google**.
- **"Confirm email" MUST BE ON** (invites rely on this).
- **Custom SMTP MUST BE CONFIGURED** using the credentials from BE-2 (Supabase built-in is heavily rate-limited).
- JWT Expiry: **900s (15 min)**.
- Refresh-Token Rotation: **ON**.
- Set **Authentication → URL Configuration → Site URL** to `https://ai-powered-meeting-to-action-conver.vercel.app`.
- Add `https://ai-powered-meeting-to-action-conver.vercel.app/auth/confirm` to **Redirect URLs** for signup and resend. For local signup, also add `http://localhost:3000/auth/confirm` (Vite's default) and `http://localhost:5173/auth/confirm` if you use port 5173. Keep the existing redirect entries for other flows, including `/reset-password` on each origin that uses Supabase password reset emails.
- In **Authentication → Email Templates → Confirm sign up**, use `{{ .ConfirmationURL }}` as the confirmation link. Supabase verifies the link before sending the browser to `/auth/confirm`.
- If an older email points at the wrong host, request a fresh confirmation email from the signup screen or the sign-in screen after an unconfirmed-email error.

## Schedule 24-hour deadline reminders

1. In the Supabase project's Vault, set `actionpulse_backend_url` to the HTTPS
   origin of that project's Render backend. Set `tick_secret` to the backend's
   `INTERNAL_TICK_SECRET` value. Update an existing Vault entry if necessary.
2. As the project database admin, run [schedule-reminders.sql](../supabase/schedule-reminders.sql)
   in the Supabase SQL Editor. If `actionpulse-tick` already exists, use the same
   database role that owns it. The script enables the extensions and configures
   that named job to call `POST /internal/tick` every minute.
3. In Supabase Cron, check the `actionpulse-tick` run history. A successful run
   queues the HTTP request. In `net._http_response`, also verify a `200` response
   with `tick: ok` and `db: connected`. A `401` means the Vault secret and the
   backend secret need to match.
4. On a test project, assign an incomplete task with a deadline within 24 hours
   to a test workspace member. Check their in-app notification and email after
   the next tick. Check that a second tick creates no duplicate reminder.

## GitHub App integration

Setup, migration, access-control behavior, local development and verification are documented in
[the GitHub integration guide](../doc/github_integration.md).

### Deployment dependencies

Render installs the packages in `requirements.txt` with the Linux x86_64 Python 3.11
constraints in `requirements-linux-py311.lock`. Update those constraints when changing a
deployment dependency and run the dependency audit in CI. The diarization worker uses its
own constraints for the CPU deployment. The audit checks the upstream versions of the
PyTorch CPU wheels because their local version suffixes are specific to the wheel index.

### Google Calendar credential cutover

Configure `CALENDAR_TOKEN_ENCRYPTION_KEY` with a Fernet key and
`CALENDAR_OAUTH_STATE_SECRET` with a separate random secret of at least 32 bytes
in the Render service. The old backend reads `CALENDAR_ENCRYPTION_SECRET`.
Leave its value in place while the old backend is running. The new variable can
be provisioned independently.

Before production rollout, verify the Google OAuth client ID, client secret,
and authorized redirect URI against the target frontend. In staging, run the
updated backend with both new secrets and apply the calendar credential
migration. Reconnect a previously linked test account and verify it can fetch
events.

Schedule a maintenance window for the production cutover. Supabase migrations
and Render deploys run independently after a merge. The migration disables
legacy calendar connections while preserving their metadata. When the migration
runs first, the database rejects writes in the old token format until the
updated backend is running. Verify both deployments before asking users to
reconnect. Check connection status and fetch events with a previously connected
account before ending the window.
