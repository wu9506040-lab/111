import { useState } from 'react';
import { apiPost } from '../../api/client';
import { useAppContext } from '../../store/AppContext';
import { ModalShell } from './ModalShell';

const ADMIN_ROLES = ['管理层', '计划主管'];

interface OnboardingApplyResult {
  applied_items?: string[];
  autonomy_mode?: string;
  run_initial_plan?: boolean;
}

export function OnboardingWizardModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { pushToast, refreshAll, canAct, roleDenyReason } = useAppContext();
  const [industry, setIndustry] = useState('食品快消（保质期+大促+CIP）');
  const [boxRatio, setBoxRatio] = useState(12);
  const [cipMinutes, setCipMinutes] = useState(45);
  const [otCap, setOtCap] = useState(2);
  const [retMode, setRetMode] = useState('flag_isolate');
  const [autoMode, setAutoMode] = useState('exception_auto');
  const [runNow, setRunNow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<OnboardingApplyResult | null>(null);

  const allowed = canAct(ADMIN_ROLES);
  const denyTip = roleDenyReason(ADMIN_ROLES);

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      width={680}
      title="3 天上线 · 对话式 AI 实施顾问向导"
      subtitle="回答 6 个大白话问题，一次性配好全平台 4 域算子与自治规则"
    >
      <label className="field-label">
        1. 贵厂所属行业模板
        <select className="text-input" value={industry} onChange={(e) => setIndustry(e.target.value)}>
          <option>食品快消（保质期+大促+CIP）</option>
          <option>B2B 工业/装备制造（按单不补0）</option>
          <option>电商美妆/服饰（高退货红冲）</option>
        </select>
      </label>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
        <label className="field-label">
          2. 标准箱规（1 箱 = 多少件）
          <input className="text-input" type="number" min={1} value={boxRatio} onChange={(e) => setBoxRatio(Number(e.target.value))} />
        </label>
        <label className="field-label">
          3. 过敏原/深浅色 CIP 清洗时长（分钟，0 为不需要）
          <input className="text-input" type="number" min={0} value={cipMinutes} onChange={(e) => setCipMinutes(Number(e.target.value))} />
        </label>
        <label className="field-label">
          4. 产线每日最大加班上限（小时）
          <input className="text-input" type="number" min={0} max={6} step={0.5} value={otCap} onChange={(e) => setOtCap(Number(e.target.value))} />
        </label>
        <label className="field-label">
          5. 退货负值处理口径
          <select className="text-input" value={retMode} onChange={(e) => setRetMode(e.target.value)}>
            <option value="flag_isolate">隔离不训练（食品/B2B推荐）</option>
            <option value="redflush_net">向前 2 周跨周红冲净额（电商推荐）</option>
          </select>
        </label>
      </div>
      <label className="field-label">
        6. 系统每周自动化程度
        <select className="text-input" value={autoMode} onChange={(e) => setAutoMode(e.target.value)}>
          <option value="exception_auto">例外自治（推荐：安全项自动跑，仅异常问我）</option>
          <option value="strict">严格审核（每一步都等人工确认）</option>
          <option value="high_auto">高度自治（除硬红线外全自动闭环）</option>
        </select>
      </label>
      <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5, cursor: 'pointer' }}>
        <input type="checkbox" checked={runNow} onChange={(e) => setRunNow(e.target.checked)} />
        配完参数后立刻跑通首版全链路智能计划
      </label>
      <button
        className="btn btn-primary"
        disabled={!allowed || busy}
        title={denyTip}
        onClick={async () => {
          setBusy(true);
          try {
            const r = await apiPost<OnboardingApplyResult>('/onboarding/apply-answers', {
              industry,
              box_ratio: boxRatio,
              cip_minutes: cipMinutes,
              daily_ot_cap_h: otCap,
              return_mode: retMode,
              autonomy_mode: autoMode,
              run_initial_plan: runNow,
            });
            setResult(r);
            pushToast('ok', 'AI 实施顾问已完成全平台一键配参');
            refreshAll();
          } catch (e) {
            pushToast('err', e instanceof Error ? e.message : '初始化失败');
          } finally {
            setBusy(false);
          }
        }}
      >
        {busy ? 'AI 正在编译配置全平台…' : '一键生成并应用本厂配置'}
      </button>
      {result && (
        <div className="banner banner-ok" style={{ marginBottom: 0 }}>
          <strong>已完成初始化：</strong>
          <ul style={{ margin: '6px 0 0', paddingLeft: 18 }}>
            {(result.applied_items || []).map((it: string, i: number) => <li key={i}>{it}</li>)}
          </ul>
        </div>
      )}
    </ModalShell>
  );
}
