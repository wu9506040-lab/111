import { useEffect, useState } from 'react';
import { apiGet, apiPost, apiPut } from '../api/client';
import { InfoTip } from './InfoTip';
import { useAppContext } from '../store/AppContext';

interface SwitchRowProps {
  label: string;
  tip: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
}

function ToggleSwitch({
  checked,
  disabled,
  onChange,
}: {
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      style={{
        width: 40,
        height: 22,
        borderRadius: 999,
        border: 'none',
        padding: 2,
        cursor: disabled ? 'not-allowed' : 'pointer',
        background: checked ? '#2563eb' : '#cbd5e1',
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: checked ? 'flex-end' : 'flex-start',
        transition: 'background 0.16s ease',
        opacity: disabled ? 0.55 : 1,
        flexShrink: 0,
      }}
    >
      <span
        style={{
          width: 18,
          height: 18,
          borderRadius: '50%',
          background: '#ffffff',
          boxShadow: '0 1px 3px rgba(15,23,42,0.22)',
        }}
      />
    </button>
  );
}

function SwitchRow({ label, tip, checked, disabled, onChange }: SwitchRowProps) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 12,
        padding: '10px 12px',
        background: '#ffffff',
        border: '1px solid var(--line-soft)',
        borderRadius: 10,
      }}
    >
      <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--ink)', display: 'inline-flex', alignItems: 'center' }}>
        {label}
        <InfoTip text={tip} />
      </span>
      <ToggleSwitch checked={checked} disabled={disabled} onChange={onChange} />
    </div>
  );
}

/**
 * 微信/手机设置风格的偏好与自动化开关面板：
 * 所有开关均直连后端真实持久化接口，拨动即刻生效，让用户随时自由掌控系统行为。
 */
export default function WorkspacePreferencesPanel() {
  const { refreshTick, refreshAll, pushToast, canAct } = useAppContext();
  const canEdit = canAct(['管理层', '计划主管', '数据管理员']);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const [schedEnabled, setSchedEnabled] = useState(false);
  const [exceptionAuto, setExceptionAuto] = useState(true);
  const [weekendOt, setWeekendOt] = useState(false);
  const [crossLine, setCrossLine] = useState(true);
  const [quantileBand, setQuantileBand] = useState(true);
  const [stockoutRestore, setStockoutRestore] = useState(true);
  const [alertRules, setAlertRules] = useState({
    load_warn_pct: 95,
    inventory_min_days: 7,
    forecast_drift_pct: 15,
    notify_material_shortage: true,
    notify_data_anomaly: true,
  });
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let alive = true;
    Promise.all([
      apiGet<{ is_enabled: boolean }>('/auto-plan/schedule').catch(() => ({ is_enabled: false })),
      apiGet<{ autonomy_mode: string }>('/autonomy/policy').catch(() => ({ autonomy_mode: 'exception_auto' })),
      apiGet<{ constraints?: { item_name: string; value_num: number; is_enabled: number }[] }>('/config/bundle').catch(() => ({
        constraints: [],
      })),
      apiGet<{ operators?: { op_id: string; is_enabled: boolean }[] }>('/aps/orchestration/studio').catch(() => ({
        operators: [],
      })),
      apiGet<{ operators?: { op_id: string; is_enabled: boolean }[] }>('/demand/orchestration/studio').catch(() => ({
        operators: [],
      })),
      apiGet<{
        load_warn_pct: number;
        inventory_min_days: number;
        forecast_drift_pct: number;
        notify_material_shortage: boolean;
        notify_data_anomaly: boolean;
      }>('/config/alert-rules').catch(() => null),
    ]).then(([sched, pol, cfg, apsSt, demSt, rules]) => {
      if (!alive) return;
      setSchedEnabled(Boolean(sched.is_enabled));
      setExceptionAuto(pol.autonomy_mode !== 'strict');
      const wkC = (cfg.constraints || []).find((c) => c.item_name === '允许周末加班');
      setWeekendOt(Boolean(wkC && Number(wkC.value_num) > 0 && Number(wkC.is_enabled) > 0));
      const clOp = (apsSt.operators || []).find((o) => o.op_id === 'op_cross_line');
      if (clOp) setCrossLine(Boolean(clOp.is_enabled));
      const qOp = (demSt.operators || []).find((o) => o.op_id === 'dop_quantile_risk');
      if (qOp) setQuantileBand(Boolean(qOp.is_enabled));
      const soOp = (demSt.operators || []).find((o) => o.op_id === 'dop_stockout_uncensor');
      if (soOp) setStockoutRestore(Boolean(soOp.is_enabled));
      if (rules) setAlertRules(rules);
      setLoaded(true);
    });
    return () => {
      alive = false;
    };
  }, [refreshTick]);

  const runToggle = async (key: string, fn: () => Promise<void>, okText: string) => {
    setBusyKey(key);
    try {
      await fn();
      pushToast('ok', okText);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setBusyKey(null);
    }
  };

  if (!loaded) return null;

  return (
    <div className="card" style={{ marginBottom: 16, background: '#fafcff' }}>
      <div className="card-head">
        <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
          常用偏好与自动化开关
          <InfoTip text="所有开关拨动后立即生效并持久保存，随时按贵厂实际管理习惯自由开启或关闭。" />
        </h3>
        <button
          className="btn btn-sm"
          disabled={!canEdit || busyKey === 'clear'}
          onClick={() =>
            void runToggle(
              'clear',
              async () => {
                await apiPost('/ops/inbox/clear', {});
              },
              '已清空当前待办收件箱（业务主数据保持不变）'
            )
          }
        >
          {busyKey === 'clear' ? '清理中…' : '清空预设待办'}
        </button>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 10 }}>
        <SwitchRow
          label="定时自动运行计划"
          tip="开启后按设定周期自动完成清洗、预测、产销与排产；关闭则仅在手动点击时运行。"
          checked={schedEnabled}
          disabled={!canEdit || busyKey === 'sched'}
          onChange={(next) => {
            setSchedEnabled(next);
            void runToggle(
              'sched',
              async () => {
                await apiPut('/auto-plan/schedule', { is_enabled: next });
              },
              next ? '已开启定时自动运行计划' : '已关闭定时自动运行'
            );
          }}
        />
        <SwitchRow
          label="常规变动自动生效"
          tip="开启（例外自治）：安全阈值内的常规变动自动生效，仅超红线时打扰人工；关闭（严格审核）：每次变动均需人工逐条审批。"
          checked={exceptionAuto}
          disabled={!canEdit || busyKey === 'auto'}
          onChange={(next) => {
            setExceptionAuto(next);
            void runToggle(
              'auto',
              async () => {
                await apiPut('/autonomy/policy', { autonomy_mode: next ? 'exception_auto' : 'strict' });
              },
              next ? '已切换为「仅异常提醒」模式' : '已切换为「全部人工审核」模式'
            );
          }}
        />
        <SwitchRow
          label="允许周末加班排产"
          tip="开启后旺季瓶颈产线可按设定的周末加班工时上限安排周六/周日加班；关闭则严格只在常规工作日排产。"
          checked={weekendOt}
          disabled={!canEdit || busyKey === 'wkot'}
          onChange={(next) => {
            setWeekendOt(next);
            void runToggle(
              'wkot',
              async () => {
                await apiPut('/config/constraints', {
                  item_name: '允许周末加班',
                  value_num: next ? 1 : 0,
                  is_enabled: true,
                });
              },
              next ? '已允许按上限安排周末加班' : '已关闭周末加班（仅工作日排产）'
            );
          }}
        />
        <SwitchRow
          label="允许跨产线自动分流"
          tip="开启后当主产线满载时，系统自动评估将兼容品类分流至备用产线以提升准时交付率。"
          checked={crossLine}
          disabled={!canEdit || busyKey === 'cross'}
          onChange={(next) => {
            setCrossLine(next);
            void runToggle(
              'cross',
              async () => {
                await apiPut('/aps/orchestration/operators/op_cross_line', { is_enabled: next });
              },
              next ? '已开启跨产线自动分流' : '已关闭跨产线自动分流'
            );
          }}
        />
        <SwitchRow
          label="显示备货风险区间"
          tip="开启后预测同步输出 P10 保守下界与 P90 防缺货上界，辅助制定安全库存与旺季备货上限。"
          checked={quantileBand}
          disabled={!canEdit || busyKey === 'quant'}
          onChange={(next) => {
            setQuantileBand(next);
            void runToggle(
              'quant',
              async () => {
                await apiPut('/demand/orchestration/operators/dop_quantile_risk', { is_enabled: next });
              },
              next ? '已开启备货风险区间计算' : '已关闭备货风险区间计算'
            );
          }}
        />
        <SwitchRow
          label="自动还原历史断货少卖"
          tip="开启后预测训练前自动识别历史缺货期并还原真实需求，防止断货记录压低未来畅销品预测。"
          checked={stockoutRestore}
          disabled={!canEdit || busyKey === 'so'}
          onChange={(next) => {
            setStockoutRestore(next);
            void runToggle(
              'so',
              async () => {
                await apiPut('/demand/orchestration/operators/dop_stockout_uncensor', { is_enabled: next });
              },
              next ? '已开启历史断货需求还原' : '已关闭历史断货需求还原'
            );
          }}
        />
      </div>

      {/* 异常提醒门槛配置：用户只在设置里定好“什么算异常”，超标才触发右上角消息通知 */}
      <div
        style={{
          marginTop: 14,
          paddingTop: 14,
          borderTop: '1px solid var(--line-soft)',
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
          <div style={{ fontSize: 13, fontWeight: 700, color: 'var(--ink)', display: 'inline-flex', alignItems: 'center' }}>
            异常消息提醒门槛
            <InfoTip text="高于此处设定的异常会在顶部「通知」铃铛提醒；低于门槛的常规变动由系统后台静默完成，不打扰日常操作。" />
          </div>
          <button
            className="btn btn-sm btn-primary"
            disabled={!canEdit || busyKey === 'alert_rules'}
            onClick={() =>
              void runToggle(
                'alert_rules',
                async () => {
                  await apiPut('/config/alert-rules', alertRules);
                },
                '异常提醒门槛已保存，通知中心已按新标准刷新'
              )
            }
          >
            {busyKey === 'alert_rules' ? '保存中…' : '保存提醒门槛'}
          </button>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, minmax(0, 1fr))', gap: 10 }}>
          <label
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
              padding: '8px 10px',
              background: '#fff',
              border: '1px solid var(--line-soft)',
              borderRadius: 10,
              fontSize: 12,
              color: 'var(--muted)',
            }}
          >
            <span>产线超载警戒 (%)</span>
            <input
              type="number"
              min={60}
              max={150}
              className="text-input"
              style={{ height: 30, padding: '2px 8px' }}
              value={alertRules.load_warn_pct}
              disabled={!canEdit}
              onChange={(e) => setAlertRules((r) => ({ ...r, load_warn_pct: Number(e.target.value) || 95 }))}
            />
          </label>
          <label
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
              padding: '8px 10px',
              background: '#fff',
              border: '1px solid var(--line-soft)',
              borderRadius: 10,
              fontSize: 12,
              color: 'var(--muted)',
            }}
          >
            <span>库存安全天数 (天)</span>
            <input
              type="number"
              min={1}
              max={60}
              className="text-input"
              style={{ height: 30, padding: '2px 8px' }}
              value={alertRules.inventory_min_days}
              disabled={!canEdit}
              onChange={(e) => setAlertRules((r) => ({ ...r, inventory_min_days: Number(e.target.value) || 7 }))}
            />
          </label>
          <label
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
              padding: '8px 10px',
              background: '#fff',
              border: '1px solid var(--line-soft)',
              borderRadius: 10,
              fontSize: 12,
              color: 'var(--muted)',
            }}
          >
            <span>预测波动阈值 (%)</span>
            <input
              type="number"
              min={5}
              max={80}
              className="text-input"
              style={{ height: 30, padding: '2px 8px' }}
              value={alertRules.forecast_drift_pct}
              disabled={!canEdit}
              onChange={(e) => setAlertRules((r) => ({ ...r, forecast_drift_pct: Number(e.target.value) || 15 }))}
            />
          </label>
          <SwitchRow
            label="缺料即时提醒"
            tip="关键物料出现齐套缺口时在顶部消息中心提醒。"
            checked={alertRules.notify_material_shortage}
            disabled={!canEdit}
            onChange={(next) => setAlertRules((r) => ({ ...r, notify_material_shortage: next }))}
          />
          <SwitchRow
            label="数据异常提醒"
            tip="后台检测到待确认的数据异常或销售事件时发出提醒。"
            checked={alertRules.notify_data_anomaly}
            disabled={!canEdit}
            onChange={(next) => setAlertRules((r) => ({ ...r, notify_data_anomaly: next }))}
          />
        </div>
      </div>
    </div>
  );
}
