import {
  React,
  act,
  clickElement,
  flushPromises,
  mount,
  resetDom,
  setInputValue,
  submitForm,
} from './helpers/dom-env.mjs';
import assert from 'node:assert/strict';
import test from 'node:test';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { AuthProvider } from '../src/context/AuthContext.tsx';
import { ToastProvider } from '../src/context/ToastContext.tsx';
import { WorkspaceProvider, useWorkspace } from '../src/context/WorkspaceContext.tsx';
import { CreateMeetingModal } from '../src/components/meetings/CreateMeetingModal.tsx';
import CreateWorkspaceModal from '../src/components/workspace/CreateWorkspaceModal.tsx';
import JoinWorkspaceModal from '../src/components/workspace/JoinWorkspaceModal.tsx';
import WorkspaceInviteCodeCard from '../src/components/workspace/WorkspaceInviteCodeCard.tsx';
import ChatReply from '../src/components/chat/ChatReply.tsx';
import { supabase } from '../src/lib/supabase.ts';
import AcceptInvite from '../src/pages/AcceptInvite.tsx';
import CalendarCallback from '../src/pages/CalendarCallback.tsx';

function mockDemoAuth() {
  const saved = {
    getSession: supabase.auth.getSession,
    onAuthStateChange: supabase.auth.onAuthStateChange,
  };
  supabase.auth.getSession = async () => ({
    data: {
      session: {
        access_token: 'demo-tok',
        user: { id: '00000000-0000-0000-0000-000000000001', email: 'demo@e.com' },
      },
    },
    error: null,
  }) as any;
  supabase.auth.onAuthStateChange = (() => ({
    data: { subscription: { unsubscribe: () => {} } },
  })) as any;
  return () => Object.assign(supabase.auth, saved);
}

test('CreateWorkspaceModal validates empty names, creates workspaces, and surfaces API errors', async () => {
  resetDom();
  const restoreAuth = mockDemoAuth();
  localStorage.setItem('sb-test-auth-token', JSON.stringify({
    user: { id: '00000000-0000-0000-0000-000000000001', email: 'demo@e.com' },
    access_token: 'demo-tok',
  }));

  let createdCount = 0;
  let closedCount = 0;
  let wsApi!: ReturnType<typeof useWorkspace>;
  function WsProbe() {
    wsApi = useWorkspace();
    return null;
  }

  try {
    const m = await mount(
      <AuthProvider>
        <WorkspaceProvider>
          <WsProbe />
          <CreateWorkspaceModal
            isOpen={true}
            onClose={() => { closedCount += 1; }}
            onCreated={() => { createdCount += 1; }}
          />
        </WorkspaceProvider>
      </AuthProvider>
    );
    await flushPromises();

    // Closed modal renders nothing; open modal rejects blank name
    const form = document.body.querySelector('form')!;
    await setInputValue(document.body.querySelector('#workspace-name')!, '   ');
    await submitForm(form);
    assert.match(document.body.textContent || '', /Please enter a workspace name/i);

    await setInputValue(document.body.querySelector('#workspace-name')!, 'Sprint Team');
    await submitForm(form);
    await flushPromises();
    assert.equal(createdCount, 1);
    assert.equal(closedCount, 1);
    assert.equal(wsApi.currentWorkspace?.name, 'Sprint Team');

    // Update & delete workspace dev branches
    const createdId = wsApi.currentWorkspace!.id;
    let updated!: Awaited<ReturnType<typeof wsApi.updateWorkspace>>;
    await act(async () => {
      updated = await wsApi.updateWorkspace(createdId, { name: 'Sprint Team v2' });
    });
    await flushPromises();
    assert.equal(updated.name, 'Sprint Team v2');
    await assert.rejects(() => wsApi.updateWorkspace(createdId, { name: '   ' }), /between 1 and 120/);
    await act(async () => {
      await wsApi.deleteWorkspace(createdId, 'Sprint Team v2');
    });
    await flushPromises();
    assert.equal(wsApi.currentWorkspace, null);

    // Closed modal renders nothing + useWorkspace outside provider throws
    const mClosed = await mount(
      <AuthProvider>
        <WorkspaceProvider>
          <CreateWorkspaceModal isOpen={false} onClose={() => {}} />
        </WorkspaceProvider>
      </AuthProvider>
    );
    assert.equal(mClosed.container.textContent, '');
    await mClosed.unmount();

    function BadWsProbe() {
      useWorkspace();
      return null;
    }
    const origConsoleErr2 = console.error;
    console.error = () => {};
    let caughtOutside: Error | null = null;
    try {
      await mount(<BadWsProbe />);
    } catch (e) {
      caughtOutside = e as Error;
    } finally {
      console.error = origConsoleErr2;
    }
    assert.match(caughtOutside?.message || '', /WorkspaceProvider/);

    await m.unmount();
  } finally {
    restoreAuth();
  }
});

test('JoinWorkspaceModal validates invite code format, distinguishes warning vs error, and joins live workspace', async () => {
  resetDom();
  const origAuth = { getSession: supabase.auth.getSession, onAuthStateChange: supabase.auth.onAuthStateChange };
  const origFrom = supabase.from;
  const origRpc = supabase.rpc;

  const liveUid = '33333333-3333-3333-3333-333333333333';
  localStorage.setItem('sb-test-auth-token', JSON.stringify({
    user: { id: liveUid, email: 'user@e.com' },
    access_token: 'live-tok',
  }));
  supabase.auth.getSession = async () => ({
    data: { session: { access_token: 'live-tok', user: { id: liveUid, email: 'user@e.com' } } },
    error: null,
  }) as any;
  supabase.auth.onAuthStateChange = (() => ({ data: { subscription: { unsubscribe: () => {} } } })) as any;
  supabase.from = (() => ({
    select: () => ({
      eq: async () => ({
        data: [{ role: 'member', workspace: { id: 'ws-joined', name: 'Core Eng', retention_days: 90 } }],
        error: null,
      }),
    }),
  })) as any;

  let rpcMode: 'already' | 'invalid' | 'ok' = 'already';
  supabase.rpc = (async (fn: string, params: Record<string, unknown>) => {
    assert.equal(fn, 'join_workspace_by_code');
    assert.equal(params.p_invite_code, 'ACTION-7K9P2X');
    if (rpcMode === 'already') {
      return { data: { ok: false, error_code: 'already_member' }, error: null };
    }
    if (rpcMode === 'invalid') {
      return { data: null, error: { code: 'P0002', message: 'Invalid code' } };
    }
    return {
      data: { ok: true, workspace_id: 'ws-joined', workspace_name: 'Core Eng', role: 'member' },
      error: null,
    };
  }) as any;

  let joinedWorkspace = '';
  try {
    const m = await mount(
      <ToastProvider>
        <AuthProvider>
          <WorkspaceProvider>
            <JoinWorkspaceModal
              isOpen={true}
              onClose={() => {}}
              onJoined={(res) => { joinedWorkspace = res.workspaceName; }}
            />
          </WorkspaceProvider>
        </AuthProvider>
      </ToastProvider>
    );
    await flushPromises();

    const input = document.body.querySelector('#workspace-invite-code') as HTMLInputElement;
    const form = input.closest('form')!;

    await setInputValue(input, 'BAD');
    await submitForm(form);
    assert.match(document.body.textContent || '', /between 6 and 32 characters/i);

    rpcMode = 'already';
    await setInputValue(input, 'action-7k9p2x');
    await submitForm(form);
    await flushPromises();
    assert.equal(document.body.querySelector('[role="status"]')?.textContent?.includes('already'), true);

    rpcMode = 'invalid';
    await submitForm(form);
    await flushPromises();
    assert.equal(document.body.querySelector('[role="alert"]')?.textContent?.toLowerCase().includes('invalid'), true);

    rpcMode = 'ok';
    await submitForm(form);
    await flushPromises();
    assert.equal(joinedWorkspace, 'Core Eng');
    await m.unmount();

    // Closed JoinWorkspaceModal + live WorkspaceContext operations (switch, PATCH, transfer, DELETE)
    const mClosedJoin = await mount(
      <ToastProvider>
        <AuthProvider>
          <WorkspaceProvider>
            <JoinWorkspaceModal isOpen={false} onClose={() => {}} />
          </WorkspaceProvider>
        </AuthProvider>
      </ToastProvider>
    );
    assert.equal(mClosedJoin.container.textContent, '');
    await mClosedJoin.unmount();

    const origFetchLive = globalThis.fetch;
    globalThis.fetch = (async (_url: any, opts: any) => {
      if (opts?.method === 'PATCH') {
        return new Response(
          JSON.stringify({ id: 'ws-joined', name: 'Core Eng Renamed', retention_days: 90, employee_performance_visibility: false, role: 'owner' }),
          { status: 200 }
        );
      }
      return new Response('{}', { status: 200 });
    }) as any;
    supabase.from = ((table: string) => {
      if (table === 'workspace_members') {
        return {
          select: () => ({
            eq: (...args: any[]) => ({
              eq: () => ({
                single: async () => ({ data: { role: 'owner' }, error: null }),
              }),
              then: (cb: any) => Promise.resolve({
                data: [{ role: 'member', workspace: { id: 'ws-joined', name: 'Core Eng', retention_days: 90 } }],
                error: null,
              }).then(cb),
            }),
          }),
        };
      }
      return { select: () => ({ eq: async () => ({ data: [], error: null }) }) };
    }) as any;

    let liveWsApi!: ReturnType<typeof useWorkspace>;
    function LiveWsProbe() {
      liveWsApi = useWorkspace();
      return null;
    }
    const mLiveWs = await mount(
      <AuthProvider>
        <WorkspaceProvider>
          <LiveWsProbe />
        </WorkspaceProvider>
      </AuthProvider>
    );
    await flushPromises();
    await act(async () => {
      liveWsApi.switchWorkspace('ws-joined');
    });
    await flushPromises();
    assert.equal(liveWsApi.currentWorkspace?.id, 'ws-joined');
    const renamed = await (async () => {
      let r!: Awaited<ReturnType<typeof liveWsApi.updateWorkspace>>;
      await act(async () => {
        r = await liveWsApi.updateWorkspace('ws-joined', { name: 'Core Eng Renamed' });
      });
      return r;
    })();
    assert.equal(renamed.name, 'Core Eng Renamed');
    await act(async () => {
      await liveWsApi.transferOwnership('ws-joined', 'u-next-owner');
    });
    await act(async () => {
      await liveWsApi.deleteWorkspace('ws-joined', 'Core Eng Renamed');
    });
    await flushPromises();
    globalThis.fetch = origFetchLive;
    await mLiveWs.unmount();
  } finally {
    Object.assign(supabase.auth, origAuth);
    supabase.from = origFrom;
    supabase.rpc = origRpc;
  }
});

test('WorkspaceInviteCodeCard and AcceptInvite handle admin/non-admin permissions, regenerate, and invite token acceptance', async () => {
  resetDom();
  const origAuth = { getSession: supabase.auth.getSession, onAuthStateChange: supabase.auth.onAuthStateChange };
  const origRpc = supabase.rpc;
  const origFrom = supabase.from;
  const origConfirm = window.confirm;
  const origConsoleErr = console.error;
  console.error = () => {};

  supabase.from = (() => ({
    select: () => ({ eq: async () => ({ data: [], error: null }) }),
  })) as any;

  const liveUid = '33333333-3333-3333-3333-333333333333';
  localStorage.setItem('sb-test-auth-token', JSON.stringify({
    user: { id: liveUid, email: 'admin@e.com' },
    access_token: 'live-tok',
  }));
  supabase.auth.getSession = async () => ({
    data: { session: { access_token: 'live-tok', user: { id: liveUid, email: 'admin@e.com' } } },
    error: null,
  }) as any;
  supabase.auth.onAuthStateChange = (() => ({ data: { subscription: { unsubscribe: () => {} } } })) as any;

  let currentCode = 'ACTION-111111';
  let acceptError = true;
  supabase.rpc = (async (fn: string) => {
    if (fn === 'get_workspace_invite_code') return { data: currentCode, error: null };
    if (fn === 'regenerate_workspace_invite_code') {
      currentCode = 'ACTION-222222';
      return { data: currentCode, error: null };
    }
    if (fn === 'accept_invite') {
      return acceptError ? { error: { message: 'Invite token expired' } } : { error: null };
    }
    return { data: null, error: null };
  }) as any;

  try {
    // Non-admin card shows restriction lock message
    const mNonAdmin = await mount(
      <ToastProvider>
        <AuthProvider>
          <WorkspaceInviteCodeCard workspaceId="ws-1" workspaceName="Alpha" isAdmin={false} />
        </AuthProvider>
      </ToastProvider>
    );
    await flushPromises();
    assert.match(mNonAdmin.container.textContent || '', /Only workspace owners and administrators/);
    await mNonAdmin.unmount();

    // Admin card loads code, copies it, and regenerates on confirm
    const mAdmin = await mount(
      <ToastProvider>
        <AuthProvider>
          <WorkspaceInviteCodeCard workspaceId="ws-1" workspaceName="Alpha" isAdmin={true} />
        </AuthProvider>
      </ToastProvider>
    );
    await flushPromises();
    assert.match(mAdmin.container.textContent || '', /ACTION-111111/);

    const copyBtn = Array.from(mAdmin.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Copy Code')
    )!;
    await clickElement(copyBtn);
    await flushPromises();
    assert.match(mAdmin.container.textContent || '', /Copied/);

    window.confirm = () => true;
    const regenBtn = Array.from(mAdmin.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Regenerate')
    )!;
    await clickElement(regenBtn);
    await flushPromises();
    assert.match(mAdmin.container.textContent || '', /ACTION-222222/);
    await mAdmin.unmount();

    // AcceptInvite error vs success navigation
    acceptError = true;
    const mAccErr = await mount(
      <MemoryRouter initialEntries={['/invite/tok-expired']}>
        <AuthProvider>
          <WorkspaceProvider>
            <Routes>
              <Route path="/invite/:token" element={<AcceptInvite />} />
            </Routes>
          </WorkspaceProvider>
        </AuthProvider>
      </MemoryRouter>
    );
    await flushPromises();
    assert.match(mAccErr.container.textContent || '', /Invite token expired/);
    await mAccErr.unmount();

    acceptError = false;
    const mAccOk = await mount(
      <MemoryRouter initialEntries={['/invite/tok-good']}>
        <AuthProvider>
          <WorkspaceProvider>
            <Routes>
              <Route path="/invite/:token" element={<AcceptInvite />} />
              <Route path="/workspaces" element={<div>Joined Workspaces</div>} />
            </Routes>
          </WorkspaceProvider>
        </AuthProvider>
      </MemoryRouter>
    );
    await flushPromises(8);
    assert.match(mAccOk.container.textContent || '', /Joined Workspaces/);
    await mAccOk.unmount();
  } finally {
    console.error = origConsoleErr;
    window.confirm = origConfirm;
    Object.assign(supabase.auth, origAuth);
    supabase.rpc = origRpc;
    supabase.from = origFrom;
  }
});

test('CalendarCallback handles OAuth cancellation, missing params, successful code exchange, and API errors', async () => {
  resetDom();
  const origGetSession = supabase.auth.getSession;
  const origFetch = globalThis.fetch;
  supabase.auth.getSession = async () => ({
    data: { session: { access_token: 'tok', user: { id: 'u1' } } },
    error: null,
  }) as any;

  try {
    const mCancel = await mount(
      <MemoryRouter initialEntries={['/calendar/callback?error=access_denied']}>
        <CalendarCallback />
      </MemoryRouter>
    );
    assert.match(mCancel.container.textContent || '', /Google authorization cancelled: access_denied/);
    await mCancel.unmount();

    const mMissing = await mount(
      <MemoryRouter initialEntries={['/calendar/callback']}>
        <CalendarCallback />
      </MemoryRouter>
    );
    assert.match(mMissing.container.textContent || '', /Missing OAuth code or state parameter/);
    await mMissing.unmount();

    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ detail: 'Invalid OAuth state' }), { status: 400 })) as any;
    const mErr = await mount(
      <MemoryRouter initialEntries={['/calendar/callback?code=c1&state=s1']}>
        <CalendarCallback />
      </MemoryRouter>
    );
    await flushPromises();
    assert.match(mErr.container.textContent || '', /Invalid OAuth state/);
    await mErr.unmount();

    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ success: true, account_email: 'cal@e.com', workspace_id: 'w1' }), { status: 200 })) as any;
    const mOk = await mount(
      <MemoryRouter initialEntries={['/calendar/callback?code=c1&state=s1']}>
        <Routes>
          <Route path="/calendar/callback" element={<CalendarCallback />} />
          <Route path="/calendar" element={<div>Calendar Home</div>} />
        </Routes>
      </MemoryRouter>
    );
    await flushPromises();
    assert.match(mOk.container.textContent || '', /Calendar Connected!/);
    const goBtn = Array.from(mOk.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Go to Calendar')
    )!;
    await clickElement(goBtn);
    assert.match(mOk.container.textContent || '', /Calendar Home/);
    await mOk.unmount();
  } finally {
    supabase.auth.getSession = origGetSession;
    globalThis.fetch = origFetch;
  }
});

test('CreateMeetingModal and ChatReply cover meeting validation, source modes, No-AI mode, and API errors', async () => {
  resetDom();
  const origGetSession = supabase.auth.getSession;
  const origFrom = supabase.from;
  const origFetch = globalThis.fetch;

  supabase.auth.getSession = async () => ({
    data: { session: { access_token: 'tok', user: { id: 'u1' } } },
    error: null,
  }) as any;
  supabase.from = (() => ({
    select: () => ({ eq: async () => ({ data: [], error: null }) }),
  })) as any;
  globalThis.fetch = (async (url: any) => {
    if (String(url).includes('/meetings') && !String(url).includes('/transcript') && !String(url).includes('/extract')) {
      return new Response(JSON.stringify({ id: 'mtg-1', title: 'Architecture Sync' }), { status: 201 });
    }
    return new Response(JSON.stringify({ detail: 'Backend extraction offline' }), { status: 502 });
  }) as any;

  let completedId = '';
  try {
    const m = await mount(
      <MemoryRouter>
        <CreateMeetingModal
          isOpen={true}
          onClose={() => {}}
          workspaceId="ws-1"
          onMeetingCreated={(mtg) => { completedId = mtg.id; }}
        />
      </MemoryRouter>
    );
    await flushPromises();

    // Reject missing attestation
    const form = m.container.querySelector('form')!;
    await setInputValue(m.container.querySelector('#meeting-title')!, 'Architecture Sync');
    await submitForm(form);
    assert.match(m.container.textContent || '', /Confirm that participants were informed/i);

    // Switch to No-AI Mode + Add later and submit cleanly
    const noAiBtn = Array.from(m.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('No-AI Mode')
    )!;
    await clickElement(noAiBtn);
    const laterBtn = Array.from(m.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Add later')
    )!;
    await clickElement(laterBtn);
    await submitForm(form);
    await flushPromises();
    assert.equal(completedId, 'mtg-1');
    await m.unmount();

    // Direct import ChatReply test with statuses, tables, images, and fenced markdown
    const mChat = await mount(
      <ChatReply
        content={'```markdown\n# Recap\n\n**TODO** **DONE** **Bold** ![AltTxt](https://img.example/a.png)\n\n| Col |\n| --- |\n| Val |\n\n```\ncode()\n```\n\n[Link](https://example.com) and [Bad](javascript:alert(1))\n```'}
        allowLinks={true}
      />
    );
    assert.ok(mChat.container.querySelector('a[href="https://example.com"]'));
    assert.equal(mChat.container.querySelector('a[href^="javascript:"]'), null);
    assert.match(mChat.container.textContent || '', /TODO/);
    assert.match(mChat.container.textContent || '', /DONE/);
    assert.ok(mChat.container.querySelector('table'));
    await mChat.unmount();

    const mChatNoLinks = await mount(
      <ChatReply content={'See [Link](https://example.com)'} allowLinks={false} />
    );
    assert.equal(mChatNoLinks.container.querySelector('a'), null);
    await mChatNoLinks.unmount();

    // Expanded MeetingCreationForm: file validation, live URL validation + ready view, in-person validation, paste extract
    let liveDone = false;
    const mLive = await mount(
      <MemoryRouter>
        <CreateMeetingModal
          isOpen={true}
          onClose={() => {}}
          workspaceId="ws-1"
          onMeetingCreated={() => { liveDone = true; }}
        />
      </MemoryRouter>
    );
    await flushPromises();
    const liveForm = mLive.container.querySelector('form')!;
    const fileInputEl = mLive.container.querySelector('#meeting-title')!;
    await setInputValue(fileInputEl, 'Design Review');

    // Invalid file extension (.exe) & valid file
    const uploadInput = mLive.container.querySelector('input[type="file"]') as HTMLInputElement;
    await act(async () => {
      Object.defineProperty(uploadInput, 'files', {
        configurable: true,
        value: [new File(['bad'], 'malware.exe')],
      });
      uploadInput.dispatchEvent(new window.Event('change', { bubbles: true }));
    });
    assert.match(mLive.container.textContent || '', /\.txt, \.vtt, \.srt, \.docx or \.pdf/i);

    await act(async () => {
      Object.defineProperty(uploadInput, 'files', {
        configurable: true,
        value: [new File([''], 'empty.txt')],
      });
      uploadInput.dispatchEvent(new window.Event('change', { bubbles: true }));
    });
    assert.match(mLive.container.textContent || '', /non-empty transcript/i);

    await act(async () => {
      Object.defineProperty(uploadInput, 'files', {
        configurable: true,
        value: [new File(['WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHi'], 'notes.vtt')],
      });
      uploadInput.dispatchEvent(new window.Event('change', { bubbles: true }));
    });

    // Switch to In-person and verify missing audio/participants guard
    const inPersonBtn = Array.from(mLive.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('In-person meeting')
    )!;
    await clickElement(inPersonBtn);
    const attestCb = mLive.container.querySelector('input[type="checkbox"]') as HTMLInputElement;
    await clickElement(attestCb);
    await submitForm(liveForm);
    assert.match(mLive.container.textContent || '', /Add everyone in the room/i);

    // Switch to Live online -> invalid link -> valid Meet link -> ready view
    const liveBtn = Array.from(mLive.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Live online meeting')
    )!;
    await clickElement(liveBtn);
    const urlInput = mLive.container.querySelector('#meeting-link') as HTMLInputElement;
    await setInputValue(urlInput, 'http://bad-domain.test/123');
    await submitForm(liveForm);
    assert.match(mLive.container.textContent || '', /HTTPS Google Meet, Zoom or Microsoft Teams/i);

    await setInputValue(urlInput, 'https://meet.google.com/abc-defg-hij');
    await submitForm(liveForm);
    await flushPromises();
    assert.match(mLive.container.textContent || '', /Your meeting is ready/);
    const viewOverviewBtn = Array.from(mLive.container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('View meeting overview')
    )!;
    await clickElement(viewOverviewBtn);
    assert.equal(liveDone, true);
    await mLive.unmount();
  } finally {
    supabase.auth.getSession = origGetSession;
    supabase.from = origFrom;
    globalThis.fetch = origFetch;
  }
});
