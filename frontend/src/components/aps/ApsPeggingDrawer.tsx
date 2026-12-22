import React from 'react';
import { fmtNum } from '../../api/client';
import type { ApsJob } from '../ApsInterventionModals';
import { TermTip } from '../TermTip';
import type { PeggingTraceData, RescueOption } from './apsTypes';

interface ApsPeggingDrawerProps {
  selectedJob: ApsJob;
  peggingTrace: PeggingTraceData | null;
  peggingLoading: boolean;
  selectedRescueId: string | null;
  rescueBusyId: string | null;
  onExecuteRescue: (opt: RescueOption) => void;
}

export const ApsPeggingDrawer = React.memo(function ApsPeggingDrawer({
  selectedJob,
  peggingTrace,
  peggingLoading,
  selectedRescueId,
  rescueBusyId,
  onExecuteRescue,
}: ApsPeggingDrawerProps) {
  return (
    <div
      data-testid="v133-pegging-trace-section"
      style={{
        background: '#f8fafc',
        border: '1px solid #cbd5e1',
        borderRadius: 10,
        padding: '10px 12px',
        marginBottom: 10,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <strong style={{ fontSize: 13, color: '#0f172a' }}>🔍 白盒因果追溯 (<TermTip term="Pegging" label="Pegging" />) & 一键救火试算</strong>
        {peggingTrace?.demand_pegging && (
          <span style={{ fontSize: 11, color: '#475569' }}>
            渠道：{String(peggingTrace.demand_pegging.channel_owner ?? '')} · 预计销售金额 ¥{fmtNum(Number(peggingTrace.demand_pegging.revenue_yuan ?? 0), 0)}
          </span>
        )}
      </div>
      {peggingLoading && <div style={{ fontSize: 12, color: '#64748b' }}>正在追溯排程约束因果链…</div>}
      {!peggingLoading && peggingTrace?.found && (
        <>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5, marginBottom: 10 }}>
            {(peggingTrace.constraint_causes || []).map((c, idx) => (
              <div
                key={idx}
                data-pegging-cause={c.category}
                style={{
                  fontSize: 12,
                  padding: '6px 8px',
                  borderRadius: 6,
                  background: c.severity === 'danger' ? '#fef2f2' : c.severity === 'warn' ? '#fffbeb' : c.severity === 'ok' ? '#ecfdf5' : '#eff6ff',
                  border: `1px solid ${c.severity === 'danger' ? '#fecaca' : c.severity === 'warn' ? '#fde68a' : c.severity === 'ok' ? '#a7f3d0' : '#bfdbfe'}`,
                }}
              >
                <div style={{ fontWeight: 700, color: '#0f172a' }}>
                  [{c.category}] {c.title}
                </div>
                <div style={{ fontSize: 11.5, color: '#475569', marginTop: 2 }}>{c.detail}</div>
              </div>
            ))}
          </div>

          <div style={{ fontSize: 12, fontWeight: 700, color: '#334155', marginBottom: 6 }}>
            ⚡ 一键救火执行（对比额外成本与提前工时，点击直接执行）
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))', gap: 6 }}>
            {(peggingTrace.rescue_options || [])
              .filter((opt) => {
                const isShortage = selectedJob.status === '缺料待排' || selectedJob.kitting_status === '缺料';
                if (opt.option_id === 'double_shift' && (opt.hidden_for_shortage || isShortage)) return false;
                return true;
              })
              .map((opt) => {
                const isPicked = selectedRescueId === opt.option_id;
                const isBusy = rescueBusyId === opt.option_id;
                return (
                  <button
                    key={opt.option_id}
                    type="button"
                    data-rescue-opt={opt.option_id}
                    disabled={!opt.feasible || rescueBusyId !== null}
                    onClick={() => onExecuteRescue(opt)}
                    style={{
                      textAlign: 'left',
                      padding: '7px 8px',
                      borderRadius: 8,
                      border: `1px solid ${isPicked ? '#2563eb' : opt.feasible ? '#cbd5e1' : '#e2e8f0'}`,
                      background: isPicked ? '#eff6ff' : opt.feasible ? '#ffffff' : '#f1f5f9',
                      cursor: opt.feasible && !rescueBusyId ? 'pointer' : 'not-allowed',
                      opacity: opt.feasible ? 1 : 0.65,
                    }}
                  >
                    <div style={{ fontSize: 11.5, fontWeight: 700, color: '#0f172a', marginBottom: 3 }}>
                      {isBusy ? '执行中…' : opt.title}
                    </div>
                    <div style={{ fontSize: 11, color: '#dc2626', fontWeight: 600 }}>
                      {opt.feasible ? `+¥${fmtNum(opt.extra_cost_yuan, 0)}` : '不可用'}
                      {opt.feasible && <span style={{ color: '#059669', marginLeft: 4 }}>省 {opt.saved_hours}h</span>}
                    </div>
                    <div style={{ fontSize: 10.5, color: '#64748b', marginTop: 2, lineHeight: 1.35 }}>{opt.summary}</div>
                  </button>
                );
              })}
          </div>
        </>
      )}
    </div>
  );
});
