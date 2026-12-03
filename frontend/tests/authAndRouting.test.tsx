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
import { AuthProvider, useAuth } from '../src/context/AuthContext.tsx';
import { ToastProvider, useToast } from '../src/context/ToastContext.tsx';
import { WorkspaceProvider } from '../src/context/WorkspaceContext.tsx';
import AuthShell from '../src/components/auth/AuthShell.tsx';
import ProtectedRoute from '../src/components/auth/ProtectedRoute.tsx';
import ErrorBoundary from '../src/components/common/ErrorBoundary.tsx';
import { Button } from '../src/components/ui/button.tsx';
import { Notice } from '../src/components/ui/notice.tsx';
import { supabase } from '../src/lib/supabase.ts';
import Login from '../src/pages/Login.tsx';
import Signup from '../src/pages/Signup.tsx';

function mockSupabaseAuth(overrides: Partial<typeof supabase.auth> = {}) {
  const saved = {
    getSession: supabase.auth.getSession,
    getUser: supabase.auth.getUser,
    signInWithPassword: supabase.auth.signInWithPassword,
    signUp: supabase.auth.signUp,
    signOut: supabase.auth.signOut,
    onAuthStateChange: supabase.auth.onAuthStateChange,
    verifyOtp: supabase.auth.verifyOtp,
    resetPasswordForEmail: supabase.auth.resetPasswordForEmail,
    updateUser: supabase.auth.updateUser,
  };
  supabase.auth.getSession = overrides.getSession || (async () => ({ data: { session: null }, error: null }) as any);
  supabase.auth.getUser = overrides.getUser || (async () => ({ data: { user: null }, error: null }) as any);
  supabase.auth.signInWithPassword = overrides.signInWithPassword || (async () => ({ data: {}, error: null }) as any);
  supabase.auth.signUp = overrides.signUp || (async () => ({ data: { user: null, session: null }, error: null }) as any);
  supabase.auth.signOut = overrides.signOut || (async () => ({ error: null }) as any);
  supabase.auth.verifyOtp = overrides.verifyOtp || (async () => ({ error: null }) as any);
  supabase.auth.resetPasswordForEmail = overrides.resetPasswordForEmail || (async () => ({ error: null }) as any);
  supabase.auth.updateUser = overrides.updateUser || (async () => ({ error: null }) as any);
  supabase.auth.onAuthStateChange = overrides.onAuthStateChange || (() => ({
    data: { subscription: { unsubscribe: () => {} } },
  }) as any);
  return () => {
    Object.assign(supabase.auth, saved);
  };
}

test('ToastProvider renders toasts, dismisses them, and throws outside provider', async () => {
  resetDom();

  function BadConsumer() {
    useToast();
    return null;
  }

  let thrown: Error | null = null;
  try {
    await mount(
      <ErrorBoundary>
        <BadConsumer />
      </ErrorBoundary>
    );
  } catch (e) {
    thrown = e as Error;
  }
  assert.equal(thrown, null);
  assert.match(document.body.textContent || '', /useToast must be used inside a ToastProvider/);

  let toastApi!: ReturnType<typeof useToast>;
  function Tester() {
    toastApi = useToast();
    return <div>ok</div>;
  }

  const mounted = await mount(
    <ToastProvider>
      <Tester />
    </ToastProvider>
  );
  await act(async () => {
    toastApi.success('Saved');
    toastApi.error('Failed');
    toastApi.warning('Careful');
    toastApi.info('FYI');
  });
  assert.equal(document.body.querySelectorAll('button[aria-label="Dismiss notification"]').length, 4);
  const dismissBtn = document.body.querySelector('button[aria-label="Dismiss notification"]') as HTMLButtonElement;
  await clickElement(dismissBtn);
  assert.equal(document.body.querySelectorAll('button[aria-label="Dismiss notification"]').length, 3);
  await mounted.unmount();
});

test('ErrorBoundary differentiates Supabase configuration errors from runtime errors and Notice sets ARIA roles', async () => {
  resetDom();

  const origConsoleErr = console.error;
  console.error = () => {};
  try {
    function Bomb({ msg }: { msg: string }): React.ReactNode {
      throw new Error(msg);
    }

    const m1 = await mount(
      <ErrorBoundary>
        <Bomb msg="Supabase URL missing in env" />
      </ErrorBoundary>
    );
    assert.match(m1.container.textContent || '', /configuration issue/i);
    await m1.unmount();

    const m2 = await mount(
      <ErrorBoundary>
        <Bomb msg="Unexpected render crash" />
      </ErrorBoundary>
    );
    assert.match(m2.container.textContent || '', /An unexpected error occurred/);
    assert.match(m2.container.textContent || '', /Unexpected render crash/);
    await m2.unmount();
  } finally {
    console.error = origConsoleErr;
  }

  const m3 = await mount(
    <div>
      <Notice tone="error">Bad input</Notice>
      <Notice tone="success">All good</Notice>
      <Button variant="outline" size="sm">Save</Button>
    </div>
  );
  assert.equal(m3.container.querySelector('[role="alert"]')?.textContent, 'Bad input');
  assert.equal(m3.container.querySelector('[role="status"]')?.textContent, 'All good');
  await m3.unmount();
});

test('AuthProvider hydrates localStorage session, handles signIn/signUp/signOut, and ProtectedRoute enforces auth & workspace gates', async () => {
  resetDom();
  const restoreAuth = mockSupabaseAuth({
    getSession: async () => ({
      data: { session: { access_token: 't1', user: { id: 'u1', email: 'u1@e.com' } } },
      error: null,
    }) as any,
    getUser: async () => ({ data: { user: { id: 'u1', email: 'refreshed@e.com' } }, error: null }) as any,
    signUp: async ({ email }: { email: string }) => {
      if (email === 'exists@e.com') {
        return { data: { user: { identities: [] }, session: null }, error: null } as any;
      }
      return { data: { user: { identities: [{}] }, session: null }, error: null } as any;
    },
  });
  const origFrom = supabase.from;
  supabase.from = (() => ({
    select: () => ({
      eq: async () => ({ data: [], error: null }),
    }),
  })) as any;

  try {
    localStorage.setItem('sb-test-auth-token', JSON.stringify({
      user: { id: 'u1', email: 'cached@e.com' },
      access_token: 'tok-init',
    }));
    localStorage.setItem('currentWorkspaceId', 'ws-stale');

    let authCtx!: ReturnType<typeof useAuth>;
    function Probe() {
      authCtx = useAuth();
      return <span>{authCtx.user?.email || 'anon'}</span>;
    }

    const m = await mount(
      <MemoryRouter initialEntries={['/kanban']}>
        <AuthProvider>
          <WorkspaceProvider>
            <Routes>
              <Route
                path="/kanban"
                element={
                  <ProtectedRoute>
                    <div>Board</div>
                  </ProtectedRoute>
                }
              />
              <Route path="/workspaces" element={<div>Workspace Picker</div>} />
              <Route path="/login" element={<div>Login Page</div>} />
            </Routes>
            <Probe />
          </WorkspaceProvider>
        </AuthProvider>
      </MemoryRouter>
    );
    await flushPromises();
    // User is signed in from localStorage, has 0 workspaces -> redirected to /workspaces
    assert.match(m.container.textContent || '', /Workspace Picker/);

    assert.equal(await authCtx.signUp('new@e.com', 'secret123', 'Alex'), 'signed-in');
    await act(async () => {
      await authCtx.refreshUser();
    });
    assert.equal(authCtx.user?.email, 'refreshed@e.com');

    await act(async () => {
      await authCtx.signOut();
    });
    await flushPromises();
    assert.equal(localStorage.getItem('currentWorkspaceId'), null);
    await m.unmount();

    // Unauthenticated access redirects to /login; authLoading renders spinner
    supabase.auth.getSession = async () => ({ data: { session: null }, error: null }) as any;
    resetDom('/settings');
    const mAnon = await mount(
      <MemoryRouter initialEntries={['/settings']}>
        <AuthProvider>
          <WorkspaceProvider>
            <Routes>
              <Route path="/settings" element={<ProtectedRoute requireWorkspace={false}><div>Settings</div></ProtectedRoute>} />
              <Route path="/login" element={<div>Login Redirect</div>} />
            </Routes>
          </WorkspaceProvider>
        </AuthProvider>
      </MemoryRouter>
    );
    await flushPromises();
    assert.match(mAnon.container.textContent || '', /Login Redirect/);
    await mAnon.unmount();
  } finally {
    supabase.from = origFrom;
    restoreAuth();
  }
});

test('Signup and Login interactive forms validate inputs, handle API failures, and navigate post-auth', async () => {
  resetDom('http://localhost:5173/signup');
  const origConsoleErr = console.error;
  console.error = () => {};
  const restoreAuth = mockSupabaseAuth({
    signInWithPassword: async ({ email, password }: { email: string; password: string }) => {
      if (password === 'wrong') {
        return { data: {}, error: new Error('Invalid login credentials') } as any;
      }
      if (email === 'unconfirmed@e.com') {
        const err = Object.assign(new Error('Email not confirmed'), {
          __isAuthError: true,
          code: 'email_not_confirmed',
          status: 400,
        });
        return { data: {}, error: err } as any;
      }
      return { data: {}, error: null } as any;
    },
    signUp: async ({ email }: { email: string }) => {
      if (email === 'dup@e.com') {
        return { data: { user: { identities: [] }, session: null }, error: null } as any;
      }
      return { data: { user: { identities: [{ id: '1' }] }, session: null }, error: null } as any;
    },
  });
  const origFrom = supabase.from;
  supabase.from = (() => ({ select: () => ({ eq: async () => ({ data: [], error: null }) }) })) as any;

  try {
    // 1. Signup short password validation, already-registered notice, and confirmation notice
    const ms = await mount(
      <MemoryRouter initialEntries={['/signup']}>
        <AuthProvider>
          <WorkspaceProvider>
            <Routes>
              <Route path="/signup" element={<Signup />} />
              <Route path="/login" element={<div>Login</div>} />
            </Routes>
          </WorkspaceProvider>
        </AuthProvider>
      </MemoryRouter>
    );
    await flushPromises();

    await setInputValue(ms.container.querySelector('#signup-name')!, 'Alex Morgan');
    await setInputValue(ms.container.querySelector('#signup-email')!, 'alex@e.com');
    await setInputValue(ms.container.querySelector('#signup-password')!, '123');
    await submitForm(ms.container.querySelector('form')!);
    assert.match(ms.container.textContent || '', /at least 6 characters/i);

    await setInputValue(ms.container.querySelector('#signup-email')!, 'dup@e.com');
    await setInputValue(ms.container.querySelector('#signup-password')!, 'secret123');
    await submitForm(ms.container.querySelector('form')!);
    await flushPromises();
    assert.match(ms.container.textContent || '', /already has an account/i);

    await setInputValue(ms.container.querySelector('#signup-email')!, 'fresh@e.com');
    await setInputValue(ms.container.querySelector('#signup-password')!, 'secret123');
    await submitForm(ms.container.querySelector('form')!);
    await flushPromises();
    assert.match(ms.container.textContent || '', /Check fresh@e\.com/i);
    await ms.unmount();

    resetDom('http://localhost:5173/login');
    const origFetch = globalThis.fetch;
    let forgotCallCount = 0;
    globalThis.fetch = (async (url: any) => {
      if (String(url).includes('/api/auth/forgot-password')) {
        forgotCallCount += 1;
        return forgotCallCount === 1
          ? new Response(JSON.stringify({ success: true, message: 'Sent' }), { status: 200 })
          : new Response(JSON.stringify({ detail: 'SMTP error' }), { status: 500 });
      }
      return new Response('{}', { status: 200 });
    }) as any;
    let authListener: ((event: string, session: any) => void) | null = null;
    const restoreResetAuth = mockSupabaseAuth({
      onAuthStateChange: ((cb: any) => {
        authListener = cb;
        return { data: { subscription: { unsubscribe: () => {} } } };
      }) as any,
      signInWithPassword: async ({ email, password }: { email: string; password: string }) => {
        if (password === 'wrong') return { data: {}, error: new Error('Invalid login credentials') } as any;
        if (email === 'unconfirmed@e.com') {
          return { data: {}, error: Object.assign(new Error('Email not confirmed'), { code: 'email_not_confirmed' }) } as any;
        }
        const sess = { access_token: 'tok', user: { id: 'u-login', email } };
        authListener?.('SIGNED_IN', sess);
        return { data: { session: sess, user: sess.user }, error: null } as any;
      },
      resetPasswordForEmail: async () => ({ error: new Error('Fallback SMTP failed') } as any),
      updateUser: async () => ({ data: {}, error: null } as any),
    });

    const ml = await mount(
      <MemoryRouter initialEntries={['/login']}>
        <AuthProvider>
          <WorkspaceProvider>
            <Routes>
              <Route path="/login" element={<Login />} />
              <Route path="/workspaces" element={<div>Logged In Workspaces</div>} />
            </Routes>
          </WorkspaceProvider>
        </AuthProvider>
      </MemoryRouter>
    );
    await flushPromises();

    try {
      // Wrong password -> error notice
      await setInputValue(ml.container.querySelector('#login-email')!, 'alex@e.com');
      await setInputValue(ml.container.querySelector('#login-password')!, 'wrong');
      await submitForm(ml.container.querySelector('form')!);
      await flushPromises();
      assert.match(ml.container.textContent || '', /Invalid login credentials/i);

      // Unconfirmed email -> unconfirmed error notice
      await setInputValue(ml.container.querySelector('#login-email')!, 'unconfirmed@e.com');
      await setInputValue(ml.container.querySelector('#login-password')!, 'secret123');
      await submitForm(ml.container.querySelector('form')!);
      await flushPromises();
      assert.match(ml.container.textContent || '', /not confirmed|verify your email/i);

      // Navigate to Forgot Password view
      const forgotBtn = Array.from(ml.container.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Forgot')
      )!;
      await clickElement(forgotBtn);
      assert.match(ml.container.textContent || '', /Reset your password/);

      await setInputValue(ml.container.querySelector('#reset-email')!, 'alex@e.com');
      await submitForm(ml.container.querySelector('form')!);
      await flushPromises();
      assert.match(ml.container.textContent || '', /Reset link sent/);

      const backSignInBtn = Array.from(ml.container.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Back to Sign In')
      )!;
      await clickElement(backSignInBtn);
      assert.match(ml.container.textContent || '', /Sign In|Welcome back|Work Email/i);

      // Valid sign in navigates to /workspaces
      await setInputValue(ml.container.querySelector('#login-email')!, 'alex@e.com');
      await setInputValue(ml.container.querySelector('#login-password')!, 'secret123');
      await submitForm(ml.container.querySelector('form')!);
      await flushPromises(6);
      assert.match(ml.container.textContent || '', /Logged In Workspaces/);
    } finally {
      globalThis.fetch = origFetch;
      restoreResetAuth();
    }
    await ml.unmount();

    // 3. Recovery password reset flow (?flow=reset) -> mismatch, short, success -> login
    resetDom('http://localhost:5173/login?flow=reset');
    const restoreUpd = mockSupabaseAuth({
      updateUser: async () => ({ data: {}, error: null } as any),
    });
    const mr = await mount(
      <MemoryRouter initialEntries={['/login?flow=reset']}>
        <AuthProvider>
          <WorkspaceProvider>
            <Routes>
              <Route path="/login" element={<Login />} />
            </Routes>
          </WorkspaceProvider>
        </AuthProvider>
      </MemoryRouter>
    );
    await flushPromises();
    try {
      const pwdInputs = mr.container.querySelectorAll('input[type="password"]');
      assert.equal(pwdInputs.length >= 2, true);
      await setInputValue(pwdInputs[0], 'short');
      await setInputValue(pwdInputs[1], 'short');
      await submitForm(mr.container.querySelector('form')!);
      assert.match(mr.container.textContent || '', /at least 6 characters/i);

      await setInputValue(pwdInputs[0], 'secret123');
      await setInputValue(pwdInputs[1], 'mismatch999');
      await submitForm(mr.container.querySelector('form')!);
      assert.match(mr.container.textContent || '', /do not match/i);

      await setInputValue(pwdInputs[0], 'secret123');
      await setInputValue(pwdInputs[1], 'secret123');
      await submitForm(mr.container.querySelector('form')!);
      await flushPromises();
      assert.match(mr.container.textContent || '', /Password reset complete/);

      const signNewBtn = Array.from(mr.container.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Sign In With New Password')
      )!;
      await clickElement(signNewBtn);
      assert.match(mr.container.textContent || '', /Password updated! Sign in with your new credentials/);
    } finally {
      restoreUpd();
    }
    await mr.unmount();

    // AuthShell sanity
    const ma = await mount(
      <MemoryRouter>
        <AuthShell eyebrow="Test" title="Title">
          <div>Body</div>
        </AuthShell>
      </MemoryRouter>
    );
    assert.match(ma.container.textContent || '', /Title/);
    await ma.unmount();
  } finally {
    console.error = origConsoleErr;
    supabase.from = origFrom;
    restoreAuth();
  }
});
