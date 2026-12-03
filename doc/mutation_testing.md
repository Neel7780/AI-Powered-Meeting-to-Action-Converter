# Mutation Testing Report — ActionPulse

- **Course:** IT314 Software Engineering, Autumn 2026–27, DA-IICT
- **Team:** Group G-10, AI-Powered Meeting-to-Action Converter
- **Verification date:** 3 December 2026 (IST)
- **Project baseline:** `c8af835`, with the SRT parser correction described below
- **Course reference:** Prof. Saurabh Tiwari, *39. Mutation Testing* (`ref/39. Mutation Testing.pdf` in the course materials)

## 1. Verified outcome

The expanded suite killed **696 of 762 mutants (91.34%)**, up from **466 (61.15%)**. That is **230 additional kills** and a **30.18 percentage-point** increase. The scoped suites grew from 52 to 100 passing backend tests and from 20 to 25 passing frontend tests.

The original suite had 8 timeouts and 288 survivors. The expanded suite had 11 timeouts and 55 survivors. Counting timeouts separately as detections gives **92.78%** (707/762, up from 474/762). No candidate was syntax-invalid and no runner or import errors occurred.

The earlier report recorded 509 mutants against two older source revisions, with no checked-in runner or per-mutant evidence. This study uses a new operator set on the current scoped code. Its before-and-after comparison uses identical production source, mutations, and runner settings. The test suites are the only variable.

## 2. Method and course alignment

Slides 2–9 distinguish code execution coverage from a test's ability to detect a fault. Each generated mutant is one small syntactic edit to the original program. The original program must first pass the suite. Each mutant is then tested in isolation, and a failing test kills it. Slides 10–13 show why a useful test must reach the edit, cause a different state, and observe the difference in an assertion. The study applies both parts of the exercise. It first measures the existing suite, then adds assertions for reachable survivors and reruns the same mutants.

Slides 15–17 distinguish stillborn, trivial, equivalent, and interesting live mutants and group mutation operators by the kind of mistake they model. Slides 19–25 illustrate value, decision, and statement edits, including off-by-one boundaries. The ActionPulse runner uses these categories.

| Category | Operators | Example in this study |
| --- | --- | --- |
| Value | `VAL_NUM` (integer + 1), `VAL_BOOL` (boolean flip) | Change SRT seconds-per-hour from 3,600 to 3,601. |
| Decision | `ROR` (relational replacement), `LCR` (logical connector replacement), `NEG` (negate an `if` condition) | Change `rowsDesc.length > safeLimit` to `>= safeLimit`. |
| Statement | `AOR` (arithmetic replacement), `ASR` (assignment operator replacement), `SDL` (delete `break` or `continue`), `RET` (replace a return value with `None` or `null`) | Reverse a caption loop increment or remove an early exit. |

Slides 38–43 discuss MuJava and PIT for Java. ActionPulse uses pytest and the Node test runner, so this study generates Python edits from the standard-library AST and TypeScript edits from the installed TypeScript compiler AST. The [runner](testing/mutation/run.py) validates syntax, runs each mutant in a temporary worker copy, and restores the original source before the next test process. The scoped tests use fixtures and simulated responses, with no Supabase, Bedrock, or deployment access. [PIT operator documentation](https://pitest.org/quickstart/mutators/)

### Scope and scoring

- **Backend:** eight parser, date, and caption-cleaning modules. Each mutant ran against `test_parsers.py`, `test_dates.py`, and `test_caption_cleaner.py`. The original suite came from `bf5f4fb`.
- **Frontend:** `chatHelpers.ts`. Each mutant ran against the complete `chatPhase0.test.ts` suite. The original tests also came from `bf5f4fb`.
- **Environment:** Python 3.11.2, pytest 9.1.1, Node 24.20.0, TypeScript 6.0.3. Six workers and a 5 s limit per mutant. Each candidate had the same runner and timeout in both comparison runs.
- **Outcomes:** A test-run failure counted as **killed** and a passing suite as **survived**. The runner records timeouts, syntax-invalid candidates, import crashes, and unexpected runner errors separately. A timeout is evidence that the run did not complete within the limit.
- **Raw mutation score:** killed ÷ valid mutants executed. A second figure includes timeouts as detections. Confirmed equivalent examples remain in the denominator because survivor equivalence was reviewed selectively. Residual defect density, discussed on slides 14 and 42, requires evidence beyond these results.

## 3. Complete before-and-after results

| Module | Mutants | Original kills | Final kills | Final timeouts | Final survivors | Original score | Final score |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All modules** | 762 | 466 | 696 | 11 | 55 | 61.15% | 91.34% |
| **Backend** | 473 | 263 | 417 | 11 | 45 | 55.60% | 88.16% |
| **Frontend** | 289 | 203 | 279 | 0 | 10 | 70.24% | 96.54% |
| `backend/app/utils/dates.py` | 31 | 21 | 29 | 0 | 2 | 67.74% | 93.55% |
| `backend/app/parsers/__init__.py` | 13 | 13 | 13 | 0 | 0 | 100.00% | 100.00% |
| `backend/app/parsers/clean.py` | 6 | 6 | 6 | 0 | 0 | 100.00% | 100.00% |
| `backend/app/parsers/docx.py` | 9 | 7 | 9 | 0 | 0 | 77.78% | 100.00% |
| `backend/app/parsers/srt.py` | 62 | 38 | 54 | 3 | 5 | 61.29% | 87.10% |
| `backend/app/parsers/text.py` | 92 | 50 | 81 | 0 | 11 | 54.35% | 88.04% |
| `backend/app/parsers/vtt.py` | 92 | 55 | 72 | 8 | 12 | 59.78% | 78.26% |
| `backend/app/services/caption_cleaner.py` | 168 | 73 | 153 | 0 | 15 | 43.45% | 91.07% |
| `frontend/src/utils/chatHelpers.ts` | 289 | 203 | 279 | 0 | 10 | 70.24% | 96.54% |

The [summary CSV](testing/mutation/summary.csv) gives both runs by module and operator family. The [raw evidence ZIP](testing/mutation/mutation-evidence.zip) contains the two passing baseline logs for each run and per-mutant CSV files with stable IDs, locations, original and replacement text, outcomes, and failing test diagnostics.

## 4. How the test suite improved

| Area | What the original suite missed | Added test behavior |
| --- | --- | --- |
| Deadline conversion | The host already resolved Indian time zones. The fallback was rarely reached. | Simulate unavailable time-zone data, require the fixed UTC+05:30 offset for both Kolkata aliases, verify previous-day rollover, and verify failure for an unsupported alias. |
| Transcript timing | Zero-hour subtitle fixtures could mask arithmetic edits. Adjacent indexless cues and exact speaker-length boundaries were under-tested. | Assert full speaker, text, and timestamp results for SRT and VTT, including a nonzero hour and millisecond precision. Exercise 40- and 41-character plain-text speaker labels, zero anchors, and timestamp interpolation. |
| Transcript fallback formats | Installed libraries can hide fallback paths. | Force the standard-library DOCX fallback and verify the extracted paragraphs and speakers. |
| Captions | Tests did not distinguish several borderline revisions, short utterances, or two simultaneous speaker histories. | Verify exact and outside revision-window limits, stale renders, overlapping dialogue, speaker preservation, and filler handling. |
| Chat state and paging | Exact limit and last-read equality were missing. Existing 2xx tests used common status values. Some state races never returned to the first workspace. | Exercise exact page size and timestamp boundaries, HTTP 199/200/299/300, the 200-entry cache, coalesced requests, stale workspaces, sign-out, and DM profile fallbacks. |

**SRT defect found during the original-program check.** A valid indexless cue could lose its preceding dialogue because the parser treated any line before a timing line as a cue number. The correction requires a numeric index in that lookahead. The added regressions cover adjacent indexless dialogue, empty cues, and numeric dialogue at end of file. Both scored runs use the corrected parser, so the score improvement measures the added tests rather than a production-code difference.

### Representative survivor triage

| Surviving mutation | Explanation |
| --- | --- |
| Delete the `continue` at the end of the date parser's format loop. | Equivalent within that loop. The next iteration begins in either case. |
| Delete the date parser's `break` after a successful `HH:MM` parse. | The only remaining format requires seconds. That parse fails and leaves the successful time value intact. |
| Delete the empty-line break while reading an SRT cue. | The public parser cleans and removes empty lines before entering this loop, so the deleted branch is unreachable through that entry point. |
| Increase the initial generation ID in the chat workspace loader. | Generation IDs are private and only compared for equality. With an identical sequence of supported requests, shifting every ID by one preserves those comparisons. |
| Replace `false` with `null` inside a DM lookup's `find` predicate. | Both values reject an element in `Array.find`. The function returns the same conversation or the same `null` fallback. |

Surviving changes outside those examples require individual triage. The score covers the nine selected modules and the listed operators. It cannot establish application-wide test adequacy.

## 5. Reproduce and verify

Run from the repository root after installing the backend's test dependencies and the locked frontend dependencies. Point `--node` to Node.js 24 if your default `node` is older. The target source is the current working tree in both commands.

```bash
backend/.venv/bin/python doc/testing/mutation/run.py \
  --tests-ref bf5f4fb --output /tmp/actionpulse-mutation-original

backend/.venv/bin/python doc/testing/mutation/run.py \
  --output /tmp/actionpulse-mutation-expanded
```

The runner requires a new or empty output directory. Compare `outcome` by mutant `id` between the two `mutants.csv` files. Each output also includes the unmutated pytest and Node test logs. Read the syntax-invalid, crash, error, and timeout categories separately from assertion kills.

The full backend regression run passed **614** tests and skipped 5 live Supabase/Bedrock checks. Parser and utility line coverage reached **97.43%**, exceeding the 80% CI gate. The configured frontend test suites and the production build passed.
