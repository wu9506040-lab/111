import { Box, Button, Paper, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from '@mui/material';
import { useNavigate } from 'react-router-dom';

/**
 * 计划员工作台 /plan：聚合入口，不复制既有页面内容。
 * 主屏 3 块 = Planning View 数字网格 + 补货建议 + 场景并排。
 * 与算法调试台共享同一份冻结预测：本页做规划动作，证据到算法台查。
 * 无真实数字处标"待接入"，关键措辞（人工确认后生效 / 无真实参数只给方向）在正文出现。
 */
export default function PlanWorkbench() {
  const navigate = useNavigate();

  return (
    <Box sx={{ maxWidth: 1200, mx: 'auto', mt: 3 }}>
      <Stack direction="row" spacing={1} alignItems="baseline" sx={{ mb: 1 }}>
        <Typography variant="h6" sx={{ fontWeight: 700 }}>计划员工作台</Typography>
        <Typography variant="caption" color="text.secondary">
          规划视图 · 与算法调试台共享同一份冻结预测结果：本页做动作，证据到算法台查
        </Typography>
      </Stack>

      <Box sx={{ display: 'flex', gap: 2, flexDirection: { xs: 'column', md: 'row' } }}>
        {/* 主屏 1 · Planning View 数字网格 */}
        <Paper variant="outlined" sx={{ p: 2, flex: 1.3, minWidth: 0 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>① Planning View 数字网格</Typography>
          <Typography variant="body2" color="text.secondary">
            行 = SKU / 客户 / 库位，列 = 周 / 月时间桶，单元格 = 预测 / 计划 / 共识 / 目标；在格子里改数、加批注、看版本差异。
          </Typography>
          <Table size="small" sx={{ mt: 1.5 }}>
            <TableHead>
              <TableRow>
                <TableCell>行 \ 列</TableCell>
                <TableCell>预测</TableCell>
                <TableCell>计划</TableCell>
                <TableCell>共识</TableCell>
                <TableCell>目标</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              <TableRow>
                <TableCell sx={{ fontWeight: 600 }}>SKU（待接入）</TableCell>
                <TableCell>待接入</TableCell>
                <TableCell>待接入</TableCell>
                <TableCell>待接入</TableCell>
                <TableCell>待接入</TableCell>
              </TableRow>
            </TableBody>
          </Table>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
            本轮不写死 SKU 与期限数字，故单元格标"待接入"，不造假数。点某格预测可到预测工作台看历史线 + 预测线 + 区间、覆盖率与证据等级。
          </Typography>
          <Button size="small" variant="outlined" onClick={() => navigate('/forecast')} sx={{ mt: 1.5 }}>点格预测 → 预测工作台下钻</Button>
        </Paper>

        {/* 主屏 2 + 3 竖排 */}
        <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2 }}>
          <Paper variant="outlined" sx={{ p: 2 }}>
            <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>② 补货建议</Typography>
            <Typography variant="body2" color="text.secondary">
              每个 SKU 的建议备货区间 + 服务水平目标，按 SKU × 库位列出，<strong>人工确认后生效</strong>；系统只出建议，不自动写回。
            </Typography>
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
              点某条建议可看期初库存水位、补货提前期、服务水平目标三项依据（数据标"演示数据"）；真实算法在补货建议页。
            </Typography>
            <Button size="small" variant="outlined" onClick={() => navigate('/replenish')} sx={{ mt: 1.5 }}>打开补货建议</Button>
          </Paper>

          <Paper variant="outlined" sx={{ p: 2 }}>
            <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>③ 场景并排（What-if）</Typography>
            <Typography variant="body2" color="text.secondary">
              基线曲线与假设曲线并排，标注影响方向与区间；<strong>无真实参数只给方向</strong>，不硬算金额。
            </Typography>
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
              点某个场景可看促销 / 延迟 / 天气的假设参数与影响方向；关键参数为人工假设时按展示门禁只给引导。
            </Typography>
            <Button size="small" variant="outlined" onClick={() => navigate('/scenario')} sx={{ mt: 1.5 }}>打开场景对比</Button>
          </Paper>
        </Box>
      </Box>

      <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 2 }}>
        异常队列（断货 / 积压风险 SKU 的处置动作与责任人，承接老板看板推来的异常卡片）：
        <Button size="small" sx={{ ml: 1 }} onClick={() => navigate('/board')}>去老板看板查看异常</Button>
      </Typography>
    </Box>
  );
}
