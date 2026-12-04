import { useState } from 'react';
import { Box, Button, Paper, Stack, TextField, Typography } from '@mui/material';
import { useNavigate } from 'react-router-dom';

/**
 * 算法调试台 /lab：聚合入口，不复制既有页面内容。
 * 主屏 3 块 = 预测诊断 + 回测与误差诊断 + 四层解释。
 * 16 指标、分群、回测原点、SHAP 等细节下沉到既有页面的折叠区，本页只给到达路径。
 */
export default function LabWorkbench() {
  const navigate = useNavigate();
  const [asOf, setAsOf] = useState('');

  const openForecast = () => {
    const query = asOf.trim() ? `?as_of=${encodeURIComponent(asOf.trim())}` : '';
    navigate(`/forecast${query}`);
  };

  return (
    <Box sx={{ maxWidth: 1200, mx: 'auto', mt: 3 }}>
      <Stack direction="row" spacing={1} alignItems="baseline" sx={{ mb: 1 }}>
        <Typography variant="h6" sx={{ fontWeight: 700 }}>算法调试台</Typography>
        <Typography variant="caption" color="text.secondary">
          按"定位证据"组织 · 三块诊断各自链接到既有页面的技术详情，本页不铺 16 指标
        </Typography>
      </Stack>

      {/* 顶部运行选择器：无默认值，不造假 run */}
      <Paper variant="outlined" sx={{ p: 1.5, mb: 2, bgcolor: 'action.hover' }}>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <TextField
            size="small"
            label="as_of（知识时间，无默认值）"
            value={asOf}
            onChange={(event) => setAsOf(event.target.value)}
            sx={{ minWidth: 260 }}
          />
          <Button size="small" variant="outlined" onClick={openForecast}>带参数打开预测工作台</Button>
          <Typography variant="caption" color="text.secondary">
            run_id 由预测工作台运行时生成，深链参数在既有页面间透传；本页不填假 run。
          </Typography>
        </Stack>
      </Paper>

      <Box sx={{ display: 'flex', gap: 2, flexDirection: { xs: 'column', md: 'row' } }}>
        {/* 主屏 1 */}
        <Paper variant="outlined" sx={{ p: 2, flex: 1, minWidth: 0 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>① 预测诊断</Typography>
          <Typography variant="body2" color="text.secondary">
            选中模型与选中理由、被淘汰模型与淘汰闸位、基线陪练结果、区间覆盖率与宽度、证据等级。
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
            画像 16 指标与分群视图在预测工作台的详情折叠区，本页不复制。
          </Typography>
          <Button size="small" variant="outlined" onClick={openForecast} sx={{ mt: 2 }}>打开预测诊断区</Button>
        </Paper>

        {/* 主屏 2 */}
        <Paper variant="outlined" sx={{ p: 2, flex: 1, minWidth: 0 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>② 回测与误差诊断</Typography>
          <Typography variant="body2" color="text.secondary">
            12 滚动原点、执行语义、插件 WAPE、分层指标、防泄漏断言、五类误差归档及反证。
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
            回测原点表与 SHAP 输入准备在预测工作台详情区，本页不复制。
          </Typography>
          <Button size="small" variant="outlined" onClick={openForecast} sx={{ mt: 2 }}>打开回测详情</Button>
        </Paper>

        {/* 主屏 3 */}
        <Paper variant="outlined" sx={{ p: 2, flex: 1, minWidth: 0 }}>
          <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1 }}>③ 四层解释</Typography>
          <Typography variant="body2" color="text.secondary">
            算术分解 → 模型归因（非因果）→ 事件归因（观察性）→ 反事实（无实验则"情景假设，不给数字"）；每层带证据等级。
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
            完整证据与因果边界在模型实验室的折叠区，本页只给四层骨架。
          </Typography>
          <Button size="small" variant="outlined" onClick={() => navigate('/model-lab')} sx={{ mt: 2 }}>打开模型实验室四层解释</Button>
        </Paper>
      </Box>
    </Box>
  );
}
