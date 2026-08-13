import { readFileSync } from 'node:fs';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { fileURLToPath } from 'node:url';

const pkg = JSON.parse(readFileSync('./package.json', 'utf-8'));

/**
 * 手动 chunk 拆分：把"重而稳定"的第三方依赖单独打包，避免：
 * 1. 用户每次小改动都让浏览器重下整个 1.5MB
 * 2. 首屏加载阻塞在不需要的库上（recharts/tiptap 仅在内页用到）
 *
 * 命中策略：第三方依赖按"是否首屏必须"分层。
 * - react-vendor: react/react-dom/react-router 等所有路由都需要
 * - tiptap: 富文本编辑（仅 WritePage）
 * - recharts: 图表（仅 HomePage 仪表盘）
 * - editor-misc: novel/prosemirror 相关
 */
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      // analyzer 子应用源码在 src/analyzer/，用 @/ 引用
      '@': fileURLToPath(new URL('./src/analyzer', import.meta.url)),
    },
  },
  define: {
    // analyzer 的 api/client 用 VITE_API_BASE 作前缀；后端挂在 /analyzer 下，路由前缀 /api。
    // getBase() 会再拼 /api，所以这里只给 /analyzer（参照项目同款约定）。
    'import.meta.env.VITE_API_BASE': JSON.stringify('/analyzer'),
    // analyzer 子应用的 NovelLayout 等组件引用了 __APP_VERSION__（参照项目 vite define 注入）
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  server: {
    host: '0.0.0.0',
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        timeout: 0,
        // 强制绕过系统代理（clash/EasyClaw 等代理软件会缓冲 SSE 流）
        agent: false,
        // SSE / 流式响应：禁止缓冲，数据到了立刻转发给浏览器
        configure: (proxy) => {
          proxy.on('proxyRes', (proxyRes) => {
            const ct = proxyRes.headers['content-type'] || '';
            if (ct.includes('text/event-stream')) {
              proxyRes.headers['x-accel-buffering'] = 'no';
              proxyRes.headers['cache-control'] = 'no-cache';
            }
          });
        },
      },
      '/static': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        agent: false,
      },
      // AI Reader 小说分析子应用（独立构建，由 8000 后端托管）
      '/analyzer': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        agent: false,
        ws: true,
      },
    },
  },
  build: {
    chunkSizeWarningLimit: 700,
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: 'react-vendor',
              test: /[\\/]node_modules[\\/](react|react-dom|react-router|react-router-dom|scheduler)[\\/]/,
            },
            {
              name: 'tiptap',
              test: /[\\/]node_modules[\\/](@tiptap|prosemirror-[\w-]+)[\\/]/,
            },
            {
              name: 'novel-editor',
              test: /[\\/]node_modules[\\/](novel|tippy\.js|@floating-ui)[\\/]/,
            },
            {
              name: 'recharts',
              test: /[\\/]node_modules[\\/](recharts|d3-[\w-]+|victory-vendor|internmap)[\\/]/,
            },
            {
              name: 'ui-kit',
              test: /[\\/]node_modules[\\/](lucide-react|sonner|react-resizable-panels)[\\/]/,
            },
          ],
        },
      },
    },
  },
});
