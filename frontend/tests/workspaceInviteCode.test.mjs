import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import ts from 'typescript';

const source = await readFile(new URL('../src/lib/workspaceInviteCode.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2023 },
});
const module = new vm.SourceTextModule(outputText);
await module.link(async (specifier) => {
  const exports = await import(specifier);
  return new vm.SyntheticModule(Object.keys(exports), function () {
    for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
  });
});
await module.evaluate();

const { normalizeInviteCode, validateInviteCodeInput, classifyInviteCodeError } = module.namespace;

test('normalizes whitespace and casing of invitation codes', () => {
  assert.equal(normalizeInviteCode('  action-7k9p2x  '), 'ACTION-7K9P2X');
  assert.equal(normalizeInviteCode('Action-AbCd23'), 'ACTION-ABCD23');
});

test('validates empty, short, and space-containing invitation codes', () => {
  assert.equal(validateInviteCodeInput('   '), 'Please enter a workspace invitation code.');
  assert.equal(validateInviteCodeInput('ABC'), 'Invitation code must be between 6 and 32 characters.');
  assert.equal(validateInviteCodeInput('ACTION 7K9P2X'), 'Invitation code cannot contain spaces.');
  assert.equal(validateInviteCodeInput('ACTION-7K9P2X'), null);
});

test('classifies Supabase/Postgres errors into user-friendly categories', () => {
  const dup = classifyInviteCodeError({ code: '23505', message: 'You are already a member of this workspace' });
  assert.equal(dup.kind, 'already_member');

  const invalid = classifyInviteCodeError({ code: 'P0002', message: 'Invalid or expired workspace invitation code' });
  assert.equal(invalid.kind, 'invalid_code');

  const unauth = classifyInviteCodeError({ code: '42501', message: 'Only workspace administrators can regenerate the invitation code' });
  assert.equal(unauth.kind, 'unauthorized');

  const net = classifyInviteCodeError(new Error('Failed to fetch'));
  assert.equal(net.kind, 'network');
});
