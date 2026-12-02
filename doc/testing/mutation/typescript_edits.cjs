const { readFileSync } = require('node:fs');
const { createRequire } = require('node:module');

const [, , modulePath, frontendManifest] = process.argv;
const ts = createRequire(frontendManifest)('typescript');
const source = readFileSync(modulePath, 'utf8');
const tree = ts.createSourceFile(modulePath, source, ts.ScriptTarget.Latest, true);

const operators = {
  '<': ['ROR', '<='], '<=': ['ROR', '<'],
  '>': ['ROR', '>='], '>=': ['ROR', '>'],
  '===': ['ROR', '!=='], '!==': ['ROR', '==='],
  '&&': ['LCR', '||'], '||': ['LCR', '&&'],
  '+': ['AOR', '-'], '-': ['AOR', '+'],
  '*': ['AOR', '/'], '/': ['AOR', '*'], '%': ['AOR', '*'],
  '+=': ['ASR', '-='], '-=': ['ASR', '+='],
};
const edits = [];

function add(node, operator, replacement) {
  const start = node.getStart(tree);
  const end = node.getEnd();
  const changed = source.slice(0, start) + replacement + source.slice(end);
  const parsed = ts.createSourceFile(modulePath, changed, ts.ScriptTarget.Latest);
  const location = tree.getLineAndCharacterOfPosition(start);
  edits.push({
    start: Buffer.byteLength(source.slice(0, start)),
    end: Buffer.byteLength(source.slice(0, end)),
    line: location.line + 1,
    column: location.character + 1,
    operator,
    replacement,
    invalid: parsed.parseDiagnostics.length > 0,
  });
}

function visit(node) {
  if (ts.isBinaryExpression(node)) {
    const operator = operators[node.operatorToken.getText(tree)];
    if (operator) add(node.operatorToken, ...operator);
  } else if (ts.isNumericLiteral(node) && Number.isSafeInteger(Number(node.text))) {
    add(node, 'VAL_NUM', String(Number(node.text) + 1));
  } else if (node.kind === ts.SyntaxKind.TrueKeyword || node.kind === ts.SyntaxKind.FalseKeyword) {
    add(node, 'VAL_BOOL', node.kind === ts.SyntaxKind.TrueKeyword ? 'false' : 'true');
  } else if (ts.isIfStatement(node)) {
    add(node.expression, 'NEG', `!(${node.expression.getText(tree)})`);
  } else if (ts.isBreakStatement(node) || ts.isContinueStatement(node)) {
    add(node, 'SDL', ';');
  } else if (ts.isReturnStatement(node) && node.expression && node.expression.kind !== ts.SyntaxKind.NullKeyword) {
    add(node.expression, 'RET', 'null');
  }
  ts.forEachChild(node, visit);
}

visit(tree);
process.stdout.write(JSON.stringify(edits));
