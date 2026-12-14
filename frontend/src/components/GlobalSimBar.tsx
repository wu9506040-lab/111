import { useEffect, useRef, useState } from 'react';
import { apiGet, fmtNum } from '../api/client';
import { useAppContext } from '../store/AppContext';

const EVENT_LABEL: Record<string, string> = {
  factory: '工厂侧',
  insert: '插单',
  market: '市场侧',
  mixed: '混合事件',
};

interface SpeechResultEventLike {
  results?: {
    [index: number]: {
      [index: number]: { transcript?: string };
    };
  };
}

interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: SpeechResultEventLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

interface SpeechRecognitionConstructor {
  new (): SpeechRecognitionLike;
}

type SpeechWindow = Window & {
  SpeechRecognition?: SpeechRecognitionConstructor;
  webkitSpeechRecognition?: SpeechRecognitionConstructor;
};

interface MaintBlockLike {
  line_code?: string;
  start_date?: string;
  hours?: number;
  label?: string;
  type?: string;
}

/**
 * 全站平行推演态横幅：橙色全宽常驻在双层顶栏下方，四个一级工作台共享同一份草稿上下文。
 * 场景摘要 → 跨页 KPI 预览 → 一键签发统一变更单（CR）→ 退出推演，全程不污染正式生效计划。
 */
export default function GlobalSimBar() {
  const {
    simState,
    exitGlobalSim,
    resetGlobalSim,
    runGlobalSimEvent,
    publishGlobalSim,
    pushToast,
    setSimAffected,
  } = useAppContext();

  const [text, setText] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [listening, setListening] = useState(false);
  const [expanded, setExpanded] = useState(simState.composerOpen);
  const [nextCr, setNextCr] = useState('');
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  useEffect(() => {
    if (simState.composerOpen) {
      setExpanded(true);
      window.setTimeout(() => inputRef.current?.focus(), 40);
    }
  }, [simState.composerOpen]);

  // 预留当日下一个统一变更单号，发布时由后端按同一规则签发
  useEffect(() => {
    if (!simState.active) return;
    let alive = true;
    apiGet<{ cr_no: string }>('/governance/change-requests/next')
      .then((res) => {
        if (alive) setNextCr(res.cr_no);
      })
      .catch(() => {
        if (alive) setNextCr('');
      });
    return () => {
      alive = false;
    };
  }, [simState.active, simState.result]);

  // Ctrl+V 直接粘贴截图
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      if (!simState.active) return;
      const items = e.clipboardData?.items;
      if (!items) return;
      const imgs: File[] = [];
      for (let i = 0; i < items.length; i += 1) {
        if (items[i].type.startsWith('image/')) {
          const f = items[i].getAsFile();
          if (f) imgs.push(f);
        }
      }
      if (imgs.length) {
        setFiles((prev) => [...prev, ...imgs]);
        e.preventDefault();
      }
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [simState.active]);

  const result = simState.result;
  const hasPublishable = Boolean(result || simState.apsDraftEdited);
  const scenario = result?.summary || simState.events[simState.events.length - 1] || '';

  const submit = async () => {
    if (!text.trim() && !files.length) return;
    await runGlobalSimEvent(text, files);
    setText('');
    setFiles([]);
    setExpanded(false);
  };

  const toggleVoice = () => {
    const W = window as SpeechWindow;
    const SR = W.SpeechRecognition || W.webkitSpeechRecognition;
    if (!SR) {
      pushToast('warn', '当前浏览器不支持语音转文字，请直接打字或改用 Chrome / Edge');
      return;
    }
    if (listening) {
      recognitionRef.current?.stop();
      setListening(false);
      return;
    }
    const rec = new SR();
    rec.lang = 'zh-CN';
    rec.continuous = false;
    rec.interimResults = false;
    rec.onresult = (ev: SpeechResultEventLike) => {
      const said = ev.results?.[0]?.[0]?.transcript || '';
      setText((prev) => (prev ? `${prev}${said}` : said));
    };
    rec.onend = () => setListening(false);
    rec.start();
    recognitionRef.current = rec;
    setListening(true);
  };

  if (!simState.active) return null;

  return (
    <div className="sim-banner" role="status" aria-live="polite">
      <div className="sim-banner-main">
        <span className="sim-banner-tag">
          <span className="sim-banner-dot" />
          全站平行推演态
        </span>

        <div className="sim-banner-scenario" title={scenario || '等待描述场景'}>
          <strong>{scenario ? scenario.slice(0, 92) : '等待你描述一个场景'}</strong>
          <span>
            {result
              ? `${EVENT_LABEL[result.event_type] || '事件'} · 解析器 ${result.parsed_by} · ${result.computed_at}`
              : '四个工作台共享同一份草稿，未签发变更单前不生效'}
          </span>
        </div>

        <div className="sim-banner-kpis">
          {result ? (
            <>
              <span className="sim-banner-kpi">
                12 周需求 <b className="tnum">{fmtNum(result.diff.old_forecast_sum, 0)}</b>
                <span className="sim-arrow">→</span>
                <b className="tnum sim-kpi-after">{fmtNum(result.diff.new_forecast_sum, 0)}</b>
              </span>
              <span className="sim-banner-kpi">
                按期交付 <b className="tnum">{fmtNum(result.diff.old_otd, 1)}%</b>
                <span className="sim-arrow">→</span>
                <b className="tnum sim-kpi-after">{fmtNum(result.diff.new_otd, 1)}%</b>
              </span>
              <span className="sim-banner-kpi">
                延期工单 <b className="tnum">{result.diff.old_late_count}</b>
                <span className="sim-arrow">→</span>
                <b className="tnum sim-kpi-after">{result.diff.new_late_count}</b>
              </span>
            </>
          ) : (
            (['demand', 'inventory', 'aps'] as const).map((key) => {
              const label = key === 'demand' ? '需求预测' : key === 'inventory' ? '库存健康' : '智能排产';
              const on = simState.affected[key];
              return (
                <button
                  key={key}
                  type="button"
                  className={`sim-chip ${on ? 'on' : ''}`}
                  onClick={() => setSimAffected({ ...simState.affected, [key]: !on })}
                  title="点击切换本侧是否纳入推演影响范围"
                >
                  {on ? '●' : '○'} {label}
                </button>
              );
            })
          )}
        </div>

        <div className="sim-banner-actions">
          <button
            type="button"
            className="btn btn-sm btn-cr"
            disabled={!hasPublishable || simState.running}
            onClick={() => setConfirmOpen(true)}
            title={hasPublishable ? '按影响范围发布，并签发跨页统一变更单' : '先推演一次或手工拖拽一张工单再发布'}
          >
            生成并发布统一变更单{nextCr ? ` (${nextCr})` : ''}
          </button>
          <button type="button" className="btn btn-sm btn-ghost" onClick={exitGlobalSim} title="退出推演，不保存草稿">
            退出推演
          </button>
          <button type="button" className="link-btn sim-expand" onClick={() => setExpanded((v) => !v)}>
            {expanded ? '收起场景' : '调整场景'}
          </button>
        </div>
      </div>

      {expanded && (
        <div className="sim-banner-body">
          <div
            className="sim-input-wrap"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              const dropped = Array.from(e.dataTransfer.files || []);
              if (dropped.length) setFiles((prev) => [...prev, ...dropped]);
            }}
          >
            <textarea
              ref={inputRef}
              className="sim-textarea"
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  void submit();
                }
              }}
              placeholder="出什么事了？例如：3号线明天上午停机4小时做检修 / 客户急单 沙琪玛 500箱 下周三要 / 618大促华南需求上调20%"
              rows={2}
            />
            <div className="sim-input-actions">
              <input
                ref={fileRef}
                type="file"
                multiple
                accept=".xlsx,.xls,.csv,.pdf,image/*"
                style={{ display: 'none' }}
                onChange={(e) => {
                  const picked = Array.from(e.target.files || []);
                  if (picked.length) setFiles((prev) => [...prev, ...picked]);
                  if (fileRef.current) fileRef.current.value = '';
                }}
              />
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => fileRef.current?.click()} title="上传 Excel / CSV / PDF / 图片">
                附件
              </button>
              <button
                type="button"
                className={`btn btn-sm ${listening ? 'btn-soft' : 'btn-ghost'}`}
                onClick={toggleVoice}
                title="语音说一句（Web Speech API）"
              >
                {listening ? '收音中…' : '语音'}
              </button>
              <button type="button" className="btn btn-sm btn-primary" onClick={() => void submit()} disabled={simState.running}>
                {simState.running ? '推演中…' : '推演一版'}
              </button>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => resetGlobalSim()} title="清空本轮草稿，回到当前生效计划">
                重置
              </button>
            </div>
          </div>

          {files.length > 0 && (
            <div className="sim-files">
              {files.map((f, idx) => (
                <span key={`${f.name}-${idx}`} className="pill">
                  {f.name}
                  <button
                    type="button"
                    onClick={() => setFiles((prev) => prev.filter((_, i) => i !== idx))}
                    style={{ border: 'none', background: 'transparent', cursor: 'pointer', marginLeft: 4 }}
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          )}

          {!result && simState.apsDraftEdited && (
            <div className="sim-rule">
              <span className="sim-rule-tag">排产草稿</span>
              <span>当前只有甘特手工拖拽调整，未经过事件推演；确认后按「智能排产」影响范围发布。</span>
            </div>
          )}

          {result && (
            <div className="sim-result">
              <div className="sim-rule">
                <span className="sim-rule-tag">为什么这么排</span>
                <span>{result.scope_rule}</span>
              </div>

              {result.maint_blocks.length > 0 && (
                <div className="sim-rule">
                  <span className="sim-rule-tag">新增停机块</span>
                  <span>
                    {result.maint_blocks
                      .map((raw) => {
                        const b = raw as MaintBlockLike;
                        return `${b.line_code || ''} ${b.start_date || ''} 起 ${fmtNum(b.hours || 0, 1)}h（${b.label || b.type || '停机'}）`;
                      })
                      .join('；')}
                  </span>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {confirmOpen && hasPublishable && (
        <div className="sim-confirm-mask" onClick={() => setConfirmOpen(false)}>
          <div className="sim-confirm" onClick={(e) => e.stopPropagation()}>
            <div style={{ fontSize: 14.5, fontWeight: 700 }}>签发统一变更单并发布这一版？</div>
            <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 8, lineHeight: 1.7 }}>
              发布后覆盖当前生效版本，产线按新表执行；旧版本留档可追溯。
              <br />
              影响范围：
              {simState.affected.demand ? ' 销售预测' : ''}
              {simState.affected.inventory ? ' 库存健康' : ''}
              {simState.affected.aps ? ` 智能排产${simState.apsDraftEdited ? '（含手工拖拽草稿）' : ''}` : ''}
              {!(simState.affected.demand || simState.affected.inventory || simState.affected.aps) && ' 无（本次推演未产生可发布变动）'}
              <br />
              变更单号：<strong className="tnum">{nextCr || '发布时自动签发'}</strong>
            </div>
            <div style={{ display: 'flex', gap: 8, marginTop: 16, justifyContent: 'flex-end' }}>
              <button className="btn btn-sm btn-ghost" onClick={() => setConfirmOpen(false)}>
                再看看
              </button>
              <button
                className="btn btn-sm btn-primary"
                onClick={async () => {
                  setConfirmOpen(false);
                  await publishGlobalSim();
                  setText('');
                }}
              >
                确认签发并发布
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}