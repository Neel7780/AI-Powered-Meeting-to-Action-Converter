import fs from 'node:fs';
import { registerHooks } from 'node:module';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import ts from 'typescript';

if (!globalThis.__ACTIONPULSE_ENV__) {
  globalThis.__ACTIONPULSE_ENV__ = {
    DEV: false,
    VITE_API_BASE_URL: 'https://api.example.com/',
    VITE_SUPABASE_URL: 'https://test.supabase.co',
    VITE_SUPABASE_ANON_KEY: 'test-anon-key',
  };
}

const SRC_ROOT = path.resolve(import.meta.dirname, '../../src');
const EXTENSIONS = ['.ts', '.tsx', '.js', '.jsx', '.mjs'];
const ASSET_EXT_RE = /\.(css|png|jpg|jpeg|svg|gif|webp|woff2?)(\?.*)?$/i;

function resolveCandidateFile(absPath) {
  if (fs.existsSync(absPath) && fs.statSync(absPath).isFile()) {
    return absPath;
  }
  for (const ext of EXTENSIONS) {
    if (fs.existsSync(absPath + ext) && fs.statSync(absPath + ext).isFile()) {
      return absPath + ext;
    }
  }
  for (const ext of EXTENSIONS) {
    const idx = path.join(absPath, `index${ext}`);
    if (fs.existsSync(idx) && fs.statSync(idx).isFile()) {
      return idx;
    }
  }
  return null;
}

registerHooks({
  resolve(specifier, context, nextResolve) {
    const cleanSpec = specifier.split('?')[0];
    const query = specifier.includes('?') ? specifier.slice(specifier.indexOf('?')) : '';

    if (ASSET_EXT_RE.test(cleanSpec)) {
      const base = context.parentURL ? path.dirname(fileURLToPath(context.parentURL)) : SRC_ROOT;
      const resolvedPath = cleanSpec.startsWith('@/')
        ? path.join(SRC_ROOT, cleanSpec.slice(2))
        : path.resolve(base, cleanSpec);
      return {
        shortCircuit: true,
        url: pathToFileURL(resolvedPath).href + (cleanSpec.endsWith('.css') ? '?css-stub=1' : '?asset-stub=1'),
      };
    }

    if (cleanSpec.startsWith('@/')) {
      const matched = resolveCandidateFile(path.join(SRC_ROOT, cleanSpec.slice(2)));
      if (matched) {
        return { shortCircuit: true, url: pathToFileURL(matched).href + query };
      }
    }

    if (cleanSpec.startsWith('.') || cleanSpec.startsWith('/')) {
      const parentDir = context.parentURL
        ? path.dirname(fileURLToPath(context.parentURL))
        : process.cwd();
      const matched = resolveCandidateFile(path.resolve(parentDir, cleanSpec));
      if (matched) {
        return { shortCircuit: true, url: pathToFileURL(matched).href + query };
      }
    }

    return nextResolve(specifier, context);
  },

  load(url, context, nextLoad) {
    if (url.includes('?css-stub=1')) {
      return { shortCircuit: true, format: 'module', source: 'export default {};\n' };
    }
    if (url.includes('?asset-stub=1')) {
      return { shortCircuit: true, format: 'module', source: 'export default "/stub-asset.png";\n' };
    }

    const filePath = url.startsWith('file:') ? fileURLToPath(url) : url;
    if (filePath.endsWith('.ts') || filePath.endsWith('.tsx')) {
      const raw = fs.readFileSync(filePath, 'utf8');
      const prepared = raw.replace(/\bimport\.meta\.env\b/g, '(globalThis.__ACTIONPULSE_ENV__ || {})');
      const { outputText } = ts.transpileModule(prepared, {
        fileName: filePath,
        compilerOptions: {
          module: ts.ModuleKind.ESNext,
          target: ts.ScriptTarget.ES2023,
          jsx: ts.JsxEmit.ReactJSX,
          esModuleInterop: true,
          inlineSourceMap: true,
          inlineSources: true,
        },
      });
      return {
        shortCircuit: true,
        format: 'module',
        source: outputText,
      };
    }

    return nextLoad(url, context);
  },
});
