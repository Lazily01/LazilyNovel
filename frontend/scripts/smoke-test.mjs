/**
 * 只读 HTTP 冒烟：确认前端入口、后端就绪和作品列表可访问。
 *
 * 运行：前后端启动后，cd frontend && node scripts/smoke-test.mjs
 * 可用 TEST_BASE / TEST_API_BASE 指定本机测试端口。只允许回环地址，绝不修改作品。
 * 浏览器交互与真实模型流式生成需另在隔离环境验证；本脚本不声称覆盖它们。
 */

const front = new URL(process.env.TEST_BASE ?? 'http://127.0.0.1:5173/');
const api = new URL(process.env.TEST_API_BASE ?? 'http://127.0.0.1:8000/');

function requireLocal(url) {
  if (!['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) {
    throw new Error(`冒烟测试只允许本机地址：${url.origin}`);
  }
}

async function get(url, label) {
  const response = await fetch(url, { signal: AbortSignal.timeout(10_000) });
  if (!response.ok) throw new Error(`${label} 返回 HTTP ${response.status}`);
  return response;
}

async function main() {
  requireLocal(front);
  requireLocal(api);

  const html = await (await get(front, '前端入口')).text();
  if (!/id=["']root["']/.test(html)) {
    throw new Error('前端入口缺少 React root 容器');
  }

  const ready = await (await get(new URL('/readyz', api), '后端就绪检查')).json();
  if (!ready.ok || !ready.checks?.db || !ready.checks?.storage || !ready.checks?.analysis) {
    throw new Error(`后端未就绪：${JSON.stringify(ready.checks ?? {})}`);
  }

  const stories = await (await get(new URL('/api/stories', api), '作品列表')).json();
  if (!Array.isArray(stories)) throw new Error('作品列表响应不是数组');

  console.log('HTTP 冒烟通过：前端入口、数据库/存储/分析就绪、作品列表（全程只读）');
}

main().catch((error) => {
  console.error(`HTTP 冒烟失败：${error instanceof Error ? error.message : String(error)}`);
  process.exitCode = 1;
});
