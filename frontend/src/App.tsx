import {
  AppBar,
  Box,
  Button,
  Container,
  Stack,
  Toolbar,
  Tooltip,
  Typography,
} from '@mui/material';
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import Board from './pages/Board';
import DataGovernance from './pages/DataGovernance';
import ForecastWorkbench from './pages/ForecastWorkbench';
import ModelLab from './pages/ModelLab';
import PipelineWorkbench from './pages/PipelineWorkbench';
import Replenishment from './pages/Replenishment';
import Scenario from './pages/Scenario';
import ValueBoard from './pages/ValueBoard';

const navItems = [
  { label: '老板看板', to: '/board' },
  { label: '数据治理', to: '/data-governance' },
  { label: '预测工作台', to: '/forecast' },
  { label: '模型实验室 · 含解释区', to: '/model-lab' },
  { label: '八步流水线', to: '/pipeline' },
];

export default function App() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  // 老板看板只露出自己的入口，外壳不出现其他界面的能力名与技术词。
  const isBoard = pathname === '/board';
  const shownNav = isBoard ? navItems.filter((item) => item.to === '/board') : navItems;

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>
      <AppBar position="static" color="primary" elevation={1}>
        <Toolbar variant="dense">
          <Typography variant="subtitle1" sx={{ fontWeight: 700, mr: 3, whiteSpace: 'nowrap' }}>
            数据可信平台
          </Typography>

          <Stack direction="row" spacing={1} sx={{ flexGrow: 1 }}>
            {shownNav.map((item) => (
              <Button
                key={item.to}
                onClick={() => navigate(item.to)}
                variant={pathname === item.to ? 'contained' : 'text'}
                color="inherit"
                size="small"
                sx={{ whiteSpace: 'nowrap' }}
              >
                {item.label}
              </Button>
            ))}

            {/* 价值台账位预留（M3 启用），M1 不展示；老板看板内走只读抽屉 */}
            {!isBoard && (
              <Tooltip title="价值台账页 M3 启用，M1 不渲染">
                <span>
                  <Button disabled color="inherit" size="small" sx={{ whiteSpace: 'nowrap' }}>
                    价值台账（M3 预留）
                  </Button>
                </span>
              </Tooltip>
            )}
          </Stack>

          {!isBoard && (
            <Typography variant="caption" sx={{ ml: 2, whiteSpace: 'nowrap', opacity: 0.85 }}>
              可信需求预测平台
            </Typography>
          )}
        </Toolbar>
      </AppBar>

      <Container maxWidth="lg" sx={{ mt: 4, mb: 6 }}>
        <Routes>
          <Route path="/" element={<Navigate to="/data-governance" replace />} />
          <Route path="/board" element={<Board />} />
          <Route path="/data-governance" element={<DataGovernance />} />
          <Route path="/forecast" element={<ForecastWorkbench />} />
          <Route path="/model-lab" element={<ModelLab />} />
          <Route path="/pipeline" element={<PipelineWorkbench />} />
          <Route path="/replenish" element={<Replenishment />} />
          <Route path="/scenario" element={<Scenario />} />
          <Route path="/value" element={<ValueBoard />} />
          <Route path="*" element={<Navigate to="/data-governance" replace />} />
        </Routes>

        {!isBoard && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 4 }}>
            预测结果基于历史数据，附证据等级；as_of 选择器无默认值。
          </Typography>
        )}
      </Container>
    </Box>
  );
}
