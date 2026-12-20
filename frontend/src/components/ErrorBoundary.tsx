import { Component, ErrorInfo, ReactNode } from 'react';

interface ErrorBoundaryProps {
  children: ReactNode;
  scope?: string;
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
}

/**
 * 全局/页面级 React ErrorBoundary：
 * 捕获子组件渲染异常，避免整站白屏，并提供一键重试或返回经营总览的能力。
 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false, errorMessage: '' };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error?.message || '页面渲染出现意外错误',
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error(`[ErrorBoundary:${this.props.scope || 'app'}]`, error, info.componentStack);
  }

  handleRetry = (): void => {
    this.setState({ hasError: false, errorMessage: '' });
  };

  handleGoHome = (): void => {
    this.setState({ hasError: false, errorMessage: '' });
    if (typeof window !== 'undefined') {
      window.location.assign('/');
    }
  };

  render(): ReactNode {
    if (!this.state.hasError) return this.props.children;
    return (
      <div
        role="alert"
        style={{
          maxWidth: 520,
          margin: '56px auto',
          padding: '28px 24px',
          background: '#ffffff',
          border: '1px solid #e2e8f0',
          borderRadius: 12,
          boxShadow: '0 8px 24px rgba(15, 23, 42, 0.08)',
          textAlign: 'center',
        }}
      >
        <div style={{ fontSize: 18, fontWeight: 700, color: '#0f172a', marginBottom: 8 }}>
          当前模块渲染异常
        </div>
        <div style={{ fontSize: 13, color: '#64748b', lineHeight: 1.6, marginBottom: 14 }}>
          页面遇到了意外的数据格式或渲染错误，其余模块仍可正常使用。您可以先尝试重新加载本模块。
        </div>
        {this.state.errorMessage && (
          <pre
            style={{
              textAlign: 'left',
              fontSize: 11.5,
              color: '#991b1b',
              background: '#fef2f2',
              border: '1px solid #fecaca',
              borderRadius: 8,
              padding: '8px 10px',
              margin: '0 0 16px',
              overflowX: 'auto',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
            }}
          >
            {this.state.errorMessage}
          </pre>
        )}
        <div style={{ display: 'flex', justifyContent: 'center', gap: 10 }}>
          <button type="button" className="btn btn-primary" onClick={this.handleRetry}>
            重试恢复
          </button>
          <button type="button" className="btn btn-ghost" onClick={this.handleGoHome}>
            返回经营总览
          </button>
        </div>
      </div>
    );
  }
}

export default ErrorBoundary;
