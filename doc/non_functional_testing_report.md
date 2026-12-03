# Non-Functional Testing Report — ActionPulse

- **Course:** IT314 Software Engineering, Autumn 2026–27
- **Project:** AI-Powered Meeting-to-Action Converter (ActionPulse), Group 10
- **Verification date:** 3 December 2026 (IST)
- **Repository baseline:** `9ce7515`
- **References:** IT314 class slides, *38. NF Testing* (`ref/38. NF Testing.pdf` in the course materials), [SRS](refined.md), and [Final Project Specification §8.2](FINAL_PROJECT_SPEC.md#82-non-functional-targets)

## 1. Executive summary

Both public deployments returned HTTP 200. The Render health endpoint reported a connected database. A deployment security finding remains open, with details shared privately with the project owner. Production authentication and authorization need to be rechecked after remediation.

The current backend suite recorded **561 passed, 5 skipped** in 7.10 s, with **92.03% coverage of parsers and utilities** against the CI gate of 80%. The five skips cover two live Bedrock checks and three live Supabase RLS checks. The frontend production build and both suites invoked by `npm test` passed under Node.js 24.

Apache JMeter exercised the local FastAPI workspace statistics, velocity, and analytics routes with synthetic data. Section 4 gives the measured timings and the scope of the evidence. Production capacity, real-model extraction latency and quality, and demo-week availability remain open.

## 2. NFR classification and traceability

Slides 17–19 classify requirements as product, organizational, and external, and distinguish a general goal from a measurable criterion. The SRS supplies the thresholds below.

| Type | ID | Requirement and acceptance criterion | Verification status |
| --- | --- | --- | --- |
| Product | NFR-01 | Warm end-to-end extraction p95 ≤ 45 s for a 30-minute transcript (~4,500 words), with asynchronous processing shown in the UI. | **Partial.** The offline integration suite verifies `202` acceptance and result persistence. Measure from submission to ready/failed in a live-provider benchmark. |
| Product | NFR-02 | English extraction precision ≥ 85% and recall ≥ 80% on 50 labelled transcripts. | **Pending.** Existing extraction fixtures cover validation and refinement. |
| Product | NFR-03 | Assignee accuracy ≥ 80% when assignments are explicit. | **Pending.** Tests confirm unresolved owners remain unassigned and flagged. A labelled owner benchmark is outstanding. |
| Product | NFR-04 | Hinglish precision and recall ≥ 70% on 25 labelled transcripts. | **Pending.** Record the provider and model used. The SRS names Sarvam/Gemini while the current backend offers Bedrock/Gemini. |
| Organizational | NFR-05 | Estimated extraction cost ≤ ₹5 ($0.06) across 100 benchmark runs, with ₹0 actual project spend. | **Pending.** Token logging exists. Estimate cost from logged usage and provider pricing, then confirm billed spend separately. |
| Organizational | NFR-06 | Stay within the specified free-tier allowances, with a DB-backed keep-alive every 10–14 min. | **Partial.** Deployment configuration and a successful live health probe were checked. Quota usage and scheduler history require dashboard evidence. |
| Product | NFR-07 | Retry notification failures after +1, +5, and +15 min, with idempotency. | **Gap.** Duplicate prevention is covered. The assignment email failure path stores a +1 min `next_attempt_at`. Review found no matching consumer for that schedule or evidence of the +5/+15 min retry stages. |
| External | NFR-08 | Keep privileged secrets out of client code and Git, delegate password hashing to Supabase Auth, and protect integration tokens as specified. | **Open.** CI defines a Gitleaks job. The frontend key check logs an error for a service-role JWT. Live secret scan, deployed key settings, token storage compliance, and the Render environment finding remain open. |
| Product | NFR-09 | At least 95% of assignment notifications dispatched within 2 min of approval. | **Pending.** Compare approval and send timestamps using `notifications.sent_at` and a defined denominator for eligible assignments. |
| Product | NFR-10 | At most three reminder/overdue nudges per user per day, with excess merged into a daily digest. | **Gap.** Individual reminder paths have tests. Review found no shared daily cap/digest in those paths. |
| Product | NFR-11 | Primary flows usable at 375 px and above, tap targets ≥ 44 px, Lighthouse Accessibility ≥ 90, and current Chrome, Firefox, Edge, and Safari support. | **Partial.** See the browser evidence in §5. |
| Product | NFR-12 | At least 99% of scheduled keep-alive checks succeed between 09:00 and 19:00 IST during demo weeks. | **Pending.** Calculate this from the full monitoring history. |
| External | CR-01 | Require AI consent and human approval before AI-extracted tasks are published. | **Pass, offline.** Consent, No-AI rejection, review, and task publication are exercised in the existing integration tests. |

The final project specification also defines review efficiency (10 items in under 2 min), board performance (100 concurrent users, p95 ≤ 800 ms, 5,000 tasks/workspace), additional security targets, and retention. Those targets lack acceptance evidence in this run.

## 3. Deployment smoke checks

| Request | HTTP | Elapsed | Observed evidence |
| --- | ---: | ---: | --- |
| Vercel `GET /` | 200 | 543 ms | Returned the ActionPulse HTML entry point. |
| Render `GET /health` | 200 | 335 ms | Returned `healthy`, database `connected`, and app version `0.1.0`. |

Each URL received one read-only request. These timings describe those requests. The deployed Git revisions were unverified. The Render cold-start scenario and demo-window uptime are unmeasured. Render documents that Free services can spin down after 15 minutes without inbound traffic. [Render Free instance behavior](https://render.com/docs/free#spinning-down-on-idle)

## 4. Performance, load, stress, and volume

Slides 9–13 distinguish **performance** (response time and throughput), **load** (behavior as users or transactions increase), **stress** (behavior beyond capacity), and **volume** (behavior as stored data grows). Slide 30 names JMeter for the class load-testing demonstration. JMeter drives HTTP traffic and measures responses. Browser rendering, keyboard interaction, and visual checks use browser tooling. [Apache JMeter documentation](https://jmeter.apache.org/)

### Setup and acceptance criteria

- **Tool and environment.** Apache JMeter 5.6.3 on Java 17, CLI mode. JMeter and one Uvicorn process ran on the same host over loopback. FastAPI used an in-memory SQLite substitute for Supabase and one synthetic workspace identity for all virtual users. The load runs kept the fixture at 20 meetings and 200 tasks. The isolated volume run kept the 20 meetings and raised the task count to 5,000.
- **Operational mix.** Each virtual user read workspace statistics, velocity, and all-time analytics in sequence with 200 ms before each request. Each route represented one third of this synthetic workload. Load, volume, and recovery stages used 20 iterations per user. The brief stress stage used five. A single iteration warmed each fixture first.
- **Assertions.** Each response had to return HTTP 200 and the expected task count for workspace statistics and analytics, or the expected meeting count for velocity. A failed assertion counted as an error. The exploratory screening threshold was **p95 < 2,000 ms per route and < 1% failed samples per stage**. It is a local test threshold. The project separately specifies the 800 ms board target and the 45 s extraction target.
- **Deployment scope.** Concurrent traffic stayed on localhost. Vercel permits deployment load testing only on Enterprise plans under its stated policy. [Vercel load testing policy](https://vercel.com/kb/guide/what-s-vercel-s-policy-regarding-load-testing-deployments)

### JMeter results

| Stage | Users | Ramp (s) | Seeded tasks | Samples | p95 (ms), all routes | Requests/s | Errors | Local target |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Baseline | 1 | 1 | 200 | 60 | 18 | 4.7 | 0 | Pass |
| Load | 10 | 5 | 200 | 600 | 28 | 35.0 | 0 | Pass |
| Load | 25 | 5 | 200 | 1,500 | 162 | 76.1 | 0 | Pass |
| High load | 50 | 2 | 200 | 3,000 | 426 | 113.4 | 0 | Pass |
| After high load | 1 | 1 | 200 | 60 | 19 | 4.7 | 0 | Pass |
| Volume | 1 | 1 | 5,000 | 60 | 156 | 3.3 | 0 | Pass |
| Stress | 250 | 2 | 200 | 3,750 | 2,359 | 116.0 | 0 | Fail (p95) |
| After stress | 1 | 1 | 200 | 60 | 20 | 4.7 | 0 | Pass |

JMeter reported the total p95 across all samples and separate percentiles for each sampler. The pass criterion uses the individual route p95 values. [Sampler results (CSV)](testing/jmeter_results.csv) · [Raw JMeter and browser evidence (ZIP)](testing/actionpulse-nft-evidence.zip)

At 250 users, throughput rose from 113.4 to 116.0 requests/s compared with 50 users, while aggregate p95 rose from 426 ms to 2,359 ms. All assertions still passed, but every route exceeded the 2,000 ms local p95 threshold. The following single-user run returned to 20 ms aggregate p95 with no errors. The test locates an overload condition for the combined local test environment. The exact saturation point and hosting capacity require separate measurement.

With one user and 5,000 tasks, workspace statistics and analytics returned the expected task count. Velocity returned all 20 expected meetings. Aggregate p95 rose from 18 ms to 156 ms. These results verify the named reads at this fixture size. The board workflow, Supabase pagination and RLS, and real transcript processing require separate tests.

### Reproduce

Open the [JMeter test plan](testing/workspace_reads.jmx) in JMeter to inspect its three samplers and assertions. From the repository root, start the [fixture server](testing/serve_nft_fixture.py) using the backend's installed dependencies.

```bash
PYTHON_DOTENV_DISABLED=1 ENVIRONMENT=test backend/.venv/bin/python doc/testing/serve_nft_fixture.py --tasks 200
```

In a second terminal, run JMeter in CLI mode. Use a fresh output directory and result file for each run.

```bash
jmeter -n -t doc/testing/workspace_reads.jmx \
  -Jusers=25 -Jramp=5 -Jloops=20 -Jtasks=200 \
  -l /tmp/actionpulse-25.jtl -j /tmp/actionpulse-25.log -e -o /tmp/actionpulse-25-report
```

Use `-Jloops=1` with one user for warm-up, and the settings in the results table for measured runs. Restart the fixture with `--tasks 5000` for volume and set `-Jtasks=5000` to match. Review the CLI-generated dashboard for p95, throughput, and error rate. [JMeter CLI and dashboard documentation](https://jmeter.apache.org/usermanual/generating-dashboard.html)

## 5. Other test categories and evidence

| Class category | Evidence and outcome |
| --- | --- |
| Security and privacy, slide 13 | Offline tests passed for workspace/meeting access rules, task review roles, private channels and meetings, CORS preflights, and No-AI restrictions. The LLM prompt delimits untrusted transcript content and the offline extraction fixture exercises source-quote validation with a scripted provider response. Live RLS and provider behavior remain unverified. The Render environment finding remains open. |
| Stability and availability, slides 13 and 21–29 | Tests exercised `/health` returning 503 on DB failure and `/internal/tick` returning a degraded DB status on a failed ping. For NFR-12, a monitor should count missed scheduled probes and degraded responses as failures, then report successful probes ÷ scheduled probes in the demo window. Long-running failure intensity and mean time between failures remain unmeasured. |
| Robustness, slide 14 | Backend tests covered invalid requests, database constraints exercised through the SQLite fixture, and failed extraction transitioning to `failed` and allowing re-extraction. The LLM failure was simulated. |
| Compatibility and data conversion, slide 14 | Parser and date tests covered TXT, VTT, SRT, DOCX, and relative deadlines. Calendar and GitHub workflows have mocked integration checks. End-to-end compatibility across meeting platforms and external integrations remains unverified. |
| Configuration and back-to-back testing, slide 15 | Existing tests cover AI-enabled and No-AI flows, and exercise provider configuration and fallback behavior. SQLite provides repeatable offline checks for selected data constraints. Live provider comparison and production Postgres behavior require separate evidence. |
| Usability and accessibility, slide 15 | The local sign-in and sign-up screens both rendered at 375 px with no document-level horizontal overflow and scored 100/100 in Lighthouse Accessibility. Manual criteria measured through Chrome automation failed for the controls below. Full primary workflows and the cross-browser matrix remain pending. |

### Browser checks at 375 px

Ran Lighthouse 13.7.0 and Chrome 158 against the local Vite production build at 375 × 812 CSS px. Keyboard checks tabbed through each screen without submitting the forms.

| Check | Sign in | Sign up |
| --- | --- | --- |
| Lighthouse Accessibility (target ≥ 90) | 100 | 100 |
| Page width (target 375 px without horizontal overflow) | 375 px | 375 px |
| Password visibility button (target ≥ 44 × 44 px and keyboard access) | 16 × 16 px, skipped by Tab | 16 × 16 px, skipped by Tab |
| Primary submit button (target height ≥ 44 px) | 42 px | 42 px |
| Password reset button (target height ≥ 44 px) | 18 px | — |

The build succeeded and warned about the size of the main JavaScript chunk (4.53 MB minified, 1.26 MB gzip). This is a build-size observation. Browser load time remains unmeasured.

## 6. Reliability operational profile and design trade-offs

Musa's operational profile on slide 27 identifies initiators and operations, measures their occurrence rates, and divides each rate by the combined rate. The team identified organisers (upload, extract, review and approve), team members (board, chat and workspace reads), the extension (capture and sync), and the scheduler (keep-alive and reminders). Production occurrence rates are unknown. The three equal-weight read operations in §4 cover a single synthetic profile. Use health-monitor and application usage history to derive a representative mix before a longer reliability run. Report failure intensity as failed operations per 1,000 requests or per hour and record the measurement window.

Slide 8 describes design trade-offs. Human review adds a step and gives organisers control over what is published. The free hosting tier limits cost and introduces cold-start risk. Asynchronous extraction lets the client show progress while the backend completes the work. No-AI mode protects private meeting content by disabling AI processing for the meeting.
