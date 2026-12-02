# Mutation Testing Report — ActionPulse (AI-Powered Meeting-to-Action Converter)

**Course:** IT 314: Software Engineering (Autumn 2026–27) · **Institute:** DA-IICT  
**Instructor:** Prof. Saurabh Tiwari  
**Project:** ActionPulse — AI-Powered Meeting-to-Action Converter  
**Team:** Group G-10 (Team Lead: Neel Khatri)  
**Date:** 02 December 2026  

---

## 1. Executive Summary

Code coverage tools report **how much of the source code is executed** during testing, but they cannot verify **how much of the code's behavior is actually checked** by test assertions. Following the IT 314 fault-based testing methodology, we performed **Mutation Analysis** and **Mutation Testing** across ActionPulse's core backend (Python / FastAPI) and frontend (TypeScript / React) utility layers.

- **Total Mutants Evaluated:** **509** syntactically valid, single-operator mutants across **9 core modules** (**1,242 LOC**)
  - **Backend (Python 3.13 + PyTest):** **482 mutants** across 8 modules (`app/utils/dates.py`, `app/parsers/*`, `app/services/caption_cleaner.py`) evaluated against **52** unit tests
  - **Frontend (TypeScript + Node Test Runner):** **27 mutants** in `frontend/src/utils/chatHelpers.ts` evaluated against **10** unit tests
- **Overall Results:**
  - **Killed:** **294** (**277** backend + **17** frontend)
  - **Killed via Timeout (Infinite Loop):** **15** (backend)
  - **Survived (Live):** **200** (**190** backend + **10** frontend)
  - **Overall Raw Mutation Score:** **60.71%** (`309 / 509`)
    - Backend Raw Score: **60.58%** (`292 / 482`)
    - Frontend Raw Score: **62.96%** (`17 / 27`)
- **Highest-Confidence Modules (100.00% Mutation Score):**
  - `backend/app/parsers/clean.py` (`6 / 6`)
  - `backend/app/parsers/docx.py` (`9 / 9`)
  - `backend/app/parsers/__init__.py` (`13 / 13`)

Analysis of the surviving mutants identified both **Equivalent Mutants** (e.g., defensive dead checks already guaranteed by upstream sanitation) and **Genuine Live Mutants** caused by missing boundary conditions (e.g., `00`-hour-only SRT fixtures, missing exact `limit` pagination boundaries, and untested `tzdata`-missing fallback branches). Section 7 documents concrete test-suite augmentations designed to kill these live mutants.

---

## 2. Theoretical Foundation & Alignment with IT 314

### 2.1 Why Code Coverage Is Not Enough
Traditional white-box metrics (statement coverage, branch coverage, LCSAJ, MCDC) verify *execution reachability*, not *oracle strength*. A test suite can achieve high line coverage while failing to assert critical boundary behaviors, off-by-one loop limits, or arithmetic errors.

Mutation testing is a **structural, fault-based testing method** grounded in the idea of *learning from common programming mistakes*:
1. Given original program $P$ and test suite $T$ (which passes on $P$).
2. Systematically apply **single mutation operators** (small, syntactically valid modifications representing low-level coding slips) to produce a sequence of mutants $P_1, P_2, \dots, P_n$.
3. Execute $T$ against each mutant $P_j$.
4. **Dead (Killed) Mutant:** $T$ fails on $P_j$ (an assertion detects behavioral divergence). The mutant is of no further use.
5. **Live (Survived) Mutant:** $T$ still passes on $P_j$. Either $P_j$ is an **equivalent mutant**, or $T$ is **inadequate** and needs augmentation.

### 2.2 Mutation Score & Residual Defect Density (RDD)
$$\text{Raw Mutation Score} = \frac{\text{Killed Mutants}}{\text{Total Mutants}} \times 100\%$$

$$\text{Adjusted Mutation Score} = \frac{\text{Killed Mutants}}{\text{Total Mutants} - \text{Equivalent Mutants}} \times 100\%$$

Both scores count test failures and timeouts together. The tables also list timeouts separately.

- **Mutation Analysis:** Measuring how well an existing test suite $T$ detects the selected mutations. Residual defect density counts estimated remaining defects per KLOC and requires evidence beyond a mutation score.
- **Mutation Testing:** The iterative process of inspecting live mutants and **augmenting $T$** with stronger test cases until non-equivalent mutants are killed.

### 2.3 The Reachability → Infection → Propagation (RIP) Model
For a test case in $T$ to kill a mutant $P_j$, three necessary conditions must hold:
1. **Reachability:** Execution must reach the mutated statement/expression.
2. **Infection:** The mutated statement must produce an internal program state different from $P$ (e.g., mutating `hours * 3600` to `hours // 3600` causes *no* infection when `hours == 0`).
3. **Propagation:** The infected internal state must propagate to an observable output/return value checked by an assertion in $T$.

### 2.4 Classification of Mutants
| Mutant Type | Course Definition | Handling in ActionPulse Study |
| :--- | :--- | :--- |
| **Stillborn Mutants** | Syntactically incorrect; rejected by compiler/parser. | Prevented pre-execution by validating every Python mutant with `ast.unparse()` + `compile()` and checking TypeScript syntax via Node.js. |
| **Trivial Mutants** | Killed by almost any test case in $T$. | e.g., `NEG` (condition negation on primary parser branches) — killed at **91.58%** (backend) and **100.00%** (frontend). |
| **Equivalent Mutants** | Syntactically different from $P$, but semantically identical for all inputs. | Manually triaged from survived mutants and excluded when computing Adjusted Mutation Score (e.g., `dates_028`, `dates_029`, `srt_042`, `chatHelpers_021`). |
| **Interesting / Live Mutants** | Behave differently from $P$ on some inputs, yet survive $T$. | Primary targets for test-suite augmentation (Section 7). |

---

## 3. Mutation Operators & Tooling Methodology

### 3.1 Tooling Context (Java MuJava / PIT vs. Python / TypeScript)
The IT 314 course demonstrates **MuJava** (meta-mutant generation with Java reflection) and **PIT (Pitest)** for Java applications. Because ActionPulse is built on **Python 3.13 (FastAPI)** and **TypeScript (React 19 / Vite)**, we implemented an automated, isolated-sandbox mutation runner tailored to our stack:

- **Backend Engine (`ast` + `pytest`):** Parses each target `.py` module into an Abstract Syntax Tree (`ast`), clones the AST per mutation site, injects a single operator change, verifies compilability, and runs the module's `pytest` suite (`-x -q`, 10-second timeout) across 6 isolated temporary worker copies.
- **Frontend Engine (TypeScript + `node --test`):** Applies targeted single-line operator mutations to `frontend/src/utils/chatHelpers.ts` in an isolated temporary workspace and executes `node --test --experimental-strip-types tests/chatPhase0.test.ts`.
- **Safety Guarantee:** All mutations execute inside ephemeral temp directories (`tempfile.mkdtemp`), leaving the repository source files completely unmodified.

### 3.2 Operators Implemented (Mapped to IT 314 Taxonomy)

| Course Category | Operator Code | Description & Examples | Equivalent MuJava / PIT Operator |
| :--- | :--- | :--- | :--- |
| **Value Mutations** | `VAL_NUM` | Perturb numeric constants (`0 -> 1`, `1 -> 0`, `n -> n + 1`, `900 -> 600`, `5000 -> 5001`). | Constant / Literal Replacement |
| **Value Mutations** | `VAL_BOOL` | Flip boolean literals (`True <-> False`, `true <-> false`). | Boolean Literal Replacement |
| **Decision Mutations** | `ROR` | Replace relational operators (`<` ↔ `<=`, `>` ↔ `>=`, `==` ↔ `!=`, `is` ↔ `is not`, `in` ↔ `not in`). Models off-by-one & boundary slips. | **ROR** (Relational Operator Replacement) |
| **Decision Mutations** | `LCR` | Replace logical connectors (`and` ↔ `or`, `&&` ↔ `\|\|`). Models precedence/condition mistakes. | **LCR** (Conditional / Logical Connector Replacement) |
| **Decision Mutations** | `NEG` | Negate `if` branch conditions (`if cond:` → `if not cond:`). | Condition Negation |
| **Statement Mutations** | `AOR` | Replace arithmetic operators (`+` ↔ `-`, `*` ↔ `//`, `/` ↔ `*`, `%` ↔ `*`). | **AOR** (Arithmetic Operator Replacement) |
| **Statement Mutations** | `UOI` | Flip compound assignment / unary increment directions (`+=` ↔ `-=`). | **UOI** (Unary Operator Insertion) |
| **Statement Mutations** | `SDL` | Delete control-flow / guard statements (`break`/`continue` → `pass`, `return expr` → `return None`, delete cleanup calls). | **SDL** (Statement Deletion) |

*Note on Object-Oriented Operators:* Class-level OO operators covered in IT 314 (such as `AMC`, `IHD`, `IOD`, `IOP`, `ISK`, `OMR`, `JTD` in MuJava) apply primarily to deep Java class hierarchies. ActionPulse's backend modules follow a functional/service-oriented Python architecture with Pydantic schemas (`BaseModel`) and FastAPI dependency injection, making traditional intra-method Value, Decision, and Statement operators the highest-value fault model for our codebase.

---

## 4. Scope & Test Suite Baseline

The report records a passing baseline for both selected suites. The backend source and tests match commit `fd38225`. The 272-line frontend helper and its 10 tests match commit `c2b160e`, before the later Workspace Chat fixes. Both baselines can be rerun with the test commands described above.

| Layer | Target Modules | LOC | Test Suite Executed | Baseline Result |
| :--- | :--- | ---: | :--- | :--- |
| **Backend Utilities** | `app/utils/dates.py` | 87 | `tests/test_dates.py` (13 tests) | 13 passed |
| **Backend Parsers** | `app/parsers/clean.py`, `text.py`, `vtt.py`, `srt.py`, `docx.py`, `__init__.py` | 616 | `tests/test_parsers.py` (34 tests) | 34 passed |
| **Backend Services** | `app/services/caption_cleaner.py` | 267 | `tests/test_caption_cleaner.py` (5 tests) | 5 passed |
| **Frontend Utilities** | `frontend/src/utils/chatHelpers.ts` | 272 | `frontend/tests/chatPhase0.test.ts` (10 tests) | 10 passed |
| **Total Scoped** | **9 Core Modules** | **1,242** | **62 Automated Unit Tests** | **62 / 62 passed** |

The mutation runner and per-mutant logs are absent from this report. The tables record the reported results, with the source and baseline suites available for inspection.

*Out-of-scope note:* Modules coupled to external cloud/AI runtimes (`app/services/llm/chain.py`, `chat_assistant.py`, `runner.py` requiring `langchain_aws` / Amazon Bedrock and live Supabase instances) are verified via mocked endpoint and SQLite end-to-end integration tests (`doc/testing_report.md`), and are planned for CI-level mutation expansion once `langchain_core` dependencies are provisioned in the runner environment.

---

## 5. Quantitative Mutation Analysis Results

### 5.1 Module-by-Module Results

| Module | LOC | Total Mutants ($n$) | Killed ($k$) | Timeout | Survived (Live) | Raw Mutation Score |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `backend/app/parsers/clean.py` | 54 | 6 | 6 | 0 | 0 | **100.00%** |
| `backend/app/parsers/docx.py` | 63 | 9 | 9 | 0 | 0 | **100.00%** |
| `backend/app/parsers/__init__.py` | 67 | 13 | 13 | 0 | 0 | **100.00%** |
| `backend/app/parsers/srt.py` | 108 | 63 | 41 | 6 | 16 | **74.60%** |
| `backend/app/utils/dates.py` | 87 | 32 | 22 | 0 | 10 | **68.75%** |
| `backend/app/parsers/vtt.py` | 147 | 96 | 53 | 8 | 35 | **63.54%** |
| `frontend/src/utils/chatHelpers.ts` | 272 | 27 | 17 | 0 | 10 | **62.96%** |
| `backend/app/parsers/text.py` | 177 | 92 | 53 | 0 | 39 | **57.61%** |
| `backend/app/services/caption_cleaner.py` | 267 | 171 | 80 | 1 | 90 | **47.37%** |
| **Backend Subtotal** | **970** | **482** | **277** | **15** | **190** | **60.58%** |
| **Frontend Subtotal** | **272** | **27** | **17** | **0** | **10** | **62.96%** |
| **Grand Total** | **1,242** | **509** | **294** | **15** | **200** | **60.71%** |

### 5.2 Results by Mutation Category (IT 314 Classification)

| Stack | Category | Total | Killed | Timeout | Survived | Score |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Backend (Python)** | Decision (`ROR`, `LCR`, `NEG`) | 202 | 144 | 1 | 57 | **71.78%** |
| **Backend (Python)** | Statement (`AOR`, `UOI`, `SDL`) | 139 | 68 | 7 | 64 | **53.96%** |
| **Backend (Python)** | Value (`VAL_NUM`, `VAL_BOOL`) | 141 | 65 | 7 | 69 | **51.06%** |
| **Frontend (TypeScript)** | Statement (`AOR`, `SDL`) | 4 | 3 | 0 | 1 | **75.00%** |
| **Frontend (TypeScript)** | Decision (`ROR`, `LCR`, `NEG`) | 16 | 11 | 0 | 5 | **68.75%** |
| **Frontend (TypeScript)** | Value (`VAL_NUM`) | 7 | 3 | 0 | 4 | **42.86%** |

### 5.3 Detailed Breakdown by Mutation Operator

| Operator | Backend (Total / Killed+TO / Survived / Score) | Frontend (Total / Killed / Survived / Score) | Key Observation |
| :--- | :--- | :--- | :--- |
| `NEG` | 95 / 87 / 8 (**91.58%**) | 5 / 5 / 0 (**100.00%**) | Control-flow branches are thoroughly exercised; tests quickly detect inverted `if` paths. |
| `VAL_BOOL` | 10 / 6 / 4 (**60.00%**) | — | Surviving boolean returns occur in unexercised helper branches (e.g., `_is_cue_start` in `vtt.py`). |
| `LCR` | 39 / 22 / 17 (**56.41%**) | 3 / 2 / 1 (**66.67%**) | Multi-clause compound conditions (`and`/`or`) lack single-clause fault isolation tests. |
| `UOI` | 16 / 9 / 7 (**56.25%**) | — | 7 mutants caused infinite loops (`i += 1` → `i -= 1`) and were caught by timeout. |
| `SDL` | 63 / 35 / 28 (**55.56%**) | 2 / 1 / 1 (**50.00%**) | Deleting `break`/`continue` in redundant defensive loops exposed several Equivalent Mutants. |
| `ROR` | 68 / 36 / 32 (**52.94%**) | 8 / 4 / 4 (**50.00%**) | Classic off-by-one boundary tests (`<=` vs `<`, `>` vs `>=`) represent the primary assertion gap. |
| `AOR` | 60 / 31 / 29 (**51.67%**) | 2 / 2 / 0 (**100.00%**) | Arithmetic terms multiplied by `0` in test fixtures (e.g., `hours = 0`) mask `AOR` faults (failed Infection). |
| `VAL_NUM` | 131 / 66 / 65 (**50.38%**) | 7 / 3 / 4 (**42.86%**) | Hardcoded fallback constants (`5000`, `40`, `200`, `300`) lack boundary-specific test inputs. |

---

## 6. Deep-Dive Analysis: Equivalent vs. Live Mutants

Inspecting survived mutants separates **false alarms (equivalent mutants)** from **actionable test gaps (live mutants)** using the **Reachability → Infection → Propagation** framework.

### 6.1 Identified Equivalent Mutants (Sample Verification)

| Mutant ID | Location | Original → Mutated | Why It Is Equivalent (Semantically Identical) |
| :--- | :--- | :--- | :--- |
| `dates_028` | `dates.py:75` | `break` → `pass` (after `"%H:%M"` succeeds) | Loop iterates over `("%H:%M", "%H:%M:%S")`. Any string matching `"%H:%M"` necessarily fails `"%H:%M:%S"` on the next iteration (`ValueError`), leaving `parsed_time_val` unchanged. |
| `dates_029` | `dates.py:77` | `continue` → `pass` (in `except ValueError:`) | `continue` is the final statement inside the `for` loop body; omitting it proceeds to the next loop iteration identically. |
| `srt_042` | `srt.py:74` | `if not curr: break` → `pass` | `parse_srt` runs `clean_text(data)` on line 31, which strips all empty/whitespace-only lines before splitting. Thus `curr` is never empty inside the `while` loop. |
| `chatHelpers_021` | `chatHelpers.ts:223` | `if (!msg.parent_id) return msg;` deleted | When `msg.parent_id` is falsy (`null`/`undefined`), `localById[msg.parent_id]` and `externalParents[msg.parent_id]` both evaluate to `undefined`, so line 225 (`if (!parentSource) return msg;`) returns `msg` identically. |

*Impact on `dates.py` Adjusted Score:* Excluding the 2 equivalent mutants (`dates_028`, `dates_029`), `dates.py` has **30 non-equivalent mutants**, giving an **Adjusted Mutation Score** of `22 / 30 = 73.33%`.

### 6.2 Representative Live Mutants (Actionable Test Gaps via RIP)

| Mutant ID | Location & Operator | Mutation | RIP Failure Reason |
| :--- | :--- | :--- | :--- |
| `dates_001`–`dates_004`, `dates_007`–`dates_010` | `dates.py:9–20` (`VAL_NUM`, `LCR`, `ROR`, `SDL`) | `_MISSING_TZDATA_FALLBACKS` (`hours=5, minutes=30` → `6, 31`; fallback condition mutated) | **Failed Reachability:** the test environment resolves `ZoneInfo("Asia/Kolkata")` from its time-zone data and the `except ZoneInfoNotFoundError` fallback is never reached. |
| `srt_001`–`srt_002`, `srt_007`–`srt_011` | `srt.py:16, 20` (`ROR`, `AOR`, `VAL_NUM`) | `hours * 3600 + minutes * 60` → `hours // 3600`, `3601`, `61`, `h is None` | **Failed Infection:** `tests/fixtures/sample.srt` only uses timestamps in hour `00` (`00:00:01,500`), where `0 * 3600 == 0 // 3600 == 0`. |
| `srt_044` | `srt.py:77` (`SDL`) | Deleted `break` on an index-less timing line | **Failed Reachability:** Every cue in `sample.srt` has a numeric index line and non-empty dialogue text. |
| `text_033`, `text_034` | `text.py:100` (`ROR`, `VAL_NUM`) | `len(candidate_speaker) <= 40` → `< 40` / `<= 41` | **Failed Boundary Check:** Tests verify speakers shorter than 40 chars and longer than 40 chars, never an exact 40-character speaker name. |
| `vtt_014`–`vtt_033` | `vtt.py:30–41` (`LCR`, `ROR`, `VAL_BOOL`, `SDL`) | `_is_cue_id` and `_is_cue_start` inside `NOTE` block skipping | **Failed Reachability:** `sample.vtt` lacks multi-line `NOTE` metadata blocks followed by cue IDs. |
| `caption_cleaner_020`–`046` | `caption_cleaner.py:74–96` (`ROR`, `UOI`, `VAL_NUM`, `VAL_BOOL`) | `_common_suffix_len` loop bounds & `len(clean_text) < 2` UI noise threshold | **Failed Reachability / Propagation:** Existing 5 tests cover rolling overlaps and toolbar strings, not 1-character noise or suffix-aligned STT edits. |
| `chatHelpers_006`–`009`, `011` | `chatHelpers.ts:55, 61, 84` (`VAL_NUM`, `ROR`) | `maxEntries = 200 -> 199`; `cache.size >= maxEntries -> >`; `status >= 200 && < 300` → `>= 199` / `<= 300` | **Failed Boundary Check:** Cache tests insert <5 URLs (never 200), and HTTP tests check `200`, `400`, `404`, `500` rather than `199`, `299`, `300`. |
| `chatHelpers_016` | `chatHelpers.ts:145` (`ROR`) | `rowsDesc.length > safeLimit` → `rowsDesc.length >= safeLimit` | **Failed Boundary (Off-by-One):** `chatPhase0.test.ts` tests `4 > 3` (`hasMore: true`) and `2 > 3` (`hasMore: false`), never exact equality `3 === 3`. |
| `chatHelpers_026` | `chatHelpers.ts:265` (`ROR`) | `msgTs > readTs` → `msgTs >= readTs` | **Failed Boundary (Off-by-One):** Unread count test never includes a message whose `created_at` equals `lastReadByConv[convId]`. |

---

## 7. Mutation Testing: Recommended Test Suite Augmentations

To transition from **Mutation Analysis** to **Mutation Testing**, the following unit tests exercise representative surviving mutations:

### 7.1 Backend Test Augmentations (`pytest`)

```python
# 1. Kill dates_001..004, dates_007..010 (app/utils/dates.py)
def test_to_utc_missing_tzdata_uses_ist_fallback(monkeypatch):
    from zoneinfo import ZoneInfoNotFoundError
    import importlib.util
    from app.utils import dates

    def raise_missing(_):
        raise ZoneInfoNotFoundError("no tzdata")

    monkeypatch.setattr(dates, "ZoneInfo", raise_missing)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    dt = dates.to_utc("2026-10-02", "14:30", "Asia/Kolkata")
    assert dt is not None
    assert dt.hour == 9 and dt.minute == 0  # kills 5->6 and 30->31 fallback mutants

# 2. Cover multi-hour timestamps and adjacent indexless cues (app/parsers/srt.py)
def test_parse_srt_multi_hour_and_indexless_cues():
    from app.parsers.srt import parse_srt
    raw = (
        "01:02:00,000 --> 01:02:02,000\n"
        "01:02:03,400 --> 01:02:05,500\n"
        "Alice: First line\n"
    )
    segs = parse_srt(raw)
    assert len(segs) == 1
    assert segs[0].start_ms == 3_723_400
    assert segs[0].end_ms == 3_725_500

# 3. Kill text_033, text_034 (app/parsers/text.py)
def test_speaker_label_exact_40_char_boundary():
    from app.parsers.text import parse_text
    speaker_40 = "A" * 40
    segs = parse_text(f"{speaker_40}: Boundary check")
    assert segs[0].speaker_name == speaker_40

    speaker_41 = "A" * 38 + "[1]"
    segs = parse_text(f"{speaker_41}: Boundary check")
    assert segs[0].speaker_name is None
```

### 7.2 Frontend Test Augmentations (`node:test`)

```typescript
// 1. Kill chatHelpers_016 (exact page boundary rowsDesc.length === limit)
test('normalizeDescMessagePage sets hasMore false when rows length equals limit', () => {
  const exactRows = [
    { id: 'm3', created_at: '2026-11-18T10:03:00Z' },
    { id: 'm2', created_at: '2026-11-18T10:02:00Z' },
    { id: 'm1', created_at: '2026-11-18T10:01:00Z' },
  ];
  const page = normalizeDescMessagePage(exactRows, 3);
  assert.equal(page.hasMore, false);
  assert.equal(page.items.length, 3);
});

// 2. Kill chatHelpers_026 (boundary msgTs === readTs must NOT count as unread)
test('computeInitialUnreadCounts excludes message at exact lastRead timestamp', () => {
  const counts = computeInitialUnreadCounts({
    currentUserId: 'u1',
    conversationIds: ['c1'],
    lastReadByConv: { c1: '2026-11-18T10:00:00Z' },
    recentMessages: [
      { conversation_id: 'c1', sender_id: 'u2', created_at: '2026-11-18T10:00:00Z' },
    ],
  });
  assert.equal(counts.c1, 0);
});

// 3. Kill chatHelpers_008, 009, 011 (HTTP 199, 299, 300 boundary checks)
// Verify status 199 and 300 return null without caching as 2xx success, while 299 succeeds.
```

---

## 8. Conclusion

1. **Test Effectiveness Beyond Coverage:** While ActionPulse's existing unit tests pass 100% of baseline assertions, mutation analysis proved a **60.71% raw mutation score** across 509 mutants—demonstrating the exact IT 314 principle that *execution coverage alone leaves boundary and error-recovery faults unchecked*.
2. **Module Risk Profile:**
   - **100% of selected mutants killed:** `clean.py`, `docx.py`, and `parsers/__init__.py` exhibit strong assertion coverage against Value, Decision, and Statement faults.
   - **62–75% mutation scores:** `dates.py`, `srt.py`, `vtt.py`, and `chatHelpers.ts` suffer primarily from untested off-by-one boundaries (`>` vs `>=`, `<= 40` vs `< 40`), zero-hour test fixtures, and mocked-environment fallbacks.
   - **47–58% mutation scores:** `caption_cleaner.py` (171 mutants, 5 tests) and `text.py` (92 mutants) contain complex heuristic branches (STT suffix alignment, timestamp interpolation) that require finer-grained unit assertions before production scale-up.
3. **Cost vs. Automation Trade-off:** Evaluating 482 backend mutants required 162.0 seconds across 6 parallel workers (plus ~11.4 seconds for 27 frontend mutants in Node.js), confirming the IT 314 summary insight that mutation testing is computationally expensive for large suites and is best integrated into nightly/targeted CI runs on critical business logic.
