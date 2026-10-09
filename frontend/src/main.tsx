import { lazy, StrictMode, Suspense, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { Toaster } from 'sonner';
import './index.css';
import ErrorBoundary from './components/ErrorBoundary';
import { authStore } from './lib/auth/authStore';
import { subscribeApiError } from './lib/api';

const App = lazy(() => import('./App'));
const WorldShell = lazy(() => import('./analysis/pages/WorldShell'));

function RouteFallback() {
  return (
    <div className="flex h-screen items-center justify-center text-sm text-[#8a7059]">
      加载中...
    </div>
  );
}

/** 全局 API 错误监听 */
function useGlobalApiErrorToast() {
  useEffect(() => {
    return subscribeApiError((err) => {
      if (err.status === 429) {
        const retry = (err.detail?.retry_after as number | undefined) ?? null;
        // toast 需要单独 import，这里用动态 import 避免循环依赖
        import('sonner').then(({ toast }) => {
          toast.warning('请求过于频繁', {
            description: retry ? `请 ${retry} 秒后重试` : err.message,
          });
        });
      } else if (err.status === 503) {
        import('sonner').then(({ toast }) => {
          toast.error('服务暂时不可用', { description: err.message });
        });
      }
    });
  }, []);
}

/** 启动时拉取单用户信息 */
function AuthInit({ children }: { children: React.ReactNode }) {
  const ready = authStore((s) => s.ready);

  useGlobalApiErrorToast();

  // hydrate 内部已包含 fetchMe，无需再手动拉取
  useEffect(() => {
    authStore.getState().hydrate();
  }, []);

  if (!ready) {
    return (
      <div className="flex h-screen items-center justify-center text-sm text-[#8a7059]">
        加载中...
      </div>
    );
  }
  return <>{children}</>;
}

const isWorldPath = () => /^\/world\/\d+/.test(window.location.pathname);

/**
 * 根组件：按 URL 分叉渲染。
 * /world/:id → WorldShell（在 BrowserRouter 之外，世界观内部自带 MemoryRouter）；
 * 其余 → BrowserRouter 包裹的主应用。
 */
function Root() {
  const [worldMode, setWorldMode] = useState(isWorldPath);

  useEffect(() => {
    let active = true;
    const sync = () => {
      if (active) setWorldMode(isWorldPath());
    };
    window.addEventListener('popstate', sync);
    // react-router 的 useNavigate 走 history.pushState/replaceState，
    // 这俩不触发 popstate——包一层，主应用跳转到 /world/:id 时也能切到世界观。
    const origPush = window.history.pushState.bind(window.history);
    const origReplace = window.history.replaceState.bind(window.history);
    window.history.pushState = (...args: Parameters<History['pushState']>) => {
      origPush(...args);
      // BrowserRouter 可能正处于渲染期；同步更新外层 Root 会触发跨组件 setState 警告。
      queueMicrotask(sync);
    };
    window.history.replaceState = (...args: Parameters<History['replaceState']>) => {
      origReplace(...args);
      queueMicrotask(sync);
    };
    return () => {
      active = false;
      window.removeEventListener('popstate', sync);
      window.history.pushState = origPush;
      window.history.replaceState = origReplace;
    };
  }, []);

  if (worldMode) {
    return (
      <Suspense fallback={<RouteFallback />}>
        <WorldShell />
      </Suspense>
    );
  }
  return (
    <BrowserRouter>
      <Suspense fallback={<RouteFallback />}>
        <App />
      </Suspense>
    </BrowserRouter>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>
      <AuthInit>
        <Root />
      </AuthInit>
    </ErrorBoundary>
    <Toaster
      position="bottom-right"
      className="app-toaster"
      closeButton
      duration={5000}
      toastOptions={{
        className: 'app-toast',
        closeButtonAriaLabel: '关闭提示',
      }}
    />
  </StrictMode>,
);
