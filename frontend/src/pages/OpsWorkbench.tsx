import { useState } from 'react';
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import { useNavigate } from 'react-router-dom';

/**
 * 实施操作台 /ops：聚合入口，不复制既有页面内容。
 * 主屏 3 块 = 今日待办 + 数据接入与口径状态 + 流水线状态卡。
 * 本页不接实时状态数据，凡未接入处一律明说"待接入"，不写假数字、不写假进度。
 */
export default function OpsWorkbench() {
  const navigate = useNavigate();
  const [dataSourceOpen, setDataSourceOpen] = useState(false);

  interface Todo {
    title: string;
    what: string;
    next: string;
    to: string;
    soon?: boolean;
  }

  const todos: Todo[] = [
    { title: '口径确认', what: '三套实际值口径同屏审定，缺货还原与促销剥离对照确认', next: '数据治理', to: '/data-governance' },
    { title: '因子认领 / 群模板确认', what: '认领共同因子，批量确认群模板依据', next: '数据治理', to: '/data-governance', soon: true },
    { title: '异类 SKU 单独确认', what: '对异类 SKU 逐条确认，不留悬空项', next: '数据治理', to: '/data-governance', soon: true },
    { title: '事件录入与审批', what: '录入事件并做可知时间三查审批', next: '数据治理', to: '/data-governance' },
    { title: 'AI 建议审核', what: '审核 AI 建议，驳回需给理由码', next: '数据治理', to: '/data-governance', soon: true },
    { title: '推送确认', what: '确认口径与结果推送，完成客户侧第二次点击', next: '八步流水线', to: '/pipeline' },
  ];

  return (
    <Box sx={{ maxWidth: 1120, mx: 'auto', mt: 3 }}>
      <Stack direction="row" spacing={1} alignItems="baseline" sx={{ mb: 1 }}>
        <Typography variant="h6" sx={{ fontWeight: 700 }}>实施操作台</Typography>
        <Typography variant="caption" color="text.secondary">
          按"今天要做什么"组织 · 本页只做入口聚合，实时状态请到对应页面查看
        </Typography>
      </Stack>

      {/* 顶部窄条：当前批次与口径状态——无数据就标待接入 */}
      <Paper variant="outlined" sx={{ p: 1.5, mb: 2, bgcolor: 'action.hover' }}>
        <Typography variant="body2" color="text.secondary">
          当前批次与口径状态：<strong>待接入</strong>（实时批次、指纹与口径状态请在数据治理页查看）
          <Button size="small" sx={{ ml: 1 }} onClick={() => navigate('/data-governance')}>去数据治理</Button>
        </Typography>
      </Paper>

      <Box sx={{ display: 'flex', gap: 2, flexDirection: { xs: 'column', md: 'row' } }}>
        {/* 主屏 1 · 今天要做的清单 */}
        <Paper variant="outlined" sx={{ p: 2, flex: 1.4, minWidth: 0 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>① 今天要做的清单</Typography>
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 1 }}>
            按状态排序的待办入口；每条显示"轮到你做什么 + 还差什么 + 下一步"。条数与实时状态本轮未接入，逐条点开到对应页面处理。
          </Typography>
          <Stack spacing={0.5}>
            {todos.map((item) => (
              <Box
                key={item.title}
                sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1, py: 1, borderBottom: '1px solid', borderColor: 'divider' }}
              >
                <Box sx={{ minWidth: 0 }}>
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>{item.title}</Typography>
                  <Typography variant="caption" color="text.secondary" display="block">{item.what}</Typography>
                  <Typography variant="caption" color="text.secondary">
                    还差什么：{item.soon ? '能力建设中' : '待接入'} · 下一步：{item.next}
                  </Typography>
                </Box>
                {item.soon ? (
                  <Tooltip title="即将上线，暂不可用" placement="top">
                    <span>
                      <Button size="small" variant="outlined" disabled sx={{ whiteSpace: 'nowrap' }}>即将上线</Button>
                    </span>
                  </Tooltip>
                ) : (
                  <Button size="small" variant="outlined" onClick={() => navigate(item.to)} sx={{ whiteSpace: 'nowrap' }}>去处理</Button>
                )}
              </Box>
            ))}
          </Stack>
        </Paper>

        {/* 主屏 2 + 3 竖排 */}
        <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2 }}>
          <Paper variant="outlined" sx={{ p: 2 }}>
            <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>② 数据接入与口径状态</Typography>
            <Typography variant="body2" color="text.secondary">
              批次列表与指纹、清洗 12 步状态灯、严格 / 还原 / 全量三栏同屏、覆盖范围与污染标注——整体在数据治理页，本页不复制。
            </Typography>
            <Stack direction="row" spacing={1} sx={{ mt: 1.5, flexWrap: 'wrap', gap: 1 }}>
              <Button size="small" variant="outlined" onClick={() => navigate('/data-governance')}>打开数据治理</Button>
              <Button size="small" onClick={() => setDataSourceOpen(true)}>数据源接入</Button>
            </Stack>
          </Paper>

          <Paper variant="outlined" sx={{ p: 2 }}>
            <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>③ 流水线状态卡</Typography>
            <Typography variant="body2" color="text.secondary">
              每张表走到哪一步、为什么停、还差什么、下一步怎么办——在八步流水线页查看；本页不写假进度。
            </Typography>
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
              客户两次点击：口径确认 → 数据治理；推送确认 → 八步流水线。
            </Typography>
            <Stack direction="row" spacing={1} sx={{ mt: 1.5, flexWrap: 'wrap', gap: 1 }}>
              <Button size="small" variant="outlined" onClick={() => navigate('/data-governance')}>口径确认</Button>
              <Button size="small" variant="outlined" onClick={() => navigate('/pipeline')}>推送确认 / 打开流水线</Button>
            </Stack>
          </Paper>
        </Box>
      </Box>

      {/* 抽屉：数据源接入页（A14）——四类数据源、三项状态字段齐全，未接入处如实标注 */}
      <Dialog open={dataSourceOpen} onClose={() => setDataSourceOpen(false)} fullWidth maxWidth="md">
        <DialogTitle>数据源接入</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            ERP / POS / 促销日历 / 天气的接入状态、更新频率、最后同步时间。本轮为模拟数据阶段，真实接入尚未发生，故三项状态一律标"待接入"，不填假的连接状态与时间。
          </Typography>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>数据源</TableCell>
                <TableCell>接入状态</TableCell>
                <TableCell>更新频率</TableCell>
                <TableCell>最后同步时间</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {['ERP', 'POS', '促销日历', '天气'].map((source) => (
                <TableRow key={source}>
                  <TableCell sx={{ fontWeight: 600 }}>{source}</TableCell>
                  <TableCell>待接入（本轮模拟数据）</TableCell>
                  <TableCell>待接入</TableCell>
                  <TableCell>待接入</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Typography variant="subtitle2" sx={{ fontWeight: 700, mt: 3, mb: 1 }}>五个到位字段的当前情况</Typography>
          <Typography variant="body2" color="text.secondary">
            期初库存水位、补货提前期、服务水平目标、历史缺货、历史积压——五项在补货建议页以模拟字段参与计算，来源标"演示数据"，可到补货建议页查看；真实数据源接入后替换，接口不变。
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => navigate('/replenish')}>查看补货建议中的模拟字段</Button>
          <Button onClick={() => setDataSourceOpen(false)}>关闭</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
