import { useState } from 'react';
import { Alert, Box, Button, Chip, Paper, Stack, Typography } from '@mui/material';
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
  const { data, loading, error } = useBoardData();
  const [drawer, setDrawer] = useState<DrawerState | null>(null);
  const show = (kind: ExplainKind, anomaly?: BoardAnomaly) => setDrawer({ kind, anomaly });
  const content = data && drawer
    ? buildDrawerContent(drawer.kind, data, drawer.anomaly)
    : null;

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
      <Paper variant="outlined" sx={{ p: 2.5, mb: 2 }}>
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>老板看板</Typography>
          {data.isPreview && <Chip size="small" label="界面预览 · 非真实结果" color="warning" />}
        </Stack>
        <Typography
          variant="h6"
          onClick={() => show('number')}
          sx={{ cursor: 'pointer', fontWeight: 600, lineHeight: 1.5 }}
        >
          {data.headline}
        </Typography>
        <Stack direction="row" spacing={2} alignItems="baseline" sx={{ mt: 1.5 }}>
          <Typography
            variant="h3"
            onClick={() => show('number')}
            sx={{ cursor: 'pointer', fontWeight: 700, color: 'primary.main' }}
          >
            {data.mainValue === null ? '算不出' : Math.round(data.mainValue)}
          </Typography>
          {data.mainValue !== null && <Typography variant="h6">{data.unit}</Typography>}
          <Chip size="small" label={data.coverageText} variant="outlined" />
        </Stack>
        <Stack direction="row" spacing={1} sx={{ mt: 1.5 }}>
          <Button size="small" onClick={() => show('explain')}>解释</Button>
          <Button size="small" onClick={() => show('value')}>价值</Button>
          <Typography variant="caption" color="text.secondary" sx={{ alignSelf: 'center' }}>
            点数字看出处
          </Typography>
        </Stack>
      </Paper>

      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <BoardRangeChart data={data} onExplain={() => show('range')} />
      </Paper>

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 0.5 }}>需要留意</Typography>
        {data.anomalies.length === 0 ? (
          <Typography variant="body2" color="text.secondary">当前没有需要特别提示的异常。</Typography>
        ) : data.anomalies.map((item) => (
          <Typography
            key={item.id}
            variant="body2"
            onClick={() => show('anomaly', item)}
            sx={{ cursor: 'pointer', py: 0.4, '&:hover': { color: 'primary.main' } }}
          >
            · {item.text}（点开看建议）
          </Typography>
        ))}
      </Paper>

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
