// Run with node --test; Vitest must not collect this Node-only check.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { createServer } from 'node:http';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import test from 'node:test';

const execFileAsync = promisify(execFile);
const script = fileURLToPath(new URL('./smoke-test.mjs', import.meta.url));

async function serve(handler) {
  const server = createServer(handler);
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  return {
    url: `http://127.0.0.1:${server.address().port}`,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}

test('smoke check is read-only and works without user story fixtures', async () => {
  const requests = [];
  const front = await serve((req, res) => {
    requests.push(`${req.method} ${req.url}`);
    res.writeHead(200, { 'Content-Type': 'text/html' });
    res.end('<html><body><div id="root"></div></body></html>');
  });
  const api = await serve((req, res) => {
    requests.push(`${req.method} ${req.url}`);
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(req.url === '/readyz'
      ? JSON.stringify({ ok: true, checks: { db: true, storage: true, analysis: true } })
      : '[]');
  });
  try {
    const result = await execFileAsync(process.execPath, [script], {
      env: { ...process.env, TEST_BASE: front.url, TEST_API_BASE: api.url },
      timeout: 10_000,
    });
    assert.match(result.stdout, /HTTP 冒烟通过/);
    assert.deepEqual(requests, ['GET /', 'GET /readyz', 'GET /api/stories']);
  } finally {
    await Promise.all([front.close(), api.close()]);
  }
});

test('smoke check fails closed when backend is not ready', async () => {
  const front = await serve((req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/html' });
    res.end('<div id="root"></div>');
  });
  const api = await serve((req, res) => {
    res.writeHead(503, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ok: false, checks: { analysis: false } }));
  });
  try {
    await assert.rejects(
      execFileAsync(process.execPath, [script], {
        env: { ...process.env, TEST_BASE: front.url, TEST_API_BASE: api.url },
        timeout: 10_000,
      }),
      /后端就绪检查 返回 HTTP 503/,
    );
  } finally {
    await Promise.all([front.close(), api.close()]);
  }
});

test('smoke check refuses a non-local target before sending requests', async () => {
  await assert.rejects(
    execFileAsync(process.execPath, [script], {
      env: {
        ...process.env,
        TEST_BASE: 'https://example.com/',
        TEST_API_BASE: 'http://127.0.0.1:1/',
      },
      timeout: 10_000,
    }),
    /冒烟测试只允许本机地址/,
  );
});
