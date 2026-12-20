import { lazy, StrictMode, Suspense, useEffect } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { Toaster } from 'sonner';
import './index.css';
import ErrorBoundary from './components/ErrorBoundary';
import { authStore } from './lib/auth/authStore';
import { subscribeApiError } from './lib/api';

const App = lazy(() => import('./App'));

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

/**
 * 根组件：全应用统一由单个 BrowserRouter 管理，不再切分主应用与世界观壳。
 */
function Root() {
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
      position="top-right"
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
