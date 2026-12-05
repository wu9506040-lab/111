import { useState } from 'react';
import { Alert, Box, Button, Chip, Paper, Stack, Typography } from '@mui/material';
import { useNavigate } from 'react-router-dom';
import {
  BoardExplanationDrawer,
  BoardRangeChart,
  buildDrawerContent,
  useBoardData,
  type BoardDeviation,
  type BoardRisk,
  type ExplainKind,
} from '../components/board';
import KpiCard from '../components/common/KpiCard';

interface DrawerState {
  kind: ExplainKind;
  risk?: BoardRisk;
}

function round(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '算不出';
  return String(Math.round(value * 100) / 100);
}

function deviationText(item: BoardDeviation): string {
  return item.magnitude === null
    ? item.direction
    : `${item.direction} ${Math.abs(item.magnitude).toFixed(1)}%`;
}

export default function Board() {
  const navigate = useNavigate();
  const { data, loading, error } = useBoardData();
  const [drawer, setDrawer] = useState<DrawerState | null>(null);
  const show = (kind: ExplainKind, risk?: BoardRisk) => setDrawer({ kind, risk });
  const content = data && drawer ? buildDrawerContent(drawer.kind, data, drawer.risk) : null;

  if (loading) return <Typography sx={{ mt: 4 }}>正在读取全公司总览…</Typography>;
  if (error) return <Alert severity="error" sx={{ mt: 4 }}>{error}</Alert>;
  if (!data) {
    return (
      <Paper variant="outlined" sx={{ p: 3, mt: 4 }}>
        <Typography variant="h6">当前还没有可汇总的全公司预测结果。</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          请先在预测工作台生成预测，汇总出全公司总量后再进入这里。本页只读，不会自己算数。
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
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>老板总览</Typography>
        {data.isPreview && <Chip size="small" label="界面预览 · 非真实结果" color="warning" />}
        {data.simulated && !data.isPreview && <Chip size="small" label="模拟数据" color="warning" variant="outlined" />}
      </Stack>

      {/* ① 全公司总量卡：大数 + 迷你走势 + 口径与数据截止时间；点卡片看白话说明 */}
      <Box onClick={() => show('total')} sx={{ cursor: 'pointer', mb: 2 }}>
        <KpiCard
          label="全公司总量"
          value={data.rejected ? '算不出' : `${round(data.value)} ${data.unit}`}
          hint={`覆盖 ${data.skuCount} 个商品`}
          delta={data.band ? `可能范围 ${round(data.band[0])}–${round(data.band[1])}` : undefined}
          sparkValues={data.sparkline}
        />
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5, pl: 0.5 }}>
          口径：{data.caliberText} · 数据截止：{data.asOfLabel}（点卡片看这个数怎么来的）
        </Typography>
      </Box>

      {/* ② 预测趋势图：全公司一条历史线 + 一条合成预测带，无单品曲线 */}
      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <Typography variant="subtitle2" onClick={() => show('trend')} sx={{ fontWeight: 700, cursor: 'pointer' }}>
          ② 预测趋势（全公司合计）
        </Typography>
        <BoardRangeChart data={data} onExplain={() => show('trend')} />
      </Paper>

      {/* ③ 风险 SKU 清单：只列 SKU + 一句白话原因 + 严重度 + 到部门看详情 */}
      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <Stack direction="row" spacing={1} alignItems="center">
          <Typography variant="subtitle2" onClick={() => show('risk')} sx={{ fontWeight: 700, cursor: 'pointer' }}>
            ③ 风险商品清单
          </Typography>
          <Chip size="small" label={`${data.risks.length} 条需要留意`} />
        </Stack>
        {data.risks.length === 0 ? (
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            当前没有需要留意的风险项。
          </Typography>
        ) : (
          data.risks.slice(0, 8).map((risk, index) => (
            <Box
              key={`${risk.skuId}-${index}`}
              sx={{ display: 'flex', alignItems: 'center', gap: 1, py: 0.75, borderBottom: '1px solid #eee' }}
            >
              <Box onClick={() => show('risk', risk)} sx={{ cursor: 'pointer', minWidth: 0, flex: 1 }}>
                <Typography variant="body2" sx={{ fontWeight: 700 }}>{risk.skuId}</Typography>
                <Typography variant="body2" color="text.secondary">{risk.reason}</Typography>
              </Box>
              <Chip
                size="small"
                variant="outlined"
                color={risk.severity === '高' ? 'error' : 'warning'}
                label={risk.severity}
              />
              <Button size="small" onClick={() => navigate(risk.link)} sx={{ flexShrink: 0 }}>
                到部门看详情
              </Button>
            </Box>
          ))
        )}
        {data.risks.length > 8 && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
            还有 {data.risks.length - 8} 条，点标题查看。
          </Typography>
        )}
      </Paper>

      {/* ④ 与计划 / 上期的偏差：无基准明说，不填 0、不编造百分比 */}
      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="subtitle2" onClick={() => show('deviation')} sx={{ fontWeight: 700, cursor: 'pointer' }}>
          ④ 与计划 / 上期的偏差
        </Typography>
        <Typography variant="body2" onClick={() => show('deviation')} sx={{ cursor: 'pointer', mt: 1 }}>
          与上一期预测比：{deviationText(data.vsLast)}
        </Typography>
        <Typography variant="body2" onClick={() => show('deviation')} sx={{ cursor: 'pointer', mt: 0.5 }}>
          与计划比：{deviationText(data.vsPlan)}
        </Typography>
      </Paper>

      {/* 解释默认收起：四个入口点开才渲染；关闭即卸载，主屏无残留文字 */}
      {content && (
        <BoardExplanationDrawer
          open={!!drawer}
          title={content.title}
          lines={content.lines}
          table={content.table}
          action={content.action}
          actionHref={content.actionHref}
          onClose={() => setDrawer(null)}
        />
      )}
    </Box>
  );
}
