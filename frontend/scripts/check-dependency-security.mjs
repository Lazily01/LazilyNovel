/** Report every registry advisory; accept the verified Tiptap 2 backport only. */
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';
import { mergeAttributes } from '@tiptap/core';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(import.meta.url);
const core = JSON.parse(readFileSync(resolve(dirname(require.resolve('@tiptap/core')), '../package.json'), 'utf8'));

// Registry range <3.30.4 also matches the patched 2.27.3 branch. Validate the
// installed behavior instead of exempting all Tiptap versions or severities.
// https://github.com/advisories/GHSA-cp6q-959q-f8rh
// npm @tiptap/core@2.27.3 gitHead: 0ed4a30a6cda23799a01881f67d01ad218a2ac6d
const attrs = mergeAttributes({ class: 'old' }, JSON.parse('{"__proto__":{"onerror":"canary","data-canary":"unsafe"},"class":"new"}'));
assert.equal(Object.getPrototypeOf(attrs), Object.prototype);
assert.equal('onerror' in attrs, false);
assert.equal('data-canary' in attrs, false);
assert.equal(attrs.class, 'old new');
const backportVerified = core.version === '2.27.3';

let output;
try {
  output = execFileSync(process.platform === 'win32' ? 'npm.cmd' : 'npm', ['audit', '--json'], { cwd: root, encoding: 'utf8' });
} catch (error) {
  if (error.status !== 1 || !error.stdout) throw error;
  output = error.stdout;
}
const audit = JSON.parse(output);
if (audit.error || !audit.metadata?.vulnerabilities) throw new Error('Dependency audit did not complete');
const advisories = new Map();
for (const vulnerability of Object.values(audit.vulnerabilities)) {
  for (const via of vulnerability.via) {
    if (typeof via === 'object') advisories.set(via.url, via);
  }
}
const unresolved = [...advisories.values()].filter((advisory) => !(
  backportVerified && advisory.name === '@tiptap/core'
  && advisory.url === 'https://github.com/advisories/GHSA-cp6q-959q-f8rh'
));
console.log(JSON.stringify({ registry: audit.metadata.vulnerabilities,
  verifiedBackport: backportVerified ? '@tiptap/core 2.27.3: prototype regression passed' : null,
  unresolved: unresolved.map(({ name, severity, url }) => ({ name, severity, url })),
}, null, 2));
if (unresolved.length) process.exitCode = 1;
