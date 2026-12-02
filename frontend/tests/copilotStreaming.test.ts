import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { consumeSseChunk } from '../src/utils/sseParser.ts';

test('consumeSseChunk parses split chunks and multiple SSE frames cleanly', () => {
  const received: Array<Record<string, unknown>> = [];
  let buffer = '';

  buffer = consumeSseChunk(buffer, 'data: {"type":"token","delta":"Hel', (ev) => received.push(ev));
  assert.equal(received.length, 0);

  buffer = consumeSseChunk(
    buffer,
    'lo "}\n\ndata: {"type":"token","delta":"world!"}\n\ndata: {"type":"done","answer":"Hello world!"}\n\n',
    (ev) => received.push(ev),
  );
  assert.equal(buffer, '');
  assert.equal(received.length, 3);
  assert.deepEqual(received[0], { type: 'token', delta: 'Hello ' });
  assert.deepEqual(received[1], { type: 'token', delta: 'world!' });
  assert.equal(received[2].type, 'done');
  assert.equal(received[2].answer, 'Hello world!');
});

test('chat-reply and dashboard light theme override light-on-light typography cleanly', () => {
  const chatReplyCss = readFileSync(new URL('../src/components/chat/chat-reply.css', import.meta.url), 'utf8');
  const dashboardThemeCss = readFileSync(new URL('../src/dashboard-theme.css', import.meta.url), 'utf8');

  assert.match(chatReplyCss, /\[data-dashboard-theme="light"\] \.chat-reply/);
  assert.match(chatReplyCss, /\[data-dashboard-theme="light"\] \.chat-reply :where\(h1, h2, h3, h4, h5, h6, strong\)/);
  assert.match(chatReplyCss, /\[data-dashboard-theme="light"\] \.chat-reply-table th/);
  assert.match(dashboardThemeCss, /--dashboard-copy:\s*#3a313e/);
  assert.match(dashboardThemeCss, /\[class~="text-white\/80"\]/);
});
