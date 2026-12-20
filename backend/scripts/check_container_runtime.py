"""Smoke-test a built image with a disposable PG database and local browser page.

Usage: python scripts/check_container_runtime.py IMAGE
Only uniquely named containers/networks created by this script are removed.
"""
import json
import subprocess
import sys
import time
import uuid


def docker(*args, check=True):
    return subprocess.run(['docker', *args], check=check, capture_output=True, text=True)


def wait_for(check, seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(1)
    raise RuntimeError('Container readiness timed out')


image = sys.argv[1]
image_id = docker('image', 'inspect', '--format', '{{.Id}}', image).stdout.strip()
prefix = 'lazilynovel-check-' + uuid.uuid4().hex[:10]
network, database, backend = prefix + '-net', prefix + '-db', prefix + '-api'
try:
    docker('network', 'create', network)
    docker('run', '-d', '--name', database, '--network', network,
           '-e', 'POSTGRES_PASSWORD=temporary-test-password',
           '-e', 'POSTGRES_DB=lazilynovel_codex_audit_image', 'pgvector/pgvector:pg15')
    wait_for(lambda: docker('exec', database, 'pg_isready', '-U', 'postgres', check=False).returncode == 0)
    print('Disposable PostgreSQL ready', flush=True)
    docker('run', '-d', '--name', backend, '--network', network,
           '-e', 'APP_ENV=test', '-e', 'SECRET_KEY=temporary-image-test-key', '-e', 'RELOAD=false',
           '-e', f'DATABASE_URL=postgresql://postgres:temporary-test-password@{database}:5432/lazilynovel_codex_audit_image', image)
    wait_for(lambda: docker('exec', backend, 'curl', '-fsS', 'http://127.0.0.1:8000/readyz', check=False).returncode == 0)
    print('Image migrations and API readiness passed', flush=True)
    shelf = docker('exec', backend, 'curl', '-fsS', 'http://127.0.0.1:8000/api/stories')
    assert json.loads(shelf.stdout) == [], 'Fresh installation must have a usable, empty bookshelf'
    docker('exec', backend, 'python', '-c', 'import shared.database; import app.main')
    probe = r'''
const http = require('node:http');
const {execFile} = require('node:child_process');
const {promisify} = require('node:util');
(async () => {
  const server = http.createServer((req,res) => {
    res.setHeader('Content-Type','text/html');
    res.end('<html><script>window.__NUXT__={ready:true}</script><p>local-scraper-ready</p></html>');
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try {
    const {stdout} = await promisify(execFile)('node', ['/app/scripts/fetch_via_browser.mjs',
      `http://127.0.0.1:${server.address().port}/`, '15'], {timeout:25000});
    if (!stdout.includes('local-scraper-ready')) throw new Error('Scraper did not return page content');
    console.log('browser fallback OK');
  } finally { server.close(); }
})().catch(error=>{console.error(error);process.exitCode=1});
'''
    result = docker('exec', backend, 'node', '-e', probe)
    assert 'browser fallback OK' in result.stdout
    print(json.dumps({'image': image, 'image_id': image_id, 'migrations': True, 'api_ready': True, 'runtime_imports': True,
                      'fresh_bookshelf': True, 'node_chromium_scraper': True}), flush=True)
except Exception:
    logs = docker('logs', '--tail', '70', backend, check=False)
    print(logs.stdout + logs.stderr, file=sys.stderr)
    raise
finally:
    docker('rm', '-f', '-v', backend, database, check=False)
    docker('network', 'rm', network, check=False)
