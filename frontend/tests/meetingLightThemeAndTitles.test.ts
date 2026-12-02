import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import test from 'node:test';

const FRONTEND_ROOT = resolve(import.meta.dirname, '..');
const REPO_ROOT = resolve(FRONTEND_ROOT, '..');

test('MeetingChaptersTab applies light-theme surface and gradient classes to cards and nodes', () => {
  const chaptersSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/meetings/details/MeetingChaptersTab.tsx'),
    'utf8',
  );
  assert.ok(chaptersSrc.includes('dashboard-tinted-gradient'), 'Active chapter card must use dashboard-tinted-gradient');
  assert.ok(chaptersSrc.includes('dashboard-surface'), 'Inactive chapter cards and timeline nodes must use dashboard-surface');
  assert.ok(chaptersSrc.includes('dashboard-line'), 'Borders/dividers must use dashboard-line');
});

test('MeetingTranscriptTab applies light-theme surface, control, and line classes across dark containers', () => {
  const transcriptSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/meetings/details/MeetingTranscriptTab.tsx'),
    'utf8',
  );
  assert.ok(transcriptSrc.includes('dashboard-surface flex flex-col'), 'Root container must use dashboard-surface');
  assert.ok(transcriptSrc.includes('dashboard-control'), 'Inputs, selects, and toolbar buttons must use dashboard-control');
  assert.ok(transcriptSrc.includes('dashboard-tinted-gradient'), 'Highlighted segment / action banner must use dashboard-tinted-gradient');
  assert.ok(transcriptSrc.includes('dashboard-line'), 'Dividers and borders must use dashboard-line');
});

test('Google Meet extension strips raw room code titles like Meet - xxx-xxxx-xxx', () => {
  const meetJs = readFileSync(resolve(REPO_ROOT, 'extension/content/meet.js'), 'utf8');
  assert.match(meetJs, /meet\(\?:\\s\*\[-\u2013:\|\]/);
});
