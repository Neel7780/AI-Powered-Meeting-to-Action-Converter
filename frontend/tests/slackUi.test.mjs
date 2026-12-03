import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import ts from 'typescript';

const calls = [];
const source = await readFile(new URL('../src/services/slackApi.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2023 },
});

const module = new vm.SourceTextModule(outputText);
await module.link(async (specifier) => {
  if (specifier === '../lib/api') {
    return new vm.SyntheticModule(['requestApi'], function () {
      this.setExport('requestApi', async (path, options = {}) => {
        calls.push({ path, options });
        return { ok: true };
      });
    });
  }
  throw new Error(`Unexpected import: ${specifier}`);
});
await module.evaluate();

const { slackApi } = module.namespace;

test('slackApi routes workspace admin actions and personal linking to expected endpoints', async () => {
  calls.length = 0;
  const ws = '11111111-1111-1111-1111-111111111111';

  await slackApi.overview(ws);
  await slackApi.connect(ws);
  await slackApi.disconnect(ws);
  await slackApi.syncChannels(ws);
  await slackApi.listSlackUsers(ws);
  await slackApi.autoMatchMembers(ws);
  await slackApi.suggestMember(ws, '22222222-2222-2222-2222-222222222222', 'U999');
  await slackApi.sendTest(ws, 'C123');
  await slackApi.myStatus(ws);
  await slackApi.startLink(ws);
  await slackApi.sendLinkDm(ws);
  await slackApi.unlinkMe(ws);
  await slackApi.notifyTask(ws, '33333333-3333-3333-3333-333333333333', { target: 'owner', message: 'Need API key' });

  assert.deepEqual(
    calls.map((c) => [c.options.method || 'GET', c.path]),
    [
      ['GET', `/api/workspaces/${ws}/slack`],
      ['POST', `/api/workspaces/${ws}/slack/connect`],
      ['DELETE', `/api/workspaces/${ws}/slack/connection`],
      ['POST', `/api/workspaces/${ws}/slack/channels/sync`],
      ['GET', `/api/workspaces/${ws}/slack/users`],
      ['POST', `/api/workspaces/${ws}/slack/members/auto-match`],
      ['POST', `/api/workspaces/${ws}/slack/members/22222222-2222-2222-2222-222222222222/suggest`],
      ['POST', `/api/workspaces/${ws}/slack/test`],
      ['GET', `/api/workspaces/${ws}/slack/me`],
      ['POST', `/api/workspaces/${ws}/slack/link/start`],
      ['POST', `/api/workspaces/${ws}/slack/link/send-dm`],
      ['DELETE', `/api/workspaces/${ws}/slack/me`],
      ['POST', `/api/workspaces/${ws}/tasks/33333333-3333-3333-3333-333333333333/slack-notify`],
    ],
  );
});

test('frontend Slack files do not import disallowed SDKs or reference secret env vars', async () => {
  const settingsSrc = await readFile(new URL('../src/pages/SlackSettings.tsx', import.meta.url), 'utf8');
  const cardSrc = await readFile(new URL('../src/components/slack/PersonalSlackLinkCard.tsx', import.meta.url), 'utf8');
  const notifySrc = await readFile(new URL('../src/components/kanban/SlackNotifyButton.tsx', import.meta.url), 'utf8');
  const detailsSrc = await readFile(new URL('../src/components/kanban/TaskDetailsDialog.tsx', import.meta.url), 'utf8');
  const prereqSrc = await readFile(new URL('../src/components/kanban/TaskPrerequisitePanel.tsx', import.meta.url), 'utf8');
  const combined = `${source}\n${settingsSrc}\n${cardSrc}\n${notifySrc}`;

  assert.doesNotMatch(combined, /@slack\/web-api|slack_sdk/);
  assert.doesNotMatch(combined, /import\.meta\.env\.[A-Z0-9_]*SLACK_|process\.env\.[A-Z0-9_]*SLACK_/);
  assert.doesNotMatch(`${detailsSrc}\n${prereqSrc}`, /whatsapp|wa\.me/i);
  assert.match(detailsSrc, /SlackNotifyButton/);
  assert.match(prereqSrc, /SlackNotifyButton/);
  assert.match(cardSrc, /\/actionpulse link|startLink/);
  assert.match(cardSrc, /sessionStorage/);
  assert.match(cardSrc, /@ActionPulse link/);
  assert.match(settingsSrc, /Connect Slack|Disconnect/);
});
