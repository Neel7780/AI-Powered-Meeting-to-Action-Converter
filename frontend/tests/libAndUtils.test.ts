import assert from 'node:assert/strict';
import test from 'node:test';

import { ensureDom, resetDom } from './helpers/dom-env.mjs';
import { getApiUrl, requestApi } from '../src/lib/api.ts';
import {
  dashboardWorkspacePickerPath,
  isWorkspaceIndependentPath,
  requestsWorkspacePicker,
  resolvePostAuthDestination,
  signupConfirmationPath,
  signupConfirmationUrl,
} from '../src/lib/authRedirects.ts';
import { isSupabaseConfigured, supabase } from '../src/lib/supabase.ts';
import {
  getTaskBoardStatus,
  isTaskAwaitingReview,
  taskBoardStatuses,
  taskBoardStatusLabels,
} from '../src/lib/taskBoardStatus.ts';
import { cn } from '../src/lib/utils.ts';
import { workspaceGradient } from '../src/lib/workspaceGradient.ts';
import {
  WorkspaceInviteCodeError,
  classifyInviteCodeError,
  classifyInviteCodeResult,
  normalizeInviteCode,
  validateInviteCodeInput,
} from '../src/lib/workspaceInviteCode.ts';
import {
  canAdministerWorkspace,
  canMoveTask,
  canOrganise,
} from '../src/lib/workspaceRoles.ts';
import {
  buildFollowUpRequestTarget,
  buildWhatsAppShareUrl,
  formatParticipantOptionLabel,
  getParticipantOptionValue,
} from '../src/utils/followUpState.ts';
import { consumeSseChunk } from '../src/utils/sseParser.ts';

test('lib/workspaceRoles enforces RBAC hierarchy and task assignee checks', () => {
  assert.equal(canAdministerWorkspace('owner'), true);
  assert.equal(canAdministerWorkspace('admin'), true);
  assert.equal(canAdministerWorkspace('organiser'), false);
  assert.equal(canAdministerWorkspace('member'), false);
  assert.equal(canAdministerWorkspace(null), false);

  assert.equal(canOrganise('owner'), true);
  assert.equal(canOrganise('admin'), true);
  assert.equal(canOrganise('organiser'), true);
  assert.equal(canOrganise('member'), false);
  assert.equal(canOrganise(undefined), false);

  const assignees = [{ user_id: 'u-1' }];
  assert.equal(canMoveTask('organiser', 'u-other', assignees), true);
  assert.equal(canMoveTask('member', 'u-1', assignees), true);
  assert.equal(canMoveTask('member', 'u-other', assignees), false);
  assert.equal(canMoveTask('member', 'u-1', null), false);
  assert.equal(canMoveTask(null, 'u-1', assignees), false);
});

test('lib/taskBoardStatus normalizes board columns and review indicators', () => {
  assert.deepEqual(taskBoardStatuses, ['todo', 'blocked', 'done']);
  assert.equal(taskBoardStatusLabels.blocked, 'Blocked');
  assert.equal(getTaskBoardStatus('in_progress'), 'todo');
  assert.equal(getTaskBoardStatus('todo'), 'todo');
  assert.equal(getTaskBoardStatus('blocked'), 'blocked');
  assert.equal(getTaskBoardStatus('done'), 'done');

  assert.equal(isTaskAwaitingReview('todo', 2), true);
  assert.equal(isTaskAwaitingReview('in_progress'), false);
  assert.equal(isTaskAwaitingReview('done', 3), false);
});

test('lib/utils and lib/workspaceGradient produce deterministic classes and gradients', () => {
  assert.equal(cn('px-2', false && 'hidden', 'px-4 text-sm'), 'px-4 text-sm');
  const gEmpty = workspaceGradient();
  const gTeam = workspaceGradient('Team Alpha');
  assert.match(gEmpty, /^from-/);
  assert.equal(workspaceGradient('Team Alpha'), gTeam);
});

test('lib/authRedirects prevents open redirects and resolves post-auth paths', () => {
  ensureDom();
  resetDom('/login');
  assert.equal(requestsWorkspacePicker(new URLSearchParams('selectWorkspace=1')), true);
  assert.equal(requestsWorkspacePicker(new URLSearchParams('selectWorkspace=0')), false);
  assert.equal(dashboardWorkspacePickerPath, '/dashboard?selectWorkspace=1');
  assert.match(signupConfirmationUrl(), new RegExp(`${signupConfirmationPath}$`));

  assert.equal(isWorkspaceIndependentPath(null), false);
  assert.equal(isWorkspaceIndependentPath('/workspaces'), true);
  assert.equal(isWorkspaceIndependentPath('/settings'), true);
  assert.equal(isWorkspaceIndependentPath('/settings/account'), true);
  assert.equal(isWorkspaceIndependentPath('/invite/tok-123'), true);
  assert.equal(isWorkspaceIndependentPath('/calendar/callback?code=x'), true);
  assert.equal(isWorkspaceIndependentPath('/github/callback'), true);
  assert.equal(isWorkspaceIndependentPath('/dashboard?selectWorkspace=1'), true);
  assert.equal(isWorkspaceIndependentPath('/dashboard'), false);

  assert.deepEqual(resolvePostAuthDestination('/invite/abc', false), { to: '/invite/abc' });
  assert.deepEqual(resolvePostAuthDestination('/meetings?tab=review', true), { to: '/meetings?tab=review' });
  assert.deepEqual(resolvePostAuthDestination(undefined, true), { to: '/dashboard' });
  assert.deepEqual(resolvePostAuthDestination('//evil.com', true), { to: '/dashboard' });
  assert.deepEqual(resolvePostAuthDestination('https://evil.com', false), { to: '/workspaces' });
  assert.deepEqual(resolvePostAuthDestination('/workspaces', false), { to: '/workspaces' });
  assert.deepEqual(resolvePostAuthDestination('/login', false), { to: '/workspaces' });
  assert.deepEqual(resolvePostAuthDestination('/kanban', false), {
    to: '/workspaces',
    state: { from: '/kanban' },
  });
});

test('lib/workspaceInviteCode covers all validation, SQLSTATE, and RPC branches', () => {
  const errObj = new WorkspaceInviteCodeError('bad', 'invalid_code');
  assert.equal(errObj.name, 'WorkspaceInviteCodeError');
  assert.equal(errObj.kind, 'invalid_code');
  assert.equal(classifyInviteCodeError(errObj), errObj);

  assert.equal(normalizeInviteCode('  Ab-12 '), 'AB-12');
  assert.equal(validateInviteCodeInput(''), 'Please enter a workspace invitation code.');
  assert.equal(validateInviteCodeInput('A'.repeat(33)), 'Invitation code must be between 6 and 32 characters.');
  assert.equal(validateInviteCodeInput('AB CDEF'), 'Invitation code cannot contain spaces.');
  assert.equal(validateInviteCodeInput('ACTION-9999'), null);

  assert.equal(classifyInviteCodeError({ code: '23505', message: '' }).kind, 'already_member');
  assert.equal(classifyInviteCodeError({ code: 'P0002', message: '' }).kind, 'invalid_code');
  assert.equal(classifyInviteCodeError({ code: '42501', message: '' }).kind, 'unauthorized');
  assert.equal(classifyInviteCodeError({ code: '42901', message: '' }).kind, 'rate_limited');
  assert.equal(classifyInviteCodeError({ message: 'already a member of' }).kind, 'already_member');
  assert.equal(classifyInviteCodeError({ message: 'Invalid or expired code' }).kind, 'invalid_code');
  assert.equal(classifyInviteCodeError({ message: 'Only workspace administrators only' }).kind, 'unauthorized');
  assert.equal(classifyInviteCodeError({ message: 'Too many invalid attempts' }).kind, 'rate_limited');
  assert.equal(classifyInviteCodeError({ message: 'please enter code' }).kind, 'validation');
  assert.equal(classifyInviteCodeError({ message: 'Network error failed to fetch' }).kind, 'network');
  assert.equal(classifyInviteCodeError('raw failure').kind, 'network');
  assert.equal(classifyInviteCodeError(12345).kind, 'network');

  const rlExact = classifyInviteCodeResult({ ok: false, error_code: 'rate_limited', retry_after_seconds: 60 });
  assert.match(rlExact.message, /1 minute\./);
  assert.match(classifyInviteCodeResult({ ok: false, error_code: 'rate_limited', retry_after_seconds: 30 }).message, /30 seconds/);
  assert.match(classifyInviteCodeResult({ ok: false, error_code: 'rate_limited' }).message, /shortly/);
  assert.equal(classifyInviteCodeResult({ ok: false, error_code: 'invalid_code' }).kind, 'invalid_code');
  assert.equal(classifyInviteCodeResult({ ok: false, error_code: 'already_member' }).kind, 'already_member');
  assert.equal(classifyInviteCodeResult({ ok: false, error_code: 'validation', message: 'Check code' }).kind, 'validation');
  assert.equal(classifyInviteCodeResult({ ok: false, message: 'Unexpected RPC error' }).kind, 'network');
});

test('lib/api builds URLs, omits Content-Type for FormData, refreshes expired tokens once on 401, and handles failures', async () => {
  assert.equal(getApiUrl('/api/health'), 'https://api.example.com/api/health');
  assert.equal(getApiUrl('api/health'), 'https://api.example.com/api/health');

  const origGetSession = supabase.auth.getSession.bind(supabase.auth);
  const origRefresh = supabase.auth.refreshSession.bind(supabase.auth);
  const origFetch = globalThis.fetch;

  let activeToken = 'old-tok';
  let refreshCalls = 0;
  const seenAuth = [];

  supabase.auth.getSession = async () => ({
    data: { session: activeToken ? { access_token: activeToken, user: { id: 'u1' } } : null },
    error: null,
  }) as any;
  supabase.auth.refreshSession = async () => {
    refreshCalls += 1;
    activeToken = 'fresh-tok';
    return { data: { session: { access_token: activeToken, user: { id: 'u1' } } }, error: null } as any;
  };

  try {
    globalThis.fetch = (async (_url: any, init: RequestInit = {}) => {
      const hdrs = new Headers(init.headers);
      seenAuth.push(hdrs.get('Authorization'));
      if (hdrs.get('Authorization') === 'Bearer old-tok') {
        return new Response(JSON.stringify({ detail: 'expired' }), { status: 401 });
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }) as any;

    // Parallel 401 calls share one refreshSession promise
    const [r1, r2] = await Promise.all([
      requestApi<{ ok: boolean }>('/api/one'),
      requestApi<{ ok: boolean }>('/api/two'),
    ]);
    assert.deepEqual(r1, { ok: true });
    assert.deepEqual(r2, { ok: true });
    assert.equal(refreshCalls, 1);

    // FormData request leaves Content-Type unset so browser attaches boundary
    const form = new FormData();
    form.append('note', 'hello');
    let sentContentType: string | null = 'unset';
    globalThis.fetch = (async (_url: any, init: RequestInit = {}) => {
      sentContentType = new Headers(init.headers).get('Content-Type');
      return new Response(JSON.stringify({ saved: true }), { status: 201 });
    }) as any;
    await requestApi('/api/upload', { method: 'POST', body: form });
    assert.equal(sentContentType, null);

    // Detail string vs fallback status message
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ detail: 'Forbidden workspace' }), { status: 403 })) as any;
    await assert.rejects(() => requestApi('/api/err1'), /Forbidden workspace/);

    globalThis.fetch = (async () => new Response('not-json', { status: 502 })) as any;
    await assert.rejects(() => requestApi('/api/err2'), /HTTP 502/);
  } finally {
    supabase.auth.getSession = origGetSession;
    supabase.auth.refreshSession = origRefresh;
    globalThis.fetch = origFetch;
  }
});

test('lib/supabase detects placeholder and service-role JWT warnings safely', async () => {
  assert.equal(isSupabaseConfigured, true);

  const origWarn = console.warn;
  const origError = console.error;
  const logs: string[] = [];
  console.warn = (...a: unknown[]) => logs.push(a.join(' '));
  console.error = (...a: unknown[]) => logs.push(a.join(' '));

  const prevEnv = globalThis.__ACTIONPULSE_ENV__;
  try {
    const fakeServiceJwt =
      'eyJhbGciOiJIUzI1NiJ9.' +
      Buffer.from(JSON.stringify({ role: 'service_role' })).toString('base64') +
      '.sig';
    globalThis.__ACTIONPULSE_ENV__ = {
      VITE_SUPABASE_URL: 'https://placeholder.supabase.co',
      VITE_SUPABASE_ANON_KEY: fakeServiceJwt,
    };
    const mod = await import(`../src/lib/supabase.ts?case=${Date.now()}`);
    assert.equal(mod.isSupabaseConfigured, false);
    assert.ok(logs.some((l) => l.includes('service_role')));
    assert.ok(logs.some((l) => l.includes('placeholder')));
  } finally {
    globalThis.__ACTIONPULSE_ENV__ = prevEnv;
    console.warn = origWarn;
    console.error = origError;
  }
});

test('utils/followUpState and utils/sseParser cover remaining option formats and stream edge cases', () => {
  const partOnly = { participant_id: 'p1', user_id: null, name: 'Guest One', email: null, is_attendee: false, task_count: 1 };
  const userOnly = { participant_id: null, user_id: 'u1', name: 'Alex', email: 'a@e.com', is_attendee: true, task_count: 2 };
  const extOnly = { participant_id: null, user_id: null, name: 'External', email: null, task_count: 0 };

  assert.equal(getParticipantOptionValue(partOnly), 'part:p1');
  assert.equal(getParticipantOptionValue(userOnly), 'user:u1');
  assert.equal(getParticipantOptionValue(extOnly), 'ext:External');

  assert.match(formatParticipantOptionLabel(partOnly, [partOnly]), /No email #p1 · Assignee · 1 task/);
  assert.match(formatParticipantOptionLabel(userOnly, [userOnly]), /a@e\.com · 2 tasks/);
  assert.match(formatParticipantOptionLabel(extOnly, [extOnly]), /No email/);

  assert.deepEqual(buildFollowUpRequestTarget('part:raw-p', []), {
    targetParticipantId: 'raw-p', targetUserId: null, targetName: null,
  });
  assert.deepEqual(buildFollowUpRequestTarget('user:raw-u', []), {
    targetParticipantId: null, targetUserId: 'raw-u', targetName: null,
  });
  assert.deepEqual(buildFollowUpRequestTarget('ext:Ext Name', []), {
    targetParticipantId: null, targetUserId: null, targetName: 'Ext Name',
  });
  assert.deepEqual(buildFollowUpRequestTarget('Plain Name', []), {
    targetParticipantId: null, targetUserId: 'Plain Name', targetName: null,
  });

  const waUrl = buildWhatsAppShareUrl(
    'Subject',
    '### Headings\n- [x] Done\n- [ ] Todo\n* Bullet\n| H1 | H2 |\n| --- | --- |\n| V1 | V2 |\n\n---\nPlain'
  );
  assert.match(waUrl, /^https:\/\/wa\.me\/\?text=/);

  const events: Array<Record<string, unknown>> = [];
  let buf = consumeSseChunk('', 'event: ping\n\ndata:   \n\ndata: {"a":1}\ndata: \n\n{"partial":true', (e) => events.push(e));
  assert.deepEqual(events, [{ a: 1 }]);
  assert.equal(buf, '{"partial":true');
});
