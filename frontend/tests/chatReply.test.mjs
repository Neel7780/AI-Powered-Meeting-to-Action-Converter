import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import ts from 'typescript';

const source = await readFile(new URL('../src/components/chat/ChatReply.tsx', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2023, jsx: ts.JsxEmit.ReactJSX },
});
const module = new vm.SourceTextModule(outputText);
await module.link(async (specifier) => {
  const exports = specifier.endsWith('.css') ? {} : await import(specifier);
  return new vm.SyntheticModule(Object.keys(exports), function () {
    for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
  });
});
await module.evaluate();

const reply = (content, allowLinks = true) =>
  renderToStaticMarkup(createElement(module.namespace.default, { content, allowLinks }));

test('renders a fenced Markdown reply as headings, nested lists, a table, and a code block', () => {
  const html = reply([
    '```markdown', '# Sprint plan', '', '1. **First task**', '   - Nested detail', '',
    '| Owner | Status |', '| --- | --- |', '| Dev | **IN_PROGRESS** |', '',
    '```ts', 'const greeting = "<hello>";', '```', '```',
  ].join('\n'));

  assert.match(html, /<h1>Sprint plan<\/h1>/);
  assert.match(html, /<ol>/);
  assert.match(html, /<li>Nested detail<\/li>/);
  assert.match(html, /<th>Owner<\/th>/);
  assert.match(html, />IN PROGRESS<\/span>/);
  assert.match(html, /<pre[^>]*><code class="language-ts">const greeting = &quot;&lt;hello&gt;&quot;/);
});

test('limits reply links to web addresses when enabled and never embeds remote images or HTML', () => {
  const content = '[Docs](https://example.com/docs) and [Other](javascript:alert%281%29).\n\n'
    + '![Chart](https://example.com/image.png)\n\n<iframe src="https://example.com"></iframe>';
  const html = reply(content);
  assert.match(html, /<a href="https:\/\/example.com\/docs"[^>]*>Docs<\/a>/);
  assert.match(html, /<span>Other<\/span>/);
  assert.match(html, /<span>Chart<\/span>/);
  assert.doesNotMatch(html, /<(?:img|iframe)\b|href="javascript:/);
  assert.doesNotMatch(reply(content, false), /<a\s/);
});
