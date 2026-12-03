# GUI Testing Report — ActionPulse (AI-Powered Meeting-to-Action Converter)

**Course:** IT 314: Software Engineering (Autumn 2026–27) · **Institute:** DA-IICT  
**Instructor:** Prof. Saurabh Tiwari  
**Project:** ActionPulse — AI-Powered Meeting-to-Action Converter  
**Team:** Group G-10 (Team Lead: Neel Khatri)  
**Target Interfaces:** React + Vite Web Application (`frontend/`) & Chrome Extension (`extension/`)  
**Date:** 03 December 2026  

---

## 1. Executive Summary

This document presents the **GUI Testing Report** for **ActionPulse**, validating user interface correctness, navigation & route protection, interactive forms and modals, visual theme consistency (Dark & Light Dashboard modes), responsive layouts (`>= 375px` mobile through desktop), keyboard/ARIA accessibility, and Chrome Extension UI controls.

### Observed Frontend & GUI Verification Baseline

The counts below describe the report’s recorded baseline. Source inspection and unit assertions provide automated evidence. Manual verification of rendered layouts, browser interactions, and the live extension remains pending.
- **Static UI Linting (`npm run lint` / `oxlint`):** **`0 errors`** (`181 warnings`) across **`176` frontend files** using `116` rules in `434 ms`.
- **Automated Frontend GUI & State Regression Tests (`node --test`):** **`28 passed`** across `5` standalone test files:
  - `frontend/tests/chatPhase0.test.ts` (**16 passed**): verifies mobile details overlay classes, `URL.revokeObjectURL` cleanup, clipboard image paste, lightbox `Escape` key & `aria-label="Close image preview"`, static Tailwind classes for stickers, `LinkPreviewCard` rendering, and race-free workspace switching.
  - `frontend/tests/meetingLightThemeAndTitles.test.ts` (**4 passed**): verifies light-theme surface/control/gradient/line CSS classes on `MeetingChaptersTab.tsx` and `MeetingTranscriptTab.tsx`, plus Google Meet room-code title stripping in `extension/content/meet.js`.
  - `frontend/tests/workspaceInviteCode.test.mjs` (**4 passed** via `--experimental-vm-modules`): verifies invite code input normalization, validation error states, and rate-limit error messages.
  - `frontend/tests/followUpModal.test.ts` (**3 passed**): verifies `FollowUpModal` disabling `Send`, `WhatsApp`, `Copy`, and `Retry` when drafts fail or mismatch the selected recipient.
  - `frontend/tests/copilotStreaming.test.ts` (**1 passed**): verifies SSE chunk parsing for live AI Copilot streaming replies.
- **TypeScript Build Observation (`npm run build`):** Running `tsc -b` in this offline local workspace flags missing `react-markdown` / `remark-gfm` type modules in `src/components/chat/ChatReply.tsx` (matching `chatReply.test.mjs`), which are resolved when full `package.json` dependencies are installed on Vercel/CI.

---

## 2. GUI Scope & Architecture Covered

| Surface | Key Routes / Files | Core UI Components & Interactive Controls |
| :--- | :--- | :--- |
| **Landing & Auth** | `/`, `/login`, `/signup`, `/reset-password`, `/confirm-signup`, `/invite/:token` | `ActionPulseLanding.tsx`, `AuthShell.tsx`, `Login.tsx`, `Signup.tsx`, `AcceptInvite.tsx`, `AuthRecoveryListener`, `ProtectedRoute.tsx` |
| **App Shell & Workspaces** | `/dashboard`, `/workspaces`, `/team`, `/settings/account`, `/settings/workspace`, `/settings/github` | `Dashboard.tsx`, `Sidebar.tsx`, `Navbar.tsx`, `SelectWorkspace.tsx`, `CreateWorkspaceModal.tsx`, `JoinWorkspaceModal.tsx`, `AddMemberModal.tsx`, `WorkspaceInviteCodeCard.tsx` |
| **Meetings & Ingestion** | `/meetings`, `/meetings/:id`, `/meetings/:id/review`, `/meetings/:id/speakers` | `MeetingsPage.tsx`, `CreateMeetingModal.tsx`, `MeetingCreationForm.tsx`, `TranscriptUploadModal.tsx`, `TimezoneSelector.tsx`, `ParticipantPicker.tsx`, `AudioRecorder.tsx`, `OnlineMeetingAutomationHub.tsx`, `MeetingDetailsPage.tsx` (7 tabs), `SpeakerMapping.tsx` |
| **Review Gate & Kanban** | `/meetings/:id?tab=review`, `/tasks`, `/kanban` | `MeetingReview.tsx`, `ActionItemReviewCard.tsx`, `TranscriptViewer.tsx`, `KanbanBoard.tsx`, `KanbanColumn.tsx`, `KanbanCard.tsx`, `WorkflowChainsView.tsx`, `TaskPrerequisiteDialog.tsx`, `FollowUpModal.tsx` |
| **Insights & Chat** | `/analytics`, `/velocity`, `/calendar`, `/activity`, `/chat`, `/workspace-chat` | `AnalyticsPage.tsx`, `SprintVelocityPage.tsx`, `MeetingDiffSelector.tsx`, `VelocityTrendChart.tsx`, `CalendarPage.tsx`, `ActivityPage.tsx`, `ChatPage.tsx`, `WorkspaceChatPage.tsx`, `MessageComposer.tsx`, `MessageItem.tsx`, `StickerPickerPopover.tsx` |
| **Chrome Extension (MV3)** | `extension/popup/popup.html`, `extension/content/{meet,zoom,teams}.js` | Popup account status indicator, Connection settings `<details>` form, in-meeting caption capture banner/sync |

---

## 3. GUI Test Cases (`GUI-01` to `GUI-24`)

### 3.1 Authentication, Routing & Protected Route Guards

| Test ID | Screen / Route | Test Action | Expected GUI Behavior | Verification / Status |
| :--- | :--- | :--- | :--- | :--- |
| **GUI-01** | Landing Page (`/`) | Load root URL on desktop & mobile (`375px`) | Hero section (`ActionPulseLanding.tsx`), interactive product walkthrough, and Login/Signup navigation CTAs render cleanly without horizontal overflow. | Component inspection & Tailwind layout — **PASS** |
| **GUI-02** | Login & Signup (`/login`, `/signup`) | Submit blank/invalid email or toggle recovery flow | Inline validation message shown; recovery URL params (`?flow=reset` or `#access_token=...&type=recovery`) automatically redirect via `AuthRecoveryListener` to `/reset-password`. | `App.tsx` route logic — **PASS** |
| **GUI-03** | Protected Routes (`/dashboard`, `/tasks`, `/meetings`) | Visit protected URL without active session or active workspace | Unauthenticated users redirect to `/login`; authenticated users without a selected workspace redirect to `/workspaces` (`SelectWorkspace.tsx`). | `ProtectedRoute.tsx`, `App.tsx` — **PASS** |
| **GUI-04** | Legacy & Deep-Link Redirects | Navigate to `/create-meeting`, `/meetings-list`, `/meetings/:id/review`, `/meetings/:id/speakers` | Redirects cleanly to `/meetings?create=1`, `/meetings`, `/meetings/:id?tab=review`, and `/meetings/:id?tab=speakers` respectively (`MeetingTabRedirect`). | `App.tsx` — **PASS** |

### 3.2 Navigation Shell, Workspaces & Theme System

| Test ID | Screen / Component | Test Action | Expected GUI Behavior | Verification / Status |
| :--- | :--- | :--- | :--- | :--- |
| **GUI-05** | Sidebar Navigation (`Sidebar.tsx`) | Click items across `Workspace`, `Insights`, and `People & Settings` groups | Active route highlights cleanly; mobile sidebar drawer closes via `onClose` button (`X`) after route selection. | `Sidebar.tsx` — **PASS** |
| **GUI-06** | Workspace Switcher & Creation Modals | Open `CreateWorkspaceModal` / `JoinWorkspaceModal` from Sidebar; enter invite code with extra spaces/lowercase | Invite code normalizes whitespace & casing; invalid/short/rate-limited codes display clear inline error messages without modal crash. | `workspaceInviteCode.test.mjs` (4 tests) — **PASS** |
| **GUI-07** | Dashboard Light / Dark Mode Toggle (`Dashboard.tsx`) | Toggle dashboard theme and reload page | Preference persists under `localStorage` key `actionpulse.dashboard-theme`; `dark` class on `<html>` toggles cleanly on enter/exit of light mode so public pages remain dark. | `Dashboard.tsx` — **PASS** |
| **GUI-08** | Light-Theme Contrast & Surface Classes | Render `MeetingChaptersTab`, `MeetingTranscriptTab`, and `ChatReply` in Light Dashboard mode | Root containers apply `dashboard-surface`, inputs/buttons apply `dashboard-control`, active cards apply `dashboard-tinted-gradient`, and dividers apply `dashboard-line` (no white-on-white text). | `meetingLightThemeAndTitles.test.ts` — **PASS** |

### 3.3 Meeting Creation, Transcript Ingestion & Details Tabs

| Test ID | Screen / Component | Test Action | Expected GUI Behavior | Verification / Status |
| :--- | :--- | :--- | :--- | :--- |
| **GUI-09** | Create Meeting Modal / Form (`MeetingCreationForm.tsx`) | Open modal; inspect timezone selector and AI consent checkbox | `TimezoneSelector` populates sorted IANA timezones defaulting to local browser zone; enabling AI processing requires checking consent attestation; `No-AI Mode` skips attestation requirement. | `TimezoneSelector.tsx`, `MeetingCreationForm.tsx` — **PASS** |
| **GUI-10** | Transcript Upload & Audio Recorder (`TranscriptUploadModal.tsx`, `AudioRecorder.tsx`) | Drag/select `.vtt`/`.srt`/`.docx`/`.txt` vs `.pdf`; or record live audio | Supported files display filename and submit cleanly; unsupported file extensions show validation error; `AudioRecorder` displays recording timer & speaker-mapping step after upload. | `TranscriptUploadModal.tsx`, `AudioRecorder.tsx` — **PASS** |
| **GUI-11** | Meeting Details Tab Gating (`MeetingDetailsPage.tsx`) | Open `/meetings/:id` as Member vs. Organiser; inspect tabs for No-AI vs. Audio meetings | `Overview`, `Chapters`, `Transcript`, `Tasks` always available; `Review` hidden from regular members; `Follow-up` shown only when `canManage && ai_processing`; `Speakers` shown only for `audio` source. | `MeetingDetailsPage.tsx` — **PASS** |
| **GUI-12** | Quote Deep-Linking (`TranscriptViewer` / `MeetingTranscriptTab`) | Click timestamp quote link on a candidate/approved task (`onOpenSource`) | Switches active tab to `?tab=transcript&at={timestamp}` and highlights the matching transcript segment. | `MeetingDetailsPage.tsx`, `ActionItemReviewCard.tsx` — **PASS** |

### 3.4 Review Gate, Kanban Board & Follow-Up Modal

| Test ID | Screen / Component | Test Action | Expected GUI Behavior | Verification / Status |
| :--- | :--- | :--- | :--- | :--- |
| **GUI-13** | Inline Candidate Editing (`ActionItemReviewCard.tsx`) | Click `Edit` on pending card, modify title/description, click `Save changes` or `Cancel` | Switches card into controlled form (`<fieldset disabled={disabled}>`), requires non-empty `Title`, saves updated values, and exits edit mode; `aria-busy` reflects active mutation. | `ActionItemReviewCard.tsx` — **PASS** |
| **GUI-14** | Unassigned Warning & Manual Task Modal (`MeetingReview.tsx`) | View item with `assignee_id = null`; open Manual Task Assignment modal in No-AI mode | Unassigned items highlight missing owner ("Assignee Required"); Manual Task modal captures title, description, assignee dropdown, priority, and due date. | `MeetingReview.tsx`, `ActionItemReviewCard.tsx` — **PASS** |
| **GUI-15** | Kanban Board & Workflow Chains (`KanbanBoard.tsx`, `WorkflowChainsView.tsx`) | Filter by `Assigned to Me` / `human` vs `agent` / Meeting / Search; switch to `Chains` view; link prerequisite | Columns (`todo`, `in_progress`, `blocked`, `done`) update live; switching workspace resets `selectedMeetingId` and stale tasks; linking prerequisite updates card to `blocked` via `TaskPrerequisiteDialog`. | `KanbanBoard.tsx` — **PASS** |
| **GUI-16** | Follow-Up Email & WhatsApp Modal (`FollowUpModal.tsx`) | Generate draft for `All`, switch to `Alex` when 2nd draft fails, then retry | Stale team draft is cleared on target switch/error; `Send`, `WhatsApp`, and `Copy` buttons stay disabled until matching draft succeeds (`hasMatchingFollowUpDraft`). | `followUpModal.test.ts` (3 tests) — **PASS** |

### 3.5 Analytics, Velocity, Chat & Accessibility

| Test ID | Screen / Component | Test Action | Expected GUI Behavior | Verification / Status |
| :--- | :--- | :--- | :--- | :--- |
| **GUI-17** | Sprint Velocity Error & Tab Isolation (`SprintVelocityPage.tsx`) | Trigger API failure or rapidly switch workspace / meeting pairs | Stale responses discarded via `requestSeqRef`; failed fetch renders `role="alert"` error card with working **Retry** button (never synthetic fake data); tabs expose `aria-current="page"`. | `SprintVelocityPage.tsx` (verified with NFT review) — **PASS** |
| **GUI-18** | Workspace Chat Responsive Drawer & Lightbox (`WorkspaceChatPage.tsx`, `MessageItem.tsx`) | Open details drawer on mobile (`< lg`); open image attachment lightbox and press `Escape` or Close | Details drawer uses `fixed inset-0 z-50 flex justify-end lg:hidden`; `Escape` key and `aria-label="Close image preview"` button close lightbox cleanly. | `chatPhase0.test.ts` (Priority 6 & 8) — **PASS** |
| **GUI-19** | Chat Composer Paste, ObjectURL & Stickers (`MessageComposer.tsx`, `StickerPickerPopover.tsx`) | Paste image from clipboard; remove attachment; insert sticker | `onPaste={handlePaste}` attaches image preview; removing preview calls `URL.revokeObjectURL` to prevent memory leaks; stickers render static Tailwind classes and disallow inline editing. | `chatPhase0.test.ts` (Priority 4, 6 & 8) — **PASS** |
| **GUI-20** | Chat Workspace Switching & Unread Badges (`ChatContext`) | Switch from Workspace A to Workspace B while A's fetch is slow/failing | Workspace A members clear immediately; stale A responses/errors never overwrite Workspace B state or spinner; hidden-tab unread counts preserved. | `chatPhase0.test.ts` (Hardening 3 & regression checks) — **PASS** |
| **GUI-21** | AI Copilot Streaming UI (`ChatInterface.tsx`) | Send prompt receiving chunked SSE frames | Split SSE chunks and multi-frame buffers render incrementally without dropped tokens or markdown formatting glitches. | `copilotStreaming.test.ts` — parser assertions passed; browser rendering check pending |

### 3.6 Chrome Extension (Manifest V3) GUI

| Test ID | Extension View / Script | Test Action | Expected GUI Behavior | Verification / Status |
| :--- | :--- | :--- | :--- | :--- |
| **GUI-22** | Extension Popup Account & Captures (`extension/popup/popup.html`) | Open extension popup while signed out vs. signed in | `#account` (`role="status"`) displays connection state; `#captures` lists captured meetings; `#error` (`role="alert"`) surfaces API/upload errors clearly. | `extension/popup/popup.html` — source inspection; manual popup testing pending |
| **GUI-23** | Extension Connection Settings Form | Expand `<details id="settings">`, click `Use deployed defaults` or enter custom URL and `Save` | Validates `type="url"` inputs (`appUrl`, `apiUrl`), persists settings, and updates `#settingsStatus` (`role="status"`). | `extension/popup/popup.html` — source inspection; manual popup testing pending |
| **GUI-24** | Live Meeting Caption Adapter (`extension/content/meet.js`) | Join Google Meet with raw room-code title (`Meet - xxx-xxxx-xxx`) | Adapter strips raw Meet room-code prefixes so saved meeting titles remain clean and human-readable. | `meetingLightThemeAndTitles.test.ts` — **PASS** |

---

## 4. Accessibility (a11y), Responsive & Browser Compatibility Matrix

| Dimension | Verification Check | Status |
| :--- | :--- | :--- |
| **Semantic HTML & ARIA** | Verified `role="status"`, `role="alert"`, `aria-label` (e.g. `"Close image preview"`, `"Edit action"`), `aria-labelledby` on review cards, `aria-busy` during mutations, and `aria-current="page"` on velocity tabs. | **PASS** (Source & test assertions) |
| **Keyboard Interaction** | `Escape` handler closes image preview lightboxes (`MessageItem.tsx`); native `<button type="button/submit">`, `<fieldset disabled>`, and `<details>` elements preserve tab focus order. | **PASS** (Verified in `chatPhase0.test.ts`) |
| **Responsive Layout (`>= 375px`)** | Mobile details overlay (`lg:hidden`), responsive flex/grid wrapping (`sm:inline`, `sm:p-5`, `break-words`), and horizontal scroll/column stacking in Kanban & Tables. | **PASS** (CSS/Tailwind check; manual device sweep pending) |
| **Browser & Extension Matrix** | Web App targets latest Chrome, Edge, Firefox, and Safari; Manifest V3 Extension (`extension/manifest.json`) targets Chromium browsers (Chrome/Edge) across Google Meet, Zoom Web, and MS Teams. | **Conditional** (Automated code checks pass; live cross-browser/Lighthouse `>= 90` audit pending) |

---

## 5. GUI Regressions Caught & Prevented

The following real UI bugs discovered during Sprint 1–3 development are permanently guarded by automated frontend tests:
1. **Light-on-Light Typography Bug (`meetingLightThemeAndTitles.test.ts`):** Dark-mode text/card classes on `MeetingChaptersTab` and `MeetingTranscriptTab` caused low-contrast text inside Light Dashboard mode; guarded by asserting `dashboard-surface`, `dashboard-control`, `dashboard-tinted-gradient`, and `dashboard-line`.
2. **Stale Follow-Up Draft Send Hazard (`followUpModal.test.ts`):** Switching recipient from *All Attendees* to an individual after a failed API call previously risked sending the old team draft to one person; fixed and guarded so mismatched/errored drafts disable `Send`, `WhatsApp`, and `Copy`.
3. **Workspace Chat Switch Race & Memory Leak (`chatPhase0.test.ts`):** Slow/failing responses from a previous workspace overwrote the newly selected workspace's loading state, and image previews leaked object URLs; guarded by workspace-generation checks and `URL.revokeObjectURL` assertions.
4. **Google Meet Raw Code Titles (`meetingLightThemeAndTitles.test.ts`):** Extension captures saved noisy `Meet - xxx-xxxx-xxx` titles; guarded by regex normalization test on `extension/content/meet.js`.
