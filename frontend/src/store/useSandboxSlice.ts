import { useCallback, useEffect, useRef, useState } from 'react';
import { apiDelete, apiPost, apiPut, apiUpload } from '../api/client';
import {
  EMPTY_SANDBOX,
  EMPTY_SIM,
  type BasketItemInput,
  type BasketItemPatch,
  type SandboxAlertResolution,
  type SandboxCommitReceipt,
  type SandboxPayload,
  type SandboxState,
  type SimState,
  type ToastItem,
} from './appTypes';

interface UseSandboxSliceDeps {
  factory: string;
  actorName: string;
  pushToast: (kind: ToastItem['kind'], text: string) => void;
  refreshAll: () => void;
  setSimState: React.Dispatch<React.SetStateAction<SimState>>;
}

export function useSandboxSlice({
  factory,
  actorName,
  pushToast,
  refreshAll,
  setSimState,
}: UseSandboxSliceDeps) {
  const [sandbox, setSandbox] = useState<SandboxState>(EMPTY_SANDBOX);
  const sandboxSidRef = useRef<string>('');

  useEffect(() => {
    if (sandbox.sessionId) sandboxSidRef.current = sandbox.sessionId;
    else if (!sandbox.active) sandboxSidRef.current = '';
  }, [sandbox.sessionId, sandbox.active]);

  const setSandboxComposerOpen = useCallback((open: boolean) => {
    setSandbox((prev) => ({ ...prev, composerOpen: open }));
  }, []);

  const dismissCommitReceipt = useCallback(() => {
    setSandbox((prev) => ({ ...prev, lastCommitReceipt: null }));
  }, []);

  const startSandbox = useCallback(async (openComposer = true): Promise<SandboxPayload | null> => {
    setSimState(EMPTY_SIM);
    setSandbox((prev) => ({ ...prev, active: true, running: true, composerOpen: openComposer }));
    try {
      const res = await apiPost<SandboxPayload>('/sandbox/start', {
        factory,
        actor: actorName,
      });
      sandboxSidRef.current = res.session_id;
      setSandbox((prev) => ({
        active: true,
        sessionId: res.session_id,
        running: false,
        composerOpen: openComposer,
        data: res,
        lastCommitReceipt: prev.lastCommitReceipt,
      }));
      pushToast('info', '已开启多因子推演沙箱：可在事件篮子手动添加消息，或从天气/行业雷达一键带入，试算不影响正式计划');
      return res;
    } catch (err) {
      sandboxSidRef.current = '';
      setSandbox(EMPTY_SANDBOX);
      pushToast('err', err instanceof Error ? err.message : '开启模拟推演沙箱失败');
      return null;
    }
  }, [factory, actorName, pushToast, setSimState]);

  const startEventSandbox = useCallback(
    async (eventText: string, params?: Record<string, unknown>): Promise<SandboxPayload | null> => {
      const trimmed = (eventText || '').trim();
      if (!trimmed && !params) return null;
      setSimState(EMPTY_SIM);
      setSandbox((prev) => ({ ...prev, active: true, running: true }));
      try {
        const res = await apiPost<SandboxPayload>('/sandbox/event', {
          event_text: trimmed,
          ...(params ? { params } : {}),
          factory,
          actor: actorName,
        });
        sandboxSidRef.current = res.session_id;
        setSandbox((prev) => ({
          active: true,
          sessionId: res.session_id,
          running: false,
          composerOpen: false,
          data: res,
          lastCommitReceipt: prev.lastCommitReceipt,
        }));
        const candCount = res.candidates?.length ?? 0;
        pushToast('ok', `确定性 APS 沙箱已针对突发事件演算完成 ${candCount} 套可执行工单候选方案，可并排对比并自由微调`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '突发事件沙箱推演失败');
        return null;
      }
    },
    [factory, actorName, pushToast, setSimState],
  );

  const selectSandboxCandidate = useCallback(
    async (candidateId: string): Promise<SandboxPayload | null> => {
      if (!sandbox.sessionId) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<SandboxPayload>(`/sandbox/${sandbox.sessionId}/select-candidate`, {
          candidate_id: candidateId,
          actor: actorName,
        });
        setSandbox((prev) => ({ ...prev, active: true, sessionId: res.session_id, running: false, data: res }));
        const activeTitle = res.candidates?.find((c) => c.candidate_id === candidateId)?.title || candidateId;
        pushToast('ok', `已切换至「${activeTitle}」，甘特图与工单清单已同步刷新，可继续精细微调`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '切换候选方案失败');
        return null;
      }
    },
    [sandbox.sessionId, actorName, pushToast],
  );

  const runSandboxOp = useCallback(
    async (opType: string, payload: Record<string, unknown>): Promise<SandboxPayload | null> => {
      let sid = sandbox.sessionId;
      if (!sid) {
        const started = await startSandbox(false);
        if (!started) return null;
        sid = started.session_id;
      }
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<SandboxPayload>(`/sandbox/${sid}/op`, {
          op_type: opType,
          payload,
          actor: actorName,
        });
        setSandbox((prev) => ({ ...prev, active: true, sessionId: res.session_id, running: false, data: res }));
        const alerts = res.conflict_alerts ?? [];
        if (alerts.some((a) => a.level === 'error')) {
          pushToast('warn', `⚠ 排程引擎检测到真实冲突：${alerts[0].message}`);
        }
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '沙箱操作执行失败');
        return null;
      }
    },
    [sandbox.sessionId, startSandbox, actorName, pushToast],
  );

  const undoSandboxOp = useCallback(async (): Promise<SandboxPayload | null> => {
    if (!sandbox.sessionId) return null;
    setSandbox((prev) => ({ ...prev, running: true }));
    try {
      const res = await apiPost<SandboxPayload>(`/sandbox/${sandbox.sessionId}/undo`, {});
      setSandbox((prev) => ({ ...prev, active: true, sessionId: res.session_id, running: false, data: res }));
      pushToast('ok', '已撤销沙箱内上一步操作并重新求解');
      return res;
    } catch (err) {
      setSandbox((prev) => ({ ...prev, running: false }));
      pushToast('warn', err instanceof Error ? err.message : '沙箱撤销失败');
      return null;
    }
  }, [sandbox.sessionId, pushToast]);

  const commitSandbox = useCallback(
    async (note?: string): Promise<boolean> => {
      if (!sandbox.sessionId) return false;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<{
          applied_ops_count: number;
          rollback_snapshot_id: string;
          change_request_id?: string;
          alert_resolution?: SandboxAlertResolution | null;
        }>(`/sandbox/${sandbox.sessionId}/commit`, {
          actor: actorName,
          note: note || '',
        });
        const receipt: SandboxCommitReceipt = {
          applied_ops_count: res.applied_ops_count,
          rollback_snapshot_id: res.rollback_snapshot_id,
          change_request_id: res.change_request_id,
          note: note || '',
          committed_at: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
          alert_resolution: res.alert_resolution ?? null,
        };
        setSandbox({ ...EMPTY_SANDBOX, lastCommitReceipt: receipt });
        sandboxSidRef.current = '';
        setSimState(EMPTY_SIM);
        refreshAll();
        if (res.alert_resolution?.receipt_text) {
          pushToast(
            'ok',
            `控制塔红灯已熄灭 · 量化回执：${res.alert_resolution.receipt_text}${res.change_request_id ? `（变更单 ${res.change_request_id}）` : ''}`,
          );
        } else {
          pushToast(
            'ok',
            `已转正下发车间：${res.applied_ops_count} 项调整生效${res.change_request_id ? ` · 变更单 ${res.change_request_id}` : ''}（支持一键回滚）`,
          );
        }
        return true;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '覆盖正式版失败');
        return false;
      }
    },
    [sandbox.sessionId, actorName, refreshAll, pushToast, setSimState],
  );

  const rollbackLastCommit = useCallback(async (): Promise<boolean> => {
    const snapId = sandbox.lastCommitReceipt?.rollback_snapshot_id;
    if (!snapId) return false;
    try {
      await apiPost(`/ops/snapshots/${snapId}/rollback`, { actor: actorName });
      setSandbox((prev) => ({ ...prev, lastCommitReceipt: null }));
      refreshAll();
      pushToast('ok', `已一键回滚至发布前快照 ${snapId}，正式工单与排程已完整还原`);
      return true;
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : '版本快照回滚失败');
      return false;
    }
  }, [sandbox.lastCommitReceipt, actorName, refreshAll, pushToast]);

  const discardSandbox = useCallback(async () => {
    const sid = sandboxSidRef.current || sandbox.sessionId;
    sandboxSidRef.current = '';
    setSandbox((prev) => ({ ...EMPTY_SANDBOX, lastCommitReceipt: prev.lastCommitReceipt }));
    setSimState(EMPTY_SIM);
    if (sid) {
      try {
        await apiDelete(`/sandbox/${sid}`);
      } catch {
        // ignore cleanup error
      }
    }
    refreshAll();
    pushToast('info', '已放弃本次多因子推演，正式预测与排产计划保持原样');
  }, [sandbox.sessionId, refreshAll, pushToast, setSimState]);

  // ---------------- v12 多因子事件篮子 ----------------
  const mergeLightSandbox = useCallback((light: SandboxPayload, prevData: SandboxPayload | null): SandboxPayload => {
    if (!prevData) return light;
    return {
      ...prevData,
      ...light,
      comparison: prevData.comparison,
      aps_overview: prevData.aps_overview,
      demand_board: prevData.demand_board,
      wo_diff: prevData.wo_diff,
      conflict_alerts: prevData.conflict_alerts,
      candidates: prevData.candidates,
      active_candidate_id: prevData.active_candidate_id,
      storage_mode: prevData.storage_mode,
      lightweight: false,
    };
  }, []);

  const ensureBasketSession = useCallback(async (): Promise<string | null> => {
    if (sandboxSidRef.current) return sandboxSidRef.current;
    setSimState(EMPTY_SIM);
    setSandbox((prev) => ({ ...prev, active: true, running: true, composerOpen: true }));
    try {
      const res = await apiPost<SandboxPayload>('/sandbox/start', {
        factory,
        actor: actorName,
      });
      sandboxSidRef.current = res.session_id;
      setSandbox((prev) => ({
        active: true,
        sessionId: res.session_id,
        running: false,
        composerOpen: true,
        data: res,
        lastCommitReceipt: prev.lastCommitReceipt,
      }));
      return res.session_id;
    } catch (err) {
      setSandbox((prev) => ({ ...prev, active: false, running: false, data: null, sessionId: '' }));
      pushToast('err', err instanceof Error ? err.message : '开启推演沙箱失败');
      return null;
    }
  }, [factory, actorName, pushToast, setSimState]);

  const applyBasketLightResponse = useCallback(
    (res: SandboxPayload, fallbackSid: string) => {
      setSandbox((prev) => ({
        ...prev,
        active: true,
        sessionId: res.session_id || fallbackSid,
        running: false,
        composerOpen: true,
        data: mergeLightSandbox(res, prev.data),
      }));
    },
    [mergeLightSandbox],
  );

  const addBasketItem = useCallback(
    async (payload: BasketItemInput): Promise<SandboxPayload | null> => {
      const sid = await ensureBasketSession();
      if (!sid) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<SandboxPayload>(`/sandbox/${sid}/basket/items`, {
          ...payload,
          source_type: payload.source_type || 'manual',
          actor: actorName,
        });
        applyBasketLightResponse(res, sid);
        const items = res.basket || [];
        const item = items.length ? items[items.length - 1] : null;
        pushToast('ok', `已加入事件篮子${item?.parsed?.factor_label ? `：识别为「${item.parsed.factor_label}」` : ''}`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '加入事件篮子失败');
        return null;
      }
    },
    [ensureBasketSession, applyBasketLightResponse, actorName, pushToast],
  );


  const uploadBasketFile = useCallback(
    async (file: File, hintText = ''): Promise<SandboxPayload | null> => {
      const sid = await ensureBasketSession();
      if (!sid) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const extra: Record<string, string> = hintText.trim() ? { hint_text: hintText.trim() } : {};
        const res = await apiUpload<SandboxPayload>(`/sandbox/${sid}/basket/upload`, file, extra);
        applyBasketLightResponse(res, sid);
        const items = res.basket || [];
        const item = items.length ? items[items.length - 1] : null;
        pushToast('ok', `已识别附件《${file.name}》并加入篮子${item?.parsed?.factor_label ? `（${item.parsed.factor_label}）` : ''}`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '附件解析入篮失败');
        return null;
      }
    },
    [ensureBasketSession, applyBasketLightResponse, pushToast],
  );

  const importBasketItems = useCallback(
    async (items: BasketItemInput[], openWorkspace = true): Promise<SandboxPayload | null> => {
      if (!items.length) {
        pushToast('warn', '请先勾选要带入的信号');
        return null;
      }
      const sid = await ensureBasketSession();
      if (!sid) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<SandboxPayload>(`/sandbox/${sid}/basket/import`, {
          items,
          actor: actorName,
        });
        applyBasketLightResponse(res, sid);
        if (!openWorkspace) setSandbox((prev) => ({ ...prev, composerOpen: false }));
        const addedCount = res.added_ids?.length ?? items.length;
        pushToast('ok', `已带入 ${addedCount} 条信号到事件篮子，请核对原文与解析标签后点击「开始综合推演」`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '带入事件篮子失败');
        return null;
      }
    },
    [ensureBasketSession, applyBasketLightResponse, actorName, pushToast],
  );

  const updateBasketItem = useCallback(
    async (itemId: string, patch: BasketItemPatch): Promise<SandboxPayload | null> => {
      const sid = sandboxSidRef.current || sandbox.sessionId;
      if (!sid) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPut<SandboxPayload>(`/sandbox/${sid}/basket/items/${itemId}`, {
          ...patch,
          actor: actorName,
        });
        applyBasketLightResponse(res, sid);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '更新事件篮子失败');
        return null;
      }
    },
    [sandbox.sessionId, applyBasketLightResponse, actorName, pushToast],
  );

  const removeBasketItem = useCallback(
    async (itemId: string): Promise<SandboxPayload | null> => {
      const sid = sandboxSidRef.current || sandbox.sessionId;
      if (!sid) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiDelete<SandboxPayload>(`/sandbox/${sid}/basket/items/${itemId}`);
        applyBasketLightResponse(res, sid);
        pushToast('info', `已从事件篮子移除 ${itemId}`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '移除事件失败');
        return null;
      }
    },
    [sandbox.sessionId, applyBasketLightResponse, actorName, pushToast],
  );

  const clearBasket = useCallback(async (): Promise<SandboxPayload | null> => {
    const sid = sandboxSidRef.current || sandbox.sessionId;
    if (!sid) return null;
    setSandbox((prev) => ({ ...prev, running: true }));
    try {
      const res = await apiDelete<SandboxPayload>(`/sandbox/${sid}/basket`);
      applyBasketLightResponse(res, sid);
      pushToast('info', '事件篮子已清空，正式计划未受影响');
      return res;
    } catch (err) {
      setSandbox((prev) => ({ ...prev, running: false }));
      pushToast('err', err instanceof Error ? err.message : '清空事件篮子失败');
      return null;
    }
  }, [sandbox.sessionId, applyBasketLightResponse, actorName, pushToast]);

  const evaluateBasket = useCallback(async (): Promise<SandboxPayload | null> => {
    const sid = sandboxSidRef.current || sandbox.sessionId;
    const rawBasket = sandbox.data?.basket ?? (sandbox.data?.event_meta as { basket?: Array<{ enabled?: boolean }> } | undefined)?.basket;
    const enabledCount = Array.isArray(rawBasket) ? rawBasket.filter((it) => it.enabled !== false).length : 0;
    if (!sid || enabledCount === 0) {
      pushToast('warn', '请先添加并启用至少一条事件后再开始综合推演');
      return null;
    }
    setSandbox((prev) => ({ ...prev, running: true }));
    try {
      const res = await apiPost<SandboxPayload>(`/sandbox/${sid}/basket/evaluate`, {
        actor: actorName,
      });
      setSandbox((prev) => ({
        ...prev,
        active: true,
        sessionId: res.session_id || sid,
        running: false,
        composerOpen: true,
        data: res,
      }));
      pushToast('ok', `综合推演完成：${res.evaluation_summary || `已叠加 ${res.attribution?.length || 0} 条因子`}（试算结果，尚未影响正式计划）`);
      return res;
    } catch (err) {
      setSandbox((prev) => ({ ...prev, running: false }));
      pushToast('err', err instanceof Error ? err.message : '综合推演失败，请检查事件篮子中的因子');
      return null;
    }
  }, [sandbox.sessionId, sandbox.data, actorName, pushToast]);

  return {
    sandbox,
    setSandbox,
    startSandbox,
    startEventSandbox,
    selectSandboxCandidate,
    setSandboxComposerOpen,
    runSandboxOp,
    undoSandboxOp,
    commitSandbox,
    rollbackLastCommit,
    dismissCommitReceipt,
    discardSandbox,
    addBasketItem,
    uploadBasketFile,
    importBasketItems,
    updateBasketItem,
    removeBasketItem,
    clearBasket,
    evaluateBasket,
  };
}
