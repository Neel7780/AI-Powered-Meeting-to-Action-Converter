import assert from 'node:assert/strict';
import test from 'node:test';

import './helpers/dom-env.mjs';
import { supabase } from '../src/lib/supabase.ts';
import { agentStateLabel, agentTaskHref, agentTasksApi } from '../src/services/agentTasksApi.ts';
import { fetchWorkspaceAnalytics } from '../src/services/analyticsApi.ts';
import { automationApi } from '../src/services/automationApi.ts';
import {
  disconnectCalendar,
  getCalendarConnectUrl,
  getCalendarStatus,
  getUpcomingCalendarEvents,
  handleCalendarCallback,
} from '../src/services/calendarApi.ts';
import { githubApi } from '../src/services/githubApi.ts';
import { loadMeeting, loadMeetingList, meetingDate, needsAttention } from '../src/services/meetingNavigation.ts';
import { isValidUuid, patchApi, postApi, reviewApi } from '../src/services/reviewApi.ts';
import { slackApi } from '../src/services/slackApi.ts';
import { uploadTranscriptFile, uploadTranscriptText } from '../src/services/storage.ts';
import {
  fetchTaskCommunications,
  resolvePrerequisiteInquiry,
  submitPrerequisiteInquiry,
  submitPrerequisiteReply,
} from '../src/services/taskCommunicationApi.ts';
import {
  getTaskSubmissionDownload,
  getTaskSubmissions,
  getTaskWorkSummary,
  setTaskWorkDone,
  submitTaskWork,
} from '../src/services/taskSubmissionsApi.ts';
import { EMPTY_VELOCITY_DATA, fetchSprintVelocity, rolloverTaskToMeeting } from '../src/services/velocityApi.ts';

function mockSupabaseSession(token = 'jwt-test') {
  supabase.auth.getSession = (async () => ({
    data: { session: token ? { access_token: token, user: { id: 'u-1' } } : null },
    error: null,
  })) as any;
}

test('analyticsApi, calendarApi, githubApi, slackApi, and agentTasksApi build expected HTTP calls', async () => {
  const origGetSession = supabase.auth.getSession;
  const origFetch = globalThis.fetch;
  mockSupabaseSession();

  const requests: Array<{ url: string; method: string; body?: string }> = [];
  globalThis.fetch = (async (url: any, init: RequestInit = {}) => {
    requests.push({
      url: String(url),
      method: init.method || 'GET',
      body: typeof init.body === 'string' ? init.body : undefined,
    });
    if (String(url).includes('/connect-url')) {
      return new Response(JSON.stringify({ auth_url: 'https://accounts.google.com/o/oauth2/v2/auth' }), { status: 200 });
    }
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  }) as any;

  try {
    const ws = '11111111-1111-1111-1111-111111111111';
    const tid = '22222222-2222-2222-2222-222222222222';

    await fetchWorkspaceAnalytics(ws, '7d', 'm-1');
    const connectUrl = await getCalendarConnectUrl(ws, 'http://localhost/cb');
    assert.match(connectUrl, /accounts\.google\.com/);
    await handleCalendarCallback('code-1', 'state-1', 'http://localhost/cb');
    await getCalendarStatus(ws);
    await getUpcomingCalendarEvents(ws, 7);
    await disconnectCalendar(ws);

    await githubApi.settings(ws);
    await githubApi.connect(ws);
    await githubApi.discover(ws);
    await githubApi.connectExisting(ws, 9);
    await githubApi.installCallback('st', 9);
    await githubApi.callback('st', 'cd');
    await githubApi.map(ws, 55, true);
    await githubApi.access(ws, 55, 'u-2', 'write', ['merge_pr']);
    await githubApi.sync(ws, 9);
    await githubApi.disconnect(ws, 9);
    await githubApi.details(ws, 55);

    await slackApi.overview(ws);
    await slackApi.flushOutbox(ws);
    await slackApi.retryMyEmailMatch(ws);
    await slackApi.updateSettings(ws, {
      default_channel_id: 'C1', event_channels: {}, enabled_events: {}, event_destinations: {},
      use_meeting_threads: true, allow_agent_slack_posts: true, daily_digest_enabled: false, daily_digest_hour_utc: 9,
    });

    await agentTasksApi.list(ws);
    await agentTasksApi.thread(ws, tid);
    await agentTasksApi.send(ws, tid, 'implement fix');
    await agentTasksApi.confirm(ws, tid, 'd-1');
    await agentTasksApi.manage(ws, tid, { action: 'done' });

    assert.equal(agentTaskHref(ws, tid), `/chat?view=agent-tasks&workspace=${ws}&task=${tid}`);
    assert.equal(agentStateLabel('queued'), 'Queued');
    assert.equal(agentStateLabel('running'), 'Working');
    assert.equal(agentStateLabel('needs_input'), 'Needs input');
    assert.equal(agentStateLabel('drafted'), 'GitHub draft ready');
    assert.equal(agentStateLabel('ready_for_review'), 'Ready for review');
    assert.equal(agentStateLabel('pr_opened'), 'Pull request opened');
    assert.equal(agentStateLabel('failed'), 'Needs attention');
    assert.equal(agentStateLabel(null), 'Ready to start');

    assert.ok(requests.some((r) => r.url.includes(`/api/workspaces/${ws}/analytics?timeframe=7d&meeting_id=m-1`)));
    assert.ok(requests.some((r) => r.method === 'DELETE' && r.url.includes(`/api/calendar/disconnect?workspace_id=${ws}`)));
    assert.ok(requests.some((r) => r.method === 'PUT' && r.url.includes(`/api/workspaces/${ws}/github/repositories/55/members/u-2`)));
    assert.ok(requests.some((r) => r.method === 'POST' && r.url.includes(`/api/workspaces/${ws}/agent-tasks/${tid}/confirm`)));
  } finally {
    supabase.auth.getSession = origGetSession;
    globalThis.fetch = origFetch;
  }
});

test('automationApi, reviewApi, taskCommunicationApi, and taskSubmissionsApi handle success and error responses', async () => {
  const origGetSession = supabase.auth.getSession;
  const origRpc = supabase.rpc;
  const origStorage = supabase.storage;
  const origFetch = globalThis.fetch;
  mockSupabaseSession();

  try {
    // reviewApi helpers
    assert.equal(isValidUuid('11111111-1111-1111-1111-111111111111'), true);
    assert.equal(isValidUuid('bad-uuid'), false);
    assert.equal(isValidUuid(null), false);

    // Pydantic validation error array parsing + message fallback in postApi & patchApi
    globalThis.fetch = (async (_url: any, init: RequestInit = {}) => {
      if (init.method === 'POST') {
        return new Response(
          JSON.stringify({ detail: [{ loc: ['body', 'title'], msg: 'field required' }] }),
          { status: 422 }
        );
      }
      return new Response(JSON.stringify({ message: 'Patch conflict' }), { status: 409 });
    }) as any;
    await assert.rejects(() => postApi('/api/x', { a: 1 }), /title: field required/);
    await assert.rejects(() => patchApi('/api/x', { a: 1 }), /Patch conflict/);

    // automationApi success & error propagation
    globalThis.fetch = (async () => new Response(JSON.stringify({ providers: [], auto_ingest_global: true }), { status: 200 })) as any;
    const autoSt = await automationApi.getStatus('ws-1');
    assert.equal(autoSt.auto_ingest_global, true);

    await automationApi.simulateMeeting({ workspace_id: 'ws-1', provider: 'google_meet', title: 'Sync' } as any);
    await automationApi.updateConfig('ws-1', { auto_ingest_global: true, enabled_providers: ['google_meet'] });
    await slackApi.suggestMember('ws-1', 'm1', 'U1');
    await slackApi.sendTest('ws-1', 'C1');
    await slackApi.flushOutbox('ws-1');
    await slackApi.sendLinkDm('ws-1');
    await slackApi.retryMyEmailMatch('ws-1');
    await slackApi.unlinkMe('ws-1');

    globalThis.fetch = (async () => new Response(JSON.stringify({ detail: 'Capture unavailable' }), { status: 503 })) as any;
    await assert.rejects(() => automationApi.getFeed('ws-1'), /Capture unavailable/);

    // taskCommunicationApi success + error paths
    globalThis.fetch = (async () => new Response(JSON.stringify([{ id: 'c1' }]), { status: 200 })) as any;
    const comms = await fetchTaskCommunications('ws-1', 't-1');
    assert.equal(comms.length, 1);

    globalThis.fetch = (async () => new Response(JSON.stringify({ id: 'c2' }), { status: 201 })) as any;
    assert.equal((await submitPrerequisiteInquiry('ws-1', 't-1', 'Need blocker info')).id, 'c2');
    assert.equal((await submitPrerequisiteReply('ws-1', 't-1', { content: 'Fixed' })).id, 'c2');
    assert.equal((await resolvePrerequisiteInquiry('ws-1', 't-1', 'c2')).id, 'c2');

    globalThis.fetch = (async () => new Response(JSON.stringify({ detail: 'Inquiry forbidden' }), { status: 403 })) as any;
    await assert.rejects(() => fetchTaskCommunications('ws-1', 't-1'), /Inquiry forbidden/);
    await assert.rejects(() => submitPrerequisiteInquiry('ws-1', 't-1', 'x'), /Inquiry forbidden/);

    // taskSubmissionsApi: get, mark-done, submit w/ signed upload, download, work summary RPC
    let callIdx = 0;
    globalThis.fetch = (async () => {
      callIdx += 1;
      if (callIdx === 3) {
        return new Response(
          JSON.stringify({
            submitted: false,
            uploads: [{ index: 0, path: 'ws/t/doc.txt', token: 'tok-1' }],
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ url: 'https://dl/doc', items: [] }), { status: 200 });
    }) as any;

    let progressMsg = '';
    const uploadedPaths: string[] = [];
    supabase.storage = {
      from: () => ({
        uploadToSignedUrl: async (path: string) => {
          uploadedPaths.push(path);
          return { error: null };
        },
      }),
    } as any;

    await getTaskSubmissions('ws-1', 't-1', 10);
    await setTaskWorkDone('ws-1', 't-1', true);
    const f = new File(['hello'], 'doc.txt', { type: 'text/plain' });
    await submitTaskWork('ws-1', 't-1', 'sub-1', 'https://pr/1', [f], null, [], (m) => { progressMsg = m; });
    assert.deepEqual(uploadedPaths, ['ws/t/doc.txt']);
    assert.equal(progressMsg, 'Submitting work…');
    assert.equal((await getTaskSubmissionDownload('ws-1', 't-1', 'sub-1', 'a-1')).url, 'https://dl/doc');

    supabase.rpc = (() => ({
      order: () => ({
        range: async () => ({ data: [{ task_id: 't-1', review_count: 1, submitted_by_me: true, latest_at: '2026-12-01' }], error: null }),
      }),
    })) as any;
    const summary = await getTaskWorkSummary('ws-1');
    assert.equal(summary.length, 1);

    supabase.rpc = (() => ({
      order: () => ({
        range: async () => ({ data: null, error: new Error('RPC failed') }),
      }),
    })) as any;
    await assert.rejects(() => getTaskWorkSummary('ws-1'), /RPC failed/);
  } finally {
    supabase.auth.getSession = origGetSession;
    supabase.rpc = origRpc;
    supabase.storage = origStorage;
    globalThis.fetch = origFetch;
  }
});

test('services/storage enforces meeting-transcripts/{workspaceId}/{meetingId}/{filename} path and error handling', async () => {
  const origStorage = supabase.storage;
  const seenPaths: string[] = [];
  try {
    supabase.storage = {
      from: (bucket: string) => {
        assert.equal(bucket, 'meeting-transcripts');
        return {
          upload: async (path: string) => {
            seenPaths.push(path);
            return { data: { path }, error: null };
          },
        };
      },
    } as any;

    const r1 = await uploadTranscriptFile('ws-99', 'mtg-42', new File(['hi'], 'notes.vtt'));
    assert.equal(r1.path, 'ws-99/mtg-42/notes.vtt');

    const r2 = await uploadTranscriptText('ws-99', 'mtg-42', 'Alice: Ship it.');
    assert.match(r2.path || '', /^ws-99\/mtg-42\/transcript-\d+\.txt$/);
    assert.equal(seenPaths.length, 2);

    // Supabase storage error and thrown exception
    supabase.storage = {
      from: () => ({ upload: async () => ({ data: null, error: { message: '403 RLS forbidden' } }) }),
    } as any;
    assert.equal((await uploadTranscriptFile('ws', 'm', new File(['x'], 'a.txt'))).error?.message, '403 RLS forbidden');

    supabase.storage = {
      from: () => ({ upload: async () => { throw new Error('Storage offline'); } }),
    } as any;
    assert.equal((await uploadTranscriptText('ws', 'm', 'x')).error?.message, 'Storage offline');
  } finally {
    supabase.storage = origStorage;
  }
});

test('services/velocityApi and meetingNavigation compute backend/Supabase fallbacks cleanly', async () => {
  const origFrom = supabase.from;
  const origGetSession = supabase.auth.getSession;
  const origFetch = globalThis.fetch;
  mockSupabaseSession();

  try {
    assert.deepEqual(await fetchSprintVelocity(''), EMPTY_VELOCITY_DATA);

    // Backend velocity endpoint returns data
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ ...EMPTY_VELOCITY_DATA, workspace_id: 'ws-1', available_meetings: [{ id: 'm1' }] }), { status: 200 })) as any;
    const fromBackend = await fetchSprintVelocity('ws-1', 'm0', 'm1');
    assert.equal(fromBackend.available_meetings.length, 1);

    // Backend fails -> fallback to Supabase with empty meetings
    globalThis.fetch = (async () => new Response('fail', { status: 500 })) as any;
    supabase.from = (() => ({
      select: () => ({
        eq: () => ({
          eq: () => ({
            order: async () => ({ data: [], error: null }),
          }),
        }),
      }),
    })) as any;
    const emptyFallback = await fetchSprintVelocity('ws-1');
    assert.equal(emptyFallback.workspace_id, 'ws-1');
    assert.equal(emptyFallback.available_meetings.length, 0);

    // meetingNavigation.loadMeetingList resolves profiles, task counts, and audio speaker requirement
    supabase.from = ((table: string) => {
      if (table === 'meetings') {
        const res = {
          data: [{
            id: 'm1', workspace_id: 'ws-1', title: 'Standup', status: 'draft',
            starts_at: '2026-12-01T10:00:00Z', timezone: 'UTC', organiser_id: 'u-org',
            ai_processing: true, conference_url: null,
            transcripts: { id: 't1', source: 'audio' },
            meeting_participants: [{ id: 'mp1', user_id: 'u-org', external_name: null }, { id: 'mp2', user_id: null, external_name: 'Guest' }],
            extracted_items: [{ id: 'ei1', type: 'decision', task: null, source_excerpt: 'Use PostgreSQL', source_start_ms: 0, review_status: 'approved' }],
            tasks: [
              { status: 'todo', deadline_utc: '2020-01-01T00:00:00Z' },
              { status: 'blocked', deadline_utc: null },
              { status: 'done', deadline_utc: '2020-01-01T00:00:00Z' },
            ],
          }],
          error: null,
        };
        return {
          select: () => ({
            eq: () => ({
              eq: () => ({
                order: () => ({
                  returns: async () => res,
                  then: (cb: any) => Promise.resolve(res).then(cb),
                }),
              }),
            }),
          }),
        };
      }
      return {
        select: () => ({
          in: async () => ({ data: [{ id: 'u-org', display_name: 'Maya', email: 'm@e.com' }], error: null }),
        }),
      };
    }) as any;
    const loaded = await loadMeetingList('ws-1');
    assert.equal(loaded.length, 1);
    assert.equal(loaded[0].organiser, 'Maya');
    assert.equal(loaded[0].needsSpeakers, true);
    assert.equal(loaded[0].source, 'In person');
    assert.deepEqual(loaded[0].counts, { open: 2, overdue: 1, blocked: 1 });
    assert.ok(meetingDate({ starts_at: '2026-12-01T10:00:00Z', timezone: 'UTC' }).length > 0);
    assert.equal(needsAttention(loaded[0], false, Date.now()), true);
    assert.equal(needsAttention({ ...loaded[0], counts: { open: 0, overdue: 0, blocked: 0 }, needsSpeakers: false, status: 'completed', pending: 0 }, true, Date.now()), false);

    // Populated multi-meeting Supabase velocity fallback + rolloverTaskToMeeting
    globalThis.fetch = (async (url: any) => {
      if (String(url).includes('/rollover')) {
        return new Response('{}', { status: 200 });
      }
      return new Response('backend offline', { status: 502 });
    }) as any;
    supabase.from = ((table: string) => {
      if (table === 'meetings') {
        const rows = [
          { id: 'm1', title: 'Sprint 1', starts_at: '2026-11-10T10:00:00Z', created_at: '2026-11-10T10:00:00Z' },
          { id: 'm2', title: 'Sprint 2', starts_at: '2026-11-20T10:00:00Z', created_at: '2026-11-20T10:00:00Z' },
        ];
        return {
          select: () => ({
            eq: () => ({
              eq: () => ({
                order: async () => ({ data: rows, error: null }),
              }),
            }),
          }),
        };
      }
      if (table === 'tasks') {
        const taskRows = [
          {
            id: 't1', meeting_id: 'm1', title: 'Ship Auth', description: 'd', status: 'done',
            priority: 'high', deadline_utc: null, completed_at: '2026-11-12T10:00:00Z',
            created_at: '2026-11-10T10:00:00Z', blocked_by: null, external_owner_label: null,
            source_excerpt: 'Ship Auth', task_assignees: [{ is_primary: true, profiles: { display_name: 'Maya' } }],
          },
          {
            id: 't2', meeting_id: 'm1', title: 'Fix CI', description: 'd', status: 'todo',
            priority: 'medium', deadline_utc: null, completed_at: null,
            created_at: '2020-01-01T00:00:00Z', blocked_by: 't1', external_owner_label: 'AI Agent',
            source_excerpt: 'Fix CI', task_assignees: [],
          },
          {
            id: 't3', meeting_id: 'm2', title: 'Write Docs', description: 'd', status: 'in_progress',
            priority: 'low', deadline_utc: null, completed_at: null,
            created_at: new Date().toISOString(), blocked_by: null, external_owner_label: null,
            source_excerpt: 'Write Docs', task_assignees: [],
          },
        ];
        return {
          select: () => ({
            eq: async () => ({ data: taskRows, error: null }),
          }),
        };
      }
      return {};
    }) as any;

    const fullVelocity = await fetchSprintVelocity('ws-1', 'm1', 'm2');
    assert.equal(fullVelocity.available_meetings.length, 2);
    assert.equal(fullVelocity.selected_diff?.completed_tasks.length, 1);
    assert.equal(fullVelocity.selected_diff?.carried_over_tasks[0].blocked_by_title, 'Ship Auth');
    assert.equal(fullVelocity.chronic_spillovers.length, 1);
    assert.equal(fullVelocity.kpis.avg_turnaround_days, 2);
    await rolloverTaskToMeeting('ws-1', 't2', 'm2');

    // loadMeeting single view + missing meeting error
    supabase.from = ((table: string) => {
      if (table === 'meetings') {
        return {
          select: () => ({
            eq: () => ({
              eq: () => ({
                returns: () => ({
                  maybeSingle: async () => ({
                    data: {
                      id: 'm1', workspace_id: 'ws-1', title: 'Standup', status: 'completed',
                      starts_at: '2026-12-01T10:00:00Z', timezone: 'UTC', organiser_id: 'u-org',
                      ai_processing: true, conference_url: null, transcripts: { id: 'tr1', source: 'transcript' },
                      meeting_participants: [{ id: 'p1', user_id: 'u-org', external_name: null }],
                      extracted_items: [],
                    },
                    error: null,
                  }),
                }),
              }),
            }),
          }),
        };
      }
      if (table === 'workspace_members') {
        return {
          select: () => ({
            eq: () => ({
              eq: () => ({
                maybeSingle: async () => ({ data: { role: 'owner' }, error: null }),
              }),
            }),
          }),
        };
      }
      if (table === 'tasks') {
        return {
          select: () => ({
            eq: () => ({
              order: () => ({
                returns: async () => ({
                  data: [{ id: 't1', title: 'Ship', status: 'todo', task_assignees: [{ user_id: 'u-org', is_primary: true }] }],
                  error: null,
                }),
              }),
            }),
          }),
        };
      }
      return {
        select: () => ({
          in: async () => ({ data: [{ id: 'u-org', display_name: 'Maya', email: 'm@e.com' }], error: null }),
        }),
      };
    }) as any;
    const oneMtg = await loadMeeting('m1', 'u-org');
    assert.equal(oneMtg.role, 'owner');
    assert.equal(oneMtg.tasks[0].task_assignees[0].profiles?.display_name, 'Maya');

    // reviewApi.createManualTask + deleteManualTask (demo + live)
    const demoTask = await reviewApi.createManualTask('mtg-private-no-ai', 'ws-1', {
      title: 'Private Task',
      description: 'Notes',
      priority: 'high',
      assignee_user_id: null,
    });
    assert.equal(demoTask.meeting_id, 'mtg-private-no-ai');
    await reviewApi.deleteManualTask('mtg-private-no-ai', demoTask.id);

    globalThis.fetch = (async () =>
      new Response(JSON.stringify({
        id: 't-api-1', meeting_id: 'm1', workspace_id: 'ws-1', title: 'Live Manual Task',
        description: 'Desc', priority: 'medium', status: 'todo', deadline_utc: null,
        source_excerpt: 'Manual task assignment', assignee_user_id: 'u-org',
        execution_type: 'human', created_at: '2026-12-01T00:00:00Z',
      }), { status: 201 })) as any;
    const liveTask = await reviewApi.createManualTask('m1', 'ws-1', {
      title: 'Live Manual Task',
      description: 'Desc',
      priority: 'medium',
      assignee_user_id: 'u-org',
    });
    assert.equal(liveTask.id, 't-api-1');
    await reviewApi.deleteManualTask('m1', liveTask.id);
  } finally {
    supabase.from = origFrom;
    supabase.auth.getSession = origGetSession;
    globalThis.fetch = origFetch;
  }
});
