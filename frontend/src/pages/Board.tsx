import { useEffect, useState } from 'react';
import { Alert, Box, Button, Chip, Paper, Stack, Typography } from '@mui/material';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  BoardExplanationDrawer,
  BoardRangeChart,
  buildDrawerContent,
  useBoardData,
  type BoardAnomaly,
  type ExplainKind,
} from '../components/board';

interface DrawerState {
  kind: ExplainKind;
  anomaly?: BoardAnomaly;
}

export default function Board() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const search = params.toString();
  const asOf = params.get('as_of') ?? '';
  // 统一上下文的键是 as_of；看板取数钩子用 at 作为详情接口的知识时间，这里做别名映射。
  // 带 run_id 的深链因此始终走真实 detail，preview 只在自检参数下生效。
  useEffect(() => {
    if (!asOf) return;
    const current = new URLSearchParams(search);
    if (current.has('at')) return;
    current.set('at', asOf);
    navigate(`/board?${current.toString()}`, { replace: true });
  }, [asOf, navigate, search]);

  const { data, loading, error } = useBoardData();
  const [drawer, setDrawer] = useState<DrawerState | null>(null);
  const show = (kind: ExplainKind, anomaly?: BoardAnomaly) => setDrawer({ kind, anomaly });
  const content = data && drawer ? buildDrawerContent(drawer.kind, data, drawer.anomaly) : null;

  if (loading) return <Typography sx={{ mt: 4 }}>正在读取预测结果…</Typography>;
  if (error) return <Alert severity="error" sx={{ mt: 4 }}>{error}</Alert>;
  if (!data) {
    return (
      <Paper variant="outlined" sx={{ p: 3, mt: 4 }}>
        <Typography variant="h6">当前还没有可展示的预测结果。</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          请先在预测工作台生成一次预测，再从链接进入这里。本页只读，不会自己算数。
        </Typography>
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
          想先看界面样式：地址后加 ?preview=a（有数）或 ?preview=c（算不出）。
        </Typography>
      </Paper>
    );
  }

  return (
    <Box sx={{ maxWidth: 1080, mx: 'auto', mt: 3 }}>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>老板看板</Typography>
        {data.isPreview && <Chip size="small" label="界面预览 · 非真实结果" color="warning" />}
        {data.simulated && !data.isPreview && <Chip size="small" label="模拟数据" color="warning" variant="outlined" />}
      </Stack>

      {/* ① 总量：当前范围的 P50，带单位、范围与覆盖率 */}
      <Paper variant="outlined" sx={{ p: 2.5, mb: 2 }}>
        <Typography variant="subtitle2" color="text.secondary">① 当前范围预计总量</Typography>
        <Stack direction="row" spacing={1} alignItems="baseline" useFlexGap flexWrap="wrap" sx={{ mt: 0.5 }}>
          <Typography
            variant="h3"
            onClick={() => show('number')}
            sx={{ cursor: 'pointer', fontWeight: 700, color: data.referenceTier ? 'warning.dark' : 'primary.main' }}
          >
            {data.mainValue === null
              ? '算不出'
              : data.referenceTier
                ? `参考值 ${Math.round(data.mainValue)}`
                : Math.round(data.mainValue)}
          </Typography>
          {data.mainValue !== null && <Typography variant="h6">{data.unit}</Typography>}
          {data.referenceTier && <Chip size="small" color="warning" label="证据不足" />}
        </Stack>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
          {data.scopeText} · {data.coverageText}（点数字看说明）
        </Typography>
        {data.referenceTier && (
          <Box sx={{ mt: 1, p: 1, bgcolor: 'warning.light', borderRadius: 1 }}>
            <Typography variant="body2" color="warning.dark" sx={{ fontWeight: 700 }}>
              可信度说明：{data.referenceReason || '历史或样本不足，此数为参考，不作统计承诺。'}
            </Typography>
            <Typography variant="body2" color="warning.dark" sx={{ mt: 0.5 }}>
              升级条件：{data.referenceUpgradeCondition || '攒够门槛后自动升为正式区间'}
            </Typography>
          </Box>
        )}
      </Paper>

      {/* ② 与上期对比：无基准明说，不编 0% */}
      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <Typography variant="subtitle2" onClick={() => show('compare')} sx={{ fontWeight: 700, cursor: 'pointer' }}>② 与上期对比</Typography>
        <Typography variant="h5" onClick={() => show('compare')} sx={{ cursor: 'pointer', mt: 0.5 }}>{data.compareText}</Typography>
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5 }}>
          {data.baselineDate ? `对比基准：最近一条历史观测（${data.baselineDate}）` : '无可比基准，不编造变化'}
        </Typography>
      </Paper>

      {/* ③ 风险清单：数量 + 前几条 */}
      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <Typography variant="subtitle2" onClick={() => show('risk')} sx={{ fontWeight: 700, cursor: 'pointer' }}>③ 风险清单</Typography>
        <Typography variant="h6" onClick={() => show('risk')} sx={{ cursor: 'pointer', mt: 0.5 }}>
          {data.riskCount === 0
            ? '当前范围无风险项'
            : data.referenceTier
              ? `${data.riskCount} 个参考值待升级`
              : `${data.riskCount} 个预测对象证据不足`}
        </Typography>
        {data.riskItems.slice(0, 3).map((item) => (
          <Typography key={item.id} variant="body2" onClick={() => show('risk', item)} sx={{ cursor: 'pointer', py: 0.3, '&:hover': { color: 'primary.main' } }}>
            · {item.text}（点开看详情）
          </Typography>
        ))}
      </Paper>

      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <BoardRangeChart data={data} onExplain={() => show('range')} />
      </Paper>

      <Stack direction="row" spacing={2} sx={{ mb: 2 }}>
        <Button size="small" onClick={() => show('explain')}>整体解释</Button>
        <Button size="small" onClick={() => show('value')}>价值说明</Button>
      </Stack>

      <BoardExplanationDrawer
        open={!!content}
        title={content?.title ?? ''}
        lines={content?.lines ?? []}
        table={content?.table}
        action={content?.action}
        onClose={() => setDrawer(null)}
      />
    </Box>
  );
}
