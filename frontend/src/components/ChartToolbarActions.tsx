import { ReactNode, RefObject, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';

interface ChartToolbarActionsProps {
  /** 包含 Recharts SVG 图表的容器 ref */
  containerRef: RefObject<HTMLElement | null>;
  /** 导出 PNG 的文件名前缀（自动附带日期） */
  fileName: string;
  /** 全屏预览弹窗标题 */
  title: string;
  /** 可选：全屏时渲染的内容（若不传则提供放大克隆预览或由调用方控制） */
  renderFullscreen?: () => ReactNode;
  /** 可选：导出结果提示回调 */
  onExportResult?: (ok: boolean, message: string) => void;
}

/**
 * 将容器内最大的 Recharts SVG 节点真实光栅化为 2x 高清白底 PNG 并触发浏览器下载。
 */
async function exportContainerSvgToPng(container: HTMLElement, fileName: string): Promise<void> {
  const svgs = Array.from(container.querySelectorAll('svg')).filter((el) => {
    const rect = el.getBoundingClientRect();
    return rect.width >= 160 && rect.height >= 80;
  });
  if (svgs.length === 0) {
    throw new Error('当前图表尚未渲染完成，请稍后重试');
  }
  // 选取面积最大的 SVG 作为主图表
  const svg = svgs.sort((a, b) => {
    const ra = a.getBoundingClientRect();
    const rb = b.getBoundingClientRect();
    return rb.width * rb.height - ra.width * ra.height;
  })[0];

  const rect = svg.getBoundingClientRect();
  const width = Math.max(1, Math.round(rect.width));
  const height = Math.max(1, Math.round(rect.height));

  const clone = svg.cloneNode(true) as SVGSVGElement;
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  clone.setAttribute('width', String(width));
  clone.setAttribute('height', String(height));
  if (!clone.getAttribute('viewBox')) {
    clone.setAttribute('viewBox', `0 0 ${width} ${height}`);
  }

  // 内联关键文本字体样式，确保导出 PNG 与页面观感一致
  const styleEl = document.createElementNS('http://www.w3.org/2000/svg', 'style');
  styleEl.textContent = `
    text { font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif; }
  `;
  clone.insertBefore(styleEl, clone.firstChild);

  const serializer = new XMLSerializer();
  const svgStr = serializer.serializeToString(clone);
  const svgBlob = new Blob([svgStr], { type: 'image/svg+xml;charset=utf-8' });
  const url = URL.createObjectURL(svgBlob);

  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const image = new Image();
      image.onload = () => resolve(image);
      image.onerror = () => reject(new Error('SVG 图像解码失败'));
      image.src = url;
    });

    const scale = 2;
    const pad = 20;
    const canvas = document.createElement('canvas');
    canvas.width = (width + pad * 2) * scale;
    canvas.height = (height + pad * 2) * scale;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('浏览器 Canvas 上下文不可用');

    ctx.scale(scale, scale);
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, width + pad * 2, height + pad * 2);
    ctx.drawImage(img, pad, pad, width, height);

    const pngUrl = canvas.toDataURL('image/png');
    const safeName = fileName.replace(/[\\/:*?"<>|]/g, '_');
    const stamp = new Date().toISOString().slice(0, 10);
    const a = document.createElement('a');
    a.href = pngUrl;
    a.download = `${safeName}_${stamp}.png`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  } finally {
    URL.revokeObjectURL(url);
  }
}

export function ChartToolbarActions({
  containerRef,
  fileName,
  title,
  renderFullscreen,
  onExportResult,
}: ChartToolbarActionsProps) {
  const [exporting, setExporting] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);

  useEffect(() => {
    if (!fullscreen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setFullscreen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [fullscreen]);

  const handleExport = async () => {
    if (!containerRef.current || exporting) return;
    setExporting(true);
    try {
      await exportContainerSvgToPng(containerRef.current, fileName);
      onExportResult?.(true, `已导出高清 PNG：${fileName}`);
    } catch (err) {
      onExportResult?.(false, err instanceof Error ? err.message : '导出 PNG 失败');
    } finally {
      setExporting(false);
    }
  };

  return (
    <>
      <div className="chart-toolbar-actions">
        <button
          type="button"
          className="btn btn-sm btn-ghost"
          onClick={handleExport}
          disabled={exporting}
          title="导出高清白底 PNG 图片（2x 分辨率）"
          aria-label={`导出${title}为PNG图片`}
        >
          {exporting ? '导出中…' : '导出 PNG'}
        </button>
        {renderFullscreen && (
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => setFullscreen(true)}
            title="全屏放大查看图表"
            aria-label={`全屏查看${title}`}
          >
            全屏
          </button>
        )}
      </div>

      {fullscreen &&
        renderFullscreen &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            className="chart-fullscreen-mask modal-backdrop"
            role="dialog"
            aria-modal="true"
            aria-label={`${title} 全屏视图`}
            onClick={() => setFullscreen(false)}
          >
            <div className="chart-fullscreen-panel" onClick={(e) => e.stopPropagation()}>
              <div className="chart-fullscreen-hdr">
                <strong style={{ fontSize: 15, color: '#0f172a' }}>{title}</strong>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={handleExport}
                    disabled={exporting}
                  >
                    {exporting ? '导出中…' : '导出 PNG'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => setFullscreen(false)}
                  >
                    退出全屏 (Esc)
                  </button>
                </div>
              </div>
              <div className="chart-fullscreen-body">{renderFullscreen()}</div>
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}

export default ChartToolbarActions;
