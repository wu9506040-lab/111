import { useCallback } from 'react';
import { apiPost, apiPostForm } from '../api/client';
import {
  EMPTY_SIM,
  type SandboxPayload,
  type SandboxState,
  type SimApsOverride,
  type SimParams,
  type SimResult,
  type SimState,
  type SimStrategies,
  type ToastItem,
} from './appTypes';

interface UseGlobalSimSliceDeps {
  simState: SimState;
  setSimState: React.Dispatch<React.SetStateAction<SimState>>;
  sandboxActive: boolean;
  setSandbox: React.Dispatch<React.SetStateAction<SandboxState>>;
  startSandbox: (openComposer?: boolean) => Promise<SandboxPayload | null>;
  factory: string;
  actorName: string;
  pushToast: (kind: ToastItem['kind'], text: string) => void;
  refreshAll: () => void;
}

export function useGlobalSimSlice({
  simState,
  setSimState,
  sandboxActive,
  setSandbox,
  startSandbox,
  factory,
  actorName,
  pushToast,
  refreshAll,
}: UseGlobalSimSliceDeps) {
  const openGlobalSim = useCallback(() => {
    if (sandboxActive) {
      setSandbox((prev) => ({ ...prev, composerOpen: true }));
    } else {
      void startSandbox(true);
    }
  }, [sandboxActive, setSandbox, startSandbox]);

  const exitGlobalSim = useCallback(() => {
    setSimState({ ...EMPTY_SIM });
  }, [setSimState]);

  const resetGlobalSim = useCallback(() => {
    setSimState((prev) => ({ ...EMPTY_SIM, active: prev.active, composerOpen: true }));
  }, [setSimState]);

  const setSimAffected = useCallback((next: { demand: boolean; inventory: boolean; aps: boolean }) => {
    setSimState((prev) => ({ ...prev, affected: next }));
  }, [setSimState]);

  const setApsDraftEdited = useCallback((draft: Record<string, unknown> | null) => {
    setSimState((prev) => ({
      ...prev,
      apsDraftEdited: draft,
      affected: draft ? { ...prev.affected, aps: true } : prev.affected,
    }));
  }, [setSimState]);

  const runGlobalSimEvent = useCallback(
    async (text: string, files?: File[]): Promise<SimResult | null> => {
      const trimmed = (text || '').trim();
      if (!trimmed && !(files && files.length)) return null;
      setSimState((prev) => ({ ...prev, running: true, active: true }));
      try {
        const res = await apiPostForm<SimResult>('/sim/parse-and-run', { text: trimmed, factory, actor: actorName }, files);
        if (res.needs_clarification) {
          setSimState((prev) => ({
            ...prev,
            running: false,
            composerOpen: true,
            result: res,
          }));
          pushToast('warn', res.clarification_message || '请描述具体的产销推演事件');
          return res;
        }
        setSimState((prev) => ({
          ...prev,
          running: false,
          composerOpen: false,
          result: res,
          events: [...prev.events, trimmed].filter(Boolean).slice(-6),
          affected: {
            demand: Boolean(res.demand_draft),
            inventory: Boolean(res.inventory_draft),
            aps: Boolean(res.aps_draft),
          },
          apsDraftEdited: res.aps_draft,
          apsOverrides: [],
        }));
        return res;
      } catch (err) {
        setSimState((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '模拟推演失败');
        return null;
      }
    },
    [factory, actorName, pushToast, setSimState],
  );

  const recomputeGlobalSim = useCallback(
    async (
      params: SimParams,
      strategies: SimStrategies,
      apsOverrides?: SimApsOverride[],
    ): Promise<SimResult | null> => {
      const nextOverrides = apsOverrides ?? simState.apsOverrides;
      setSimState((prev) => ({ ...prev, running: true, active: true }));
      try {
        const res = await apiPost<SimResult>('/sim/recompute', {
          params,
          strategies,
          aps_overrides: nextOverrides,
          factory,
          actor: actorName,
          parsed_by: 'manual-recompute',
        });
        setSimState((prev) => ({
          ...prev,
          running: false,
          result: res,
          affected: {
            demand: Boolean(res.demand_draft),
            inventory: Boolean(res.inventory_draft),
            aps: Boolean(res.aps_draft),
          },
          apsDraftEdited: res.aps_draft,
          apsOverrides: nextOverrides,
        }));
        return res;
      } catch (err) {
        setSimState((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '按调整重算失败');
        return null;
      }
    },
    [factory, actorName, pushToast, simState.apsOverrides, setSimState],
  );

  const applySimApsOverride = useCallback(
    async (override: SimApsOverride): Promise<SimResult | null> => {
      const curParams = simState.result?.parsed_params;
      if (!curParams) return null;
      const curStrat: SimStrategies = simState.result?.strategies ?? {
        enable_transfer: false,
        transfer_qty: 0,
        use_alternate_material: false,
        overtime_hours: 0,
      };
      const nextOverrides = [
        ...simState.apsOverrides.filter((o) => o.mo_id !== override.mo_id),
        override,
      ];
      return recomputeGlobalSim(curParams, curStrat, nextOverrides);
    },
    [simState.result, simState.apsOverrides, recomputeGlobalSim],
  );

  const updateSimStrategies = useCallback(
    async (patch: Partial<SimStrategies>): Promise<SimResult | null> => {
      const curParams = simState.result?.parsed_params;
      if (!curParams) return null;
      const curStrat: SimStrategies = simState.result?.strategies ?? {
        enable_transfer: false,
        transfer_qty: 0,
        use_alternate_material: false,
        overtime_hours: 0,
      };
      const nextStrat: SimStrategies = { ...curStrat, ...patch };
      return recomputeGlobalSim(curParams, nextStrat, simState.apsOverrides);
    },
    [simState.result, simState.apsOverrides, recomputeGlobalSim],
  );

  const publishGlobalSim = useCallback(
    async (opts?: {
      demandVersionName?: string;
      apsVersionName?: string;
      note?: string;
      selectedChangeIds?: string[];
    }) => {
      const res = simState.result;
      const hasApsDraft = Boolean(simState.apsDraftEdited);
      if ((!res || res.needs_clarification) && !hasApsDraft) {
        pushToast('warn', '还没有可发布的推演结果或排产草稿');
        return;
      }
      const stamp = new Date();
      const ymd = `${stamp.getFullYear()}${String(stamp.getMonth() + 1).padStart(2, '0')}${String(stamp.getDate()).padStart(2, '0')}`;
      const demandName = opts?.demandVersionName || `FC-${ymd}-即时预测`;
      const apsName = opts?.apsVersionName || `APS-${ymd}-重排版`;
      const scopeText = [
        simState.affected.demand ? '需求预测' : '',
        simState.affected.inventory ? '库存健康' : '',
        simState.affected.aps ? '智能排产' : '',
      ]
        .filter(Boolean)
        .join(' / ');
      try {
        await apiPost('/sim/publish', {
          publish_demand: Boolean(simState.affected.demand && res?.demand_draft),
          demand_version_name: demandName,
          publish_aps: Boolean(simState.affected.aps && (simState.apsDraftEdited || res?.aps_draft)),
          aps_version_name: apsName,
          note: opts?.note || res?.summary || '排产甘特手工拖拽调整发布',
          demand_draft: res?.demand_draft ?? null,
          aps_draft: simState.apsDraftEdited || res?.aps_draft || null,
          maint_blocks: res?.maint_blocks ?? [],
          selected_change_ids: opts?.selectedChangeIds ?? (res?.change_items || []).filter((c) => c.selected).map((c) => c.id),
          strategies: res?.strategies ?? null,
          actor: actorName,
        });
        let crNo = '';
        try {
          const cr = await apiPost<{ cr_no: string; status: string }>('/governance/change-requests', {
            scenario: res?.summary || '排产甘特手工拖拽调整',
            scope: scopeText || '智能排产',
            kpi_preview: res
              ? {
                  forecast_sum: res.diff.new_forecast_sum,
                  otd: res.diff.new_otd,
                  late_count: res.diff.new_late_count,
                }
              : {},
            actor: actorName,
            note: opts?.note || res?.scope_rule || '',
          });
          crNo = cr.cr_no;
        } catch (crErr) {
          pushToast('warn', `已发布，但统一变更单签发失败：${crErr instanceof Error ? crErr.message : '未知错误'}`);
        }
        setSimState((prev) => ({
          ...prev,
          active: false,
          composerOpen: false,
          apsOverrides: [],
          apsDraftEdited: null,
          result: null,
          publishedVersion: simState.affected.aps ? apsName : demandName,
          publishedCr: crNo,
        }));
        pushToast('ok', `已发布生效：${simState.affected.aps ? apsName : demandName}${crNo ? ` · 统一变更单 ${crNo}` : ''}`);
        refreshAll();
      } catch (err) {
        pushToast('err', err instanceof Error ? err.message : '发布失败');
      }
    },
    [simState.result, simState.affected, simState.apsDraftEdited, actorName, pushToast, refreshAll, setSimState],
  );

  return {
    openGlobalSim,
    exitGlobalSim,
    resetGlobalSim,
    runGlobalSimEvent,
    recomputeGlobalSim,
    applySimApsOverride,
    updateSimStrategies,
    setSimAffected,
    setApsDraftEdited,
    publishGlobalSim,
  };
}
