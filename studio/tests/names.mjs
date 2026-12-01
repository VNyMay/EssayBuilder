import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const ts = require('typescript');

const here = dirname(fileURLToPath(import.meta.url));
const studio = resolve(here, '..');
const html = readFileSync(join(studio, 'index.html'), 'utf8');
const scripts = [...html.matchAll(/<script src="([^"]+)"/g)].map((match) => match[1]).filter((src) => !/^\/?vendor\//.test(src) && !/^https?:/.test(src));

const VENDOR = ['TT', 'katex', 'renderMathInElement', 'mermaid', 'hljs', 'Prism', 'AsciiMath', 'asciimath', 'AMparseMath'];
const scratch = mkdtempSync(join(tmpdir(), 'eb-names-'));
const shim = join(scratch, 'vendor.d.ts');
writeFileSync(shim, `${VENDOR.map((name) => `declare var ${name}: any;`).join('\n')}\ninterface Window { [key: string]: any; pywebview: any; }\n`);

const extra = process.argv.slice(2).map((file) => resolve(file));
const files = [shim, ...scripts.map((src) => join(studio, src)), ...extra];
const program = ts.createProgram(files, {
  allowJs: true,
  checkJs: true,
  noEmit: true,
  target: ts.ScriptTarget.ES2022,
  lib: ['lib.es2023.d.ts', 'lib.dom.d.ts', 'lib.dom.iterable.d.ts'],
  types: [],
  skipLibCheck: true,
});

const WANTED = new Set([2304, 2552, 2448, 2451, 2300, 2393]);
const found = [];
for (const file of program.getSourceFiles()) {
  if (!files.includes(resolve(file.fileName)) || file.fileName === shim) continue;
  for (const item of program.getSemanticDiagnostics(file).concat(program.getSyntacticDiagnostics(file))) {
    if (!WANTED.has(item.code) || !item.file) continue;
    const { line } = item.file.getLineAndCharacterOfPosition(item.start);
    found.push(`${item.file.fileName.slice(studio.length + 1)}:${line + 1}  ${ts.flattenDiagnosticMessageText(item.messageText, ' ')}`);
  }
}
rmSync(scratch, { recursive: true, force: true });
if (found.length) {
  console.log(found.join('\n'));
  console.log(`\n${found.length} problem${found.length === 1 ? '' : 's'} with names in ${scripts.length} scripts`);
  process.exit(1);
}
console.log(`names ok in ${scripts.length} scripts`);
