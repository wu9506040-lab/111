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
import DataGovernance from './pages/DataGovernance';
import ForecastWorkbench from './pages/ForecastWorkbench';
import ModelLab from './pages/ModelLab';

const navItems = [
  { label: '数据治理', to: '/data-governance' },
  { label: '预测工作台', to: '/forecast' },
  { label: '模型实验室 · 含解释区', to: '/model-lab' },
];

export default function App() {
  const { pathname } = useLocation();
  const navigate = useNavigate();

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>
      <AppBar position="static" color="primary" elevation={1}>
        <Toolbar variant="dense">
          <Typography variant="subtitle1" sx={{ fontWeight: 700, mr: 3, whiteSpace: 'nowrap' }}>
            数据可信平台
          </Typography>

          <Stack direction="row" spacing={1} sx={{ flexGrow: 1 }}>
            {navItems.map((item) => (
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

            {/* 价值台账位预留（M3 启用），M1 不渲染、不路由 */}
            <Tooltip title="价值台账页 M3 启用，M1 不渲染">
              <span>
                <Button disabled color="inherit" size="small" sx={{ whiteSpace: 'nowrap' }}>
                  价值台账（M3 预留）
                </Button>
              </span>
            </Tooltip>
          </Stack>

          <Typography variant="caption" sx={{ ml: 2, whiteSpace: 'nowrap', opacity: 0.85 }}>
            M1 · 空壳骨架
          </Typography>
        </Toolbar>
      </AppBar>

      <Container maxWidth="lg" sx={{ mt: 4, mb: 6 }}>
        <Routes>
          <Route path="/" element={<Navigate to="/data-governance" replace />} />
          <Route path="/data-governance" element={<DataGovernance />} />
          <Route path="/forecast" element={<ForecastWorkbench />} />
          <Route path="/model-lab" element={<ModelLab />} />
          <Route path="*" element={<Navigate to="/data-governance" replace />} />
        </Routes>

        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 4 }}>
          M1 空壳骨架：不渲染业务数字；as_of 选择器位无默认值、不预填日期。
        </Typography>
      </Container>
    </Box>
  );
}
