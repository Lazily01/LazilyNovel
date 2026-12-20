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
      // 作品分析子应用源码在 src/analysis/，用 @/ 引用
      '@': fileURLToPath(new URL('./src/analysis', import.meta.url)),
    },
  },
  define: {
    // 作品分析引擎已并入主应用 API（/api/analysis/*），不再有独立 /analyzer 子应用前缀。
    'import.meta.env.VITE_API_BASE': JSON.stringify('/api/analysis'),
    // analyzer 组件引用了 __APP_VERSION__（vite define 注入）
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  server: {
    // 默认只绑回环。本应用是单用户、无鉴权（见 backend/app/deps.py），dev server
    // 一旦绑 0.0.0.0，同网段任何人都能打开它读写全部作品、并花掉你的 LLM 额度；
    // /api 又被这里反代到后端，等于把整条 API 也一起让出去了。
    // 确需从平板/手机访问时显式开：VITE_DEV_HOST=0.0.0.0 npm run dev（先确认网络可信）。
    host: process.env.VITE_DEV_HOST || '127.0.0.1',
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        timeout: 0,
        // 强制绕过系统代理（clash/EasyClaw 等代理软件会缓冲 SSE 流）
        agent: false,
        ws: true,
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
            {
              name: 'graph-vendor',
              test: /[\\/]node_modules[\\/](@antv[\\/]|react-force-graph|force-graph|roughjs)[\\/]/,
            },
            {
              name: 'map-vendor',
              test: /[\\/]node_modules[\\/](maplibre-gl|leaflet|react-leaflet|d3-delaunay)[\\/]/,
            },
            {
              name: 'motion-vendor',
              test: /[\\/]node_modules[\\/](motion|framer-motion)[\\/]/,
            },
            {
              name: 'dnd-kit',
              test: /[\\/]node_modules[\\/](@dnd-kit)[\\/]/,
            },
            {
              name: 'radix-markdown',
              test: /[\\/]node_modules[\\/](radix-ui|react-markdown|remark-gfm|dompurify)[\\/]/,
            },
          ],
        },
      },
    },
  },
});
