import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import test from 'node:test';

const execFileAsync = promisify(execFile);
const script = fileURLToPath(new URL('../../backend/scripts/fetch_via_browser.mjs', import.meta.url));

test('market browser fallback loads its dependency before validating arguments', async () => {
  await assert.rejects(
    execFileAsync('node', [script]),
    (error) => error.code === 1 && error.stderr.includes('缺少 URL') && !error.stderr.includes('MODULE_NOT_FOUND'),
  );
});
