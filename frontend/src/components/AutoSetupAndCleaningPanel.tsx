import { useEffect, useState } from 'react';
import { apiGet, apiPost, apiPut, apiUpload } from '../api/client';
import { LockIcon } from './Icons';
import { useAppContext } from '../store/AppContext';

interface RuleDocImport {
  import_id: string;
  filename: string;
  status: string;
  ai_mode: string;
  extracted_rules: { domain: string; category: string; title: string; detail: string }[];
  clarifications: { domain: string; owner_role: string; question: string; options: string[] }[];
  applied_summary: string;
  created_at: string;
}

interface CleaningOp {
  op_id: string;
  step_no: number;
  name: string;
  stage: string;
  description: string;
  is_enabled: boolean;
  is_locked: boolean;
  params: Record<string, unknown>;
  kb_binding: string;
}

interface CleaningDraft {
  draft_id: string;
  version_no: number;
  playbook_name: string;
  status: string;
  autonomy_verdict: string;
  exception_reasons: string[];
  selected_steps: { step_no: number; op_id: string; name: string; affected_rows: number; risk_level: string; action_desc: string }[];
  skipped_steps: { step_no: number; name: string; reason: string }[];
  shadow_diff: {
    health_score_before: number;
    health_score_after: number;
    selected_step_count: number;
    skipped_step_count: number;
    total_affected_rows: number;
    promo_protected_spikes: number;
  };
}

interface CleaningStudio {
  profile_report: {
    total_rows: number;
    health_score: number;
    promo_protected_spikes: number;
    unexplained_spikes: number;
    summary_text: string;
  };
  operators: CleaningOp[];
  playbooks: { playbook_id: string; name: string; industry: string; description: string }[];
  drafts: CleaningDraft[];
}

const SAMPLE_SOP = `华南食品厂计划与排产管理制度：
1. 商超渠道按箱发货，标准换算 1箱=12件；双11与年货节大促高峰保留不平滑。
2. 退货单按 2 周内跨周红冲抵消净额。
3. 饮料类产品强受暑期高温影响，礼盒与糕点强受春节年货季影响。
4. 需求预测开启断货还原 1.85 倍上限，采用全局模型 3 折集成并输出 P90 备货上界。
5. L2 产线严禁周末加班；含花生、坚果与乳酸菌产品排在最后并执行 CIP 清洗隔离。`;

export default function AutoSetupAndCleaningPanel() {
  const { refreshTick, refreshAll, pushToast } = useAppContext();
  const [docText, setDocText] = useState('');
  const [docName, setDocName] = useState('企业计划与排产制度.md');
  const [parsingDoc, setParsingDoc] = useState(false);
  const [docResult, setDocResult] = useState<RuleDocImport | null>(null);
  const [recentDocs, setRecentDocs] = useState<RuleDocImport[]>([]);

  const [studio, setStudio] = useState<CleaningStudio | null>(null);
  const [pbId, setPbId] = useState('CPB-FOOD-CPG');
  const [cleanIntent, setCleanIntent] = useState('');
  const [diagnosing, setDiagnosing] = useState(false);
  const [activeDraft, setActiveDraft] = useState<CleaningDraft | null>(null);
  const [showExpertOps, setShowExpertOps] = useState(false);
  const [showCleanDetail, setShowCleanDetail] = useState(false);

  useEffect(() => {
    let alive = true;
    Promise.all([
      apiGet<RuleDocImport[]>('/rule-docs/imports'),
      apiGet<CleaningStudio>('/cleaning/studio'),
    ])
      .then(([docs, st]) => {
        if (!alive) return;
        setRecentDocs(docs || []);
        setStudio(st);
        if (!activeDraft && st.drafts.length > 0) setActiveDraft(st.drafts[0]);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [refreshTick]);

  const handleParseText = async (autoApply: boolean) => {
    if (!docText.trim()) {
      pushToast('warn', '请先粘贴企业规则正文或点击「填入食品厂示例制度」');
      return;
    }
    setParsingDoc(true);
    try {
      const res = await apiPost<RuleDocImport>('/rule-docs/parse-text', {
        filename: docName.trim() || '企业规则制度.md',
        raw_text: docText,
        auto_apply: autoApply,
      });
      setDocResult(res);
      pushToast(
        'ok',
        autoApply
          ? res.applied_summary || `已自动解析并配置 ${res.extracted_rules.length} 条规则`
          : `已提取 ${res.extracted_rules.length} 条规则与 ${res.clarifications.length} 条待确认追问，确认后一键生效`
      );
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setParsingDoc(false);
    }
  };

  const handleUploadRuleFile = async (file: File) => {
    setParsingDoc(true);
    try {
      const res = await apiUpload<RuleDocImport>('/rule-docs/parse-file?auto_apply=false', file);
      setDocResult(res);
      pushToast('ok', `已通读《${file.name}》，抽取 ${res.extracted_rules.length} 条跨模块配置与 ${res.clarifications.length} 条追问`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setParsingDoc(false);
    }
  };

  const handleApplyDoc = async (importId: string) => {
    try {
      const res = await apiPost<RuleDocImport>(`/rule-docs/${importId}/apply`, {});
      setDocResult(res);
      pushToast('ok', res.applied_summary || '规则文档已一键自动配置全平台！');
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleDiagnoseClean = async (autoExec: boolean) => {
    setDiagnosing(true);
    try {
      const dr = await apiPost<CleaningDraft>('/cleaning/diagnose', {
        playbook_id: pbId || null,
        user_intent: cleanIntent,
        auto_execute: autoExec,
      });
      setActiveDraft(dr);
      pushToast(
        dr.status === '已自动放行生效' ? 'ok' : 'info',
        `12 步体检完成：仅选跑 ${dr.shadow_diff.selected_step_count}/12 步（跳过 ${dr.shadow_diff.skipped_step_count} 步）· 状态：${dr.status}`
      );
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setDiagnosing(false);
    }
  };

  const handleApplyCleanDraft = async (decision: 'approve' | 'reject') => {
    if (!activeDraft) return;
    try {
      const res = await apiPost<{ draft: CleaningDraft }>(`/cleaning/drafts/${activeDraft.draft_id}/apply`, {
        decision,
      });
      setActiveDraft(res.draft);
      pushToast('ok', decision === 'approve' ? `清洗方案 ${activeDraft.draft_id} 已执行落库` : `已驳回 ${activeDraft.draft_id}`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleToggleCleanOp = async (op: CleaningOp) => {
    if (op.is_locked) {
      pushToast('warn', `${op.name} 属于中台硬护栏，不可关闭`);
      return;
    }
    try {
      await apiPut(`/cleaning/operators/${op.op_id}`, { is_enabled: !op.is_enabled });
      pushToast('ok', `清洗算子「${op.name}」已${op.is_enabled ? '停用' : '启用'}`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {/* 1. 企业规则文档一键自动配置 */}
      <div className="card" style={{ borderColor: '#bfdbfe', background: 'linear-gradient(180deg,#f8fbff 0%,#ffffff 100%)' }}>
        <div className="card-head">
          <div>
            <h3 className="card-title">企业规则/制度文档一键自动配参（零手工维护）</h3>
            <div className="card-sub">
              上传企业现有的计划/排产/数据规范文档（.md / .txt / .docx / .xlsx / .csv）或粘贴制度原文，AI 自动配置清洗、因子、预测与排产算子，不懂之处自动生成追问卡片
            </div>
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <button className="btn btn-sm" onClick={() => setDocText(SAMPLE_SOP)}>
              填入示例企业制度
            </button>
            <label className="btn btn-sm btn-soft" style={{ cursor: 'pointer' }}>
              上传规则文档
              <input
                type="file"
                accept=".md,.txt,.docx,.xlsx,.csv"
                style={{ display: 'none' }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void handleUploadRuleFile(f);
                  e.currentTarget.value = '';
                }}
              />
            </label>
          </div>
        </div>

        <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
          <input
            className="text-input"
            style={{ width: 220, background: '#fff' }}
            value={docName}
            onChange={(e) => setDocName(e.target.value)}
            placeholder="制度文档名称"
          />
          <button className="btn btn-primary" disabled={parsingDoc} onClick={() => void handleParseText(false)}>
            {parsingDoc ? 'AI 通读编译中…' : 'AI 解析并预览自动配置'}
          </button>
          <button className="btn btn-soft" disabled={parsingDoc} onClick={() => void handleParseText(true)}>
            一键解析并直接生效
          </button>
        </div>

        <textarea
          className="text-input"
          rows={4}
          style={{ width: '100%', background: '#fff', fontSize: 12, lineHeight: 1.5 }}
          placeholder="直接粘贴企业计划/排产/清洗管理制度条款，例如：1箱=12件；双11大促高峰不平滑；L2禁加班；饮料看暑期高温..."
          value={docText}
          onChange={(e) => setDocText(e.target.value)}
        />

        {docResult && (
          <div style={{ marginTop: 12, padding: 12, background: '#fff', border: '1px solid var(--line)', borderRadius: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
              <strong>
                文档解析结果 · {docResult.import_id}（{docResult.filename}）
              </strong>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <span className={`pill ${docResult.status === '已自动生效' ? 'pill-ok' : 'pill-warn'}`}>{docResult.status}</span>
                {docResult.status !== '已自动生效' && (
                  <button className="btn btn-sm btn-primary" onClick={() => void handleApplyDoc(docResult.import_id)}>
                    确认一键配置全平台
                  </button>
                )}
              </div>
            </div>
            {docResult.applied_summary && (
              <div className="banner banner-ok" style={{ marginBottom: 8 }}>{docResult.applied_summary}</div>
            )}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 8, marginBottom: 8 }}>
              {docResult.extracted_rules.map((r, i) => (
                <div key={i} style={{ padding: 8, borderRadius: 8, background: 'var(--surface-alt)', border: '1px solid var(--line-soft)', fontSize: 12 }}>
                  <span className="pill pill-brand" style={{ marginRight: 6 }}>{r.domain}</span>
                  <strong>{r.title}</strong>
                  <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 3 }}>{r.detail}</div>
                </div>
              ))}
            </div>
            {docResult.clarifications.length > 0 && (
              <div className="banner banner-warn" style={{ marginBottom: 0 }}>
                <strong>AI 发现 {docResult.clarifications.length} 处文档未写明的歧义，将在生效后推送至「全局 AI 追问中心」：</strong>
                {docResult.clarifications.map((c, idx) => (
                  <div key={idx} style={{ marginTop: 4 }}>
                    · [{c.owner_role}] {c.question}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {recentDocs.length > 0 && !docResult && (
          <div style={{ marginTop: 8, fontSize: 11.5, color: 'var(--muted)' }}>
            最近已导入制度：{recentDocs.slice(0, 3).map((d) => `${d.filename}(${d.status})`).join(' · ')}
          </div>
        )}
      </div>

      {/* 2. 12步 AI 诊断式数据清洗编排台 */}
      {studio && (
        <div className="card">
          <div className="card-head">
            <div>
              <h3 className="card-title">12 步 AI 诊断式数据清洗台（先体检、按需选步、不盲跑不误杀）</h3>
              <div className="card-sub">{studio.profile_report.summary_text}</div>
            </div>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <span className={`pill ${studio.profile_report.health_score >= 85 ? 'pill-ok' : 'pill-warn'}`}>
                数据健康分 {studio.profile_report.health_score}/100
              </span>
              <button className="btn btn-sm" onClick={() => setShowExpertOps((v) => !v)}>
                {showExpertOps ? '收起 12 步专家算子' : '展开 12 步专家算子配置'}
              </button>
            </div>
          </div>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 12 }}>
            <select className="ctx-select" style={{ minWidth: 210 }} value={pbId} onChange={(e) => setPbId(e.target.value)}>
              {studio.playbooks.map((pb) => (
                <option key={pb.playbook_id} value={pb.playbook_id}>
                  {pb.name}（{pb.industry}）
                </option>
              ))}
            </select>
            <input
              className="text-input"
              style={{ flex: 1, minWidth: 240 }}
              placeholder="补充清洗口径（如：1箱=12件，保留大促高峰不压扁，退货按红冲抵消）"
              value={cleanIntent}
              onChange={(e) => setCleanIntent(e.target.value)}
            />
            <button className="btn btn-primary" disabled={diagnosing} onClick={() => void handleDiagnoseClean(true)}>
              {diagnosing ? 'AI 体检清洗中…' : 'AI 体检并智能清洗（例外自治）'}
            </button>
            <button className="btn" disabled={diagnosing} onClick={() => void handleDiagnoseClean(false)}>
              仅出清洗预览
            </button>
          </div>

          {activeDraft && (
            <div style={{ background: 'var(--surface-alt)', border: '1px solid var(--line)', borderRadius: 10, padding: 12, marginBottom: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: showCleanDetail ? 10 : 0, flexWrap: 'wrap', gap: 6 }}>
                <div style={{ fontSize: 12.5 }}>
                  <strong title={activeDraft.draft_id}>最新清洗方案</strong> · 套用「{activeDraft.playbook_name}」· 仅执行{' '}
                  <strong>{activeDraft.shadow_diff.selected_step_count}/12 步</strong>（跳过 {activeDraft.shadow_diff.skipped_step_count} 步防误伤）
                </div>
                <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <span className={`pill ${activeDraft.status.includes('生效') ? 'pill-ok' : 'pill-warn'}`}>{activeDraft.status}</span>
                  <button className="btn btn-sm" onClick={() => setShowCleanDetail((v) => !v)}>
                    {showCleanDetail ? '收起清洗明细' : '查看 12 步明细'}
                  </button>
                  {activeDraft.status === '待人工审核' && (
                    <>
                      <button className="btn btn-sm btn-primary" onClick={() => void handleApplyCleanDraft('approve')}>
                        批准执行清洗
                      </button>
                      <button className="btn btn-sm btn-ghost" onClick={() => void handleApplyCleanDraft('reject')}>
                        驳回
                      </button>
                    </>
                  )}
                </div>
              </div>
              {showCleanDetail && (
              <div className="grid-12">
                <div className="col-7">
                  <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6 }}>AI 勾选执行的步骤（{activeDraft.selected_steps.length}）</div>
                  <div className="list-stack">
                    {activeDraft.selected_steps.map((s) => (
                      <div key={s.op_id} className="list-item" style={{ background: '#fff' }}>
                        <div>
                          <div style={{ fontWeight: 700, fontSize: 12 }}>
                            第 {s.step_no} 步 · {s.name}（命中 {s.affected_rows} 处）
                          </div>
                          <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>{s.action_desc}</div>
                        </div>
                        <span className={`pill ${s.risk_level === '高' ? 'pill-risk' : s.risk_level === '中' ? 'pill-warn' : 'pill-ok'}`}>
                          风险：{s.risk_level}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
                <div className="col-5">
                  <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6 }}>AI 自动跳过的步骤（{activeDraft.skipped_steps.length}）</div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 11.5, color: 'var(--muted)' }}>
                    {activeDraft.skipped_steps.map((sk) => (
                      <div key={sk.step_no} style={{ padding: '4px 8px', background: '#fff', borderRadius: 6, border: '1px solid var(--line-soft)' }}>
                        <strong>第 {sk.step_no} 步 {sk.name}</strong>：{sk.reason}
                      </div>
                    ))}
                  </div>
                </div>
              </div>
              )}
            </div>
          )}

          {/* 折叠的 12 步专家算子配置（日常默认隐藏不打扰客户） */}
          {showExpertOps && (
            <div style={{ overflowX: 'auto' }}>
              <table className="data-table" style={{ minWidth: 780 }}>
                <thead>
                  <tr>
                    <th style={{ width: 52 }}>步序</th>
                    <th style={{ width: 90 }}>阶段</th>
                    <th>清洗算子与企业差异说明</th>
                    <th style={{ width: 90 }}>状态</th>
                    <th style={{ width: 100 }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {studio.operators.map((op) => (
                    <tr key={op.op_id}>
                      <td className="tnum" style={{ fontWeight: 700 }}>{op.step_no}</td>
                      <td><span className="pill pill-neutral">{op.stage}</span></td>
                      <td>
                        <div style={{ fontWeight: 700, display: 'flex', alignItems: 'center', gap: 5 }}>
                          {op.is_locked && <LockIcon size={12} />}
                          <span>{op.name}</span>
                          <span className="pill pill-brand">{op.kb_binding}</span>
                        </div>
                        <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>{op.description}</div>
                      </td>
                      <td>
                        <span className={`pill ${op.is_enabled ? 'pill-ok' : 'pill-neutral'}`}>
                          {op.is_locked ? '锁定启用' : op.is_enabled ? '已启用' : '已停用'}
                        </span>
                      </td>
                      <td>
                        <button className="btn btn-sm" disabled={op.is_locked} onClick={() => void handleToggleCleanOp(op)}>
                          {op.is_locked ? '硬护栏' : op.is_enabled ? '停用' : '启用'}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
