import { Component, type ErrorInfo, type ReactNode } from 'react';

interface Props {
  children: ReactNode;
  fallback?: ReactNode;
}

interface State {
  error: Error | null;
}

/**
 * 顶层错误边界。组件渲染出错时不再整页白屏。
 */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // PR3 接 Sentry 后这里会上报
    console.error('[ErrorBoundary]', error, info);
  }

  reset = () => {
    this.setState({ error: null });
  };

  render() {
    if (this.state.error) {
      if (this.props.fallback) return this.props.fallback;
      return (
        <div className="flex min-h-screen flex-col items-center justify-center gap-4 px-6 text-center">
          <div className="text-5xl">😵</div>
          <h1 className="text-xl font-semibold text-[#5f4633]">页面崩溃了</h1>
          <p className="max-w-md text-sm text-[#8a7059]">
            {this.state.error.message || '发生了未知错误'}
          </p>
          <div className="flex gap-3">
            <button
              onClick={this.reset}
              className="rounded-2xl bg-[#5f4633] px-4 py-2 text-sm text-white hover:bg-[#4a3624] transition"
            >
              重试
            </button>
            <button
              onClick={() => window.location.reload()}
              className="rounded-2xl border border-amber-900/20 px-4 py-2 text-sm text-[#5f4633] hover:bg-[#fff8ea] transition"
            >
              刷新页面
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
