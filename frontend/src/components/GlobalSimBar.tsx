import { useEffect, useRef, useState } from 'react';
import { fmtNum } from '../api/client';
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
 * 全局模拟经营条：一句话说清「出什么事了」，系统分流推演，给出改前改后与白盒口径，
 * 人工确认后按影响范围发布，覆盖为新的生效版本。它常驻在顶栏下方，四页共用。
 */
export default function GlobalSimBar() {
  const {
    simState,
    openGlobalSim,
    exitGlobalSim,
    resetGlobalSim,
    runGlobalSimEvent,
    publishGlobalSim,
  } = useAppContext();

  const [text, setText] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [listening, setListening] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  useEffect(() => {
    if (simState.composerOpen && inputRef.current) inputRef.current.focus();
  }, [simState.composerOpen]);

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

  const submit = async () => {
    if (!text.trim() && !files.length) return;
    await runGlobalSimEvent(text, files);
    setText('');
    setFiles([]);
  };

  const toggleVoice = () => {
    const W = window as SpeechWindow;
    const SR = W.SpeechRecognition || W.webkitSpeechRecognition;
    if (!SR) {
      alert('当前浏览器不支持语音转文字，请直接打字或改用 Chrome / Edge');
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

  if (!simState.active) {
    return (
      <button className="btn btn-sm btn-ghost" onClick={openGlobalSim} title="有情况就点这里：说一句，系统重排一版给你看">
        模拟经营
      </button>
    );
  }

  return (
    <div className="sim-bar">
      <div className="sim-bar-head">
        <span className="sim-dot" />
        <strong style={{ fontSize: 12.5 }}>模拟经营中</strong>
        <span style={{ fontSize: 11.5, color: 'var(--faint)' }}>改动只在草稿里，未发布不影响生效计划</span>

        <div style={{ display: 'flex', gap: 6, marginLeft: 10 }}>
          {([
            ['demand', '需求预测'],
            ['inventory', '库存与齐套'],
            ['aps', '智能排产'],
          ] as const).map(([key, label]) => {
            const on = simState.affected[key];
            return (
              <span
                key={key}
                className={`sim-chip ${on ? 'on' : ''}`}
                style={{ cursor: 'default' }}
                title={on ? `本次变动影响到「${label}」，发布时会一并生效` : `本次变动不涉及「${label}」`}
              >
                {on ? '●' : '○'} {label}
              </span>
            );
          })}
        </div>

        <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
          <button
            className="btn btn-sm btn-ghost"
            onClick={() => resetGlobalSim()}
            title="清空本轮草稿，回到当前生效计划"
          >
            重置
          </button>
          <button className="btn btn-sm btn-ghost" onClick={exitGlobalSim} title="退出模拟，不保存草稿">
            退出
          </button>
          <button
            className="btn btn-sm btn-primary"
            disabled={!hasPublishable || simState.running}
            onClick={() => setConfirmOpen(true)}
            title={hasPublishable ? '把草稿按影响范围发布为新的生效版本' : '先推演一次或手工拖拽一张工单再发布'}
          >
            发布生效
          </button>
        </div>
      </div>

      <div className="sim-bar-body">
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
                submit();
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
            <button className="btn btn-sm btn-ghost" onClick={() => fileRef.current?.click()} title="上传 Excel / CSV / PDF / 图片">
              附件
            </button>
            <button
              className={`btn btn-sm ${listening ? 'btn-soft' : 'btn-ghost'}`}
              onClick={toggleVoice}
              title="语音说一句（Web Speech API）"
            >
              {listening ? '收音中…' : '语音'}
            </button>
            <button className="btn btn-sm btn-primary" onClick={submit} disabled={simState.running}>
              {simState.running ? '推演中…' : '推演一版'}
            </button>
          </div>
        </div>

        {files.length > 0 && (
          <div className="sim-files">
            {files.map((f, idx) => (
              <span key={`${f.name}-${idx}`} className="pill">
                {f.name}
                <button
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
          <div className="sim-rule" style={{ background: '#f5f3ff' }}>
            <span className="sim-rule-tag">排产草稿</span>
            <span>当前只有甘特手工拖拽调整，未经过事件推演；确认后按「智能排产」影响范围发布。</span>
          </div>
        )}

        {result && (
          <div className="sim-result">
            <div className="sim-result-line">
              <span className={`pill ${result.event_type === 'factory' ? 'pill-warn' : 'pill-brand'}`}>
                {EVENT_LABEL[result.event_type] || '事件'}
              </span>
              <strong>{result.summary}</strong>
              <span style={{ color: 'var(--faint)', fontSize: 11.5 }} className="tnum">
                {result.computed_at} · 解析器 {result.parsed_by}
              </span>
            </div>

            <div className="sim-diff">
              <DiffCell label="12周需求合计" before={result.diff.old_forecast_sum} after={result.diff.new_forecast_sum} digits={0} />
              <DiffCell label="按期交付率" before={result.diff.old_otd} after={result.diff.new_otd} suffix="%" />
              <DiffCell label="延期工单" before={result.diff.old_late_count} after={result.diff.new_late_count} suffix=" 单" digits={0} />
            </div>

            <div className="sim-rule">
              <span className="sim-rule-tag">为什么这么排</span>
              <span>{result.scope_rule}</span>
            </div>

            {result.maint_blocks.length > 0 && (
              <div className="sim-rule" style={{ background: '#fff7ed' }}>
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

      {confirmOpen && hasPublishable && (
        <div className="sim-confirm-mask" onClick={() => setConfirmOpen(false)}>
          <div className="sim-confirm" onClick={(e) => e.stopPropagation()}>
            <div style={{ fontSize: 14.5, fontWeight: 700 }}>确认发布这一版吗？</div>
            <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 8, lineHeight: 1.7 }}>
              发布后将覆盖当前生效版本，产线按新表执行；旧版本会留档可追溯。
              <br />
              影响范围：
              {simState.affected.demand ? ' 需求预测' : ''}
              {simState.affected.inventory ? ' 库存与齐套' : ''}
              {simState.affected.aps ? ` 智能排产${simState.apsDraftEdited ? `（${result ? '含手工拖拽草稿' : '手工拖拽草稿'}）` : ''}` : ''}
              {!(simState.affected.demand || simState.affected.inventory || simState.affected.aps) && ' 无（本次推演未产生可发布变动）'}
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
                确认发布
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function DiffCell({
  label,
  before,
  after,
  digits = 1,
  suffix = '',
}: {
  label: string;
  before: number;
  after: number;
  digits?: number;
  suffix?: string;
}) {
  const delta = after - before;
  const better = label === '延期工单' ? delta < 0 : delta >= 0;
  const color = Math.abs(delta) < 0.05 ? 'var(--faint)' : better ? '#15803d' : '#b91c1c';
  return (
    <div className="sim-diff-cell">
      <div style={{ fontSize: 11, color: 'var(--faint)' }}>{label}</div>
      <div className="tnum" style={{ fontSize: 13.5, fontWeight: 700 }}>
        {fmtNum(before, digits)}
        {suffix} <span style={{ color: 'var(--faint)' }}>→</span>{' '}
        <span style={{ color }}>{fmtNum(after, digits)}</span>
        {suffix}
      </div>
    </div>
  );
}
