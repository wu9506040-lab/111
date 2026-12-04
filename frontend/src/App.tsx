import {
  AppBar,
  Box,
  Button,
  Container,
  Stack,
  Toolbar,
  Typography,
} from '@mui/material';
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import Board from './pages/Board';
import DataGovernance from './pages/DataGovernance';
import ForecastWorkbench from './pages/ForecastWorkbench';
import LabWorkbench from './pages/LabWorkbench';
import ModelLab from './pages/ModelLab';
import OpsWorkbench from './pages/OpsWorkbench';
import PipelineWorkbench from './pages/PipelineWorkbench';
import PlanWorkbench from './pages/PlanWorkbench';
import Replenishment from './pages/Replenishment';
import Scenario from './pages/Scenario';
import ValueBoard from './pages/ValueBoard';
import RoleSwitcher, { ROLE_LANDING, type Role } from './components/common/RoleSwitcher';

/**
 * 导航按角色分组：当前界面只显示所属角色的入口，不并列铺开系统能力名。
 * 角色由当前路径反推，保证 URL 直达时导航与内容一致（老板路径下绝不出现技术入口）。
 */
const NAV_BY_ROLE: Record<Role, { label: string; to: string }[]> = {
  boss: [
    { label: '老板看板', to: '/board' },
    { label: '价值看板', to: '/value' },
  ],
  plan: [
    { label: '计划员工作台', to: '/plan' },
    { label: '补货建议', to: '/replenish' },
    { label: '场景对比', to: '/scenario' },
  ],
  ops: [
    { label: '实施操作台', to: '/ops' },
    { label: '数据治理', to: '/data-governance' },
    { label: '八步流水线', to: '/pipeline' },
  ],
  lab: [
    { label: '算法调试台', to: '/lab' },
    { label: '预测工作台', to: '/forecast' },
    { label: '模型实验室', to: '/model-lab' },
  ],
};

function roleFromPath(pathname: string): Role {
  if (/^\/(ops|data-governance|pipeline)(\/|$)/.test(pathname)) return 'ops';
  if (/^\/(lab|forecast|model-lab)(\/|$)/.test(pathname)) return 'lab';
  if (/^\/(plan|replenish|scenario)(\/|$)/.test(pathname)) return 'plan';
  return 'boss';
}

export default function App() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const role = roleFromPath(pathname);
  const shownNav = NAV_BY_ROLE[role];

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>
      <AppBar position="static" color="primary" elevation={1}>
        <Toolbar variant="dense">
          <Typography variant="subtitle1" sx={{ fontWeight: 700, mr: 3, whiteSpace: 'nowrap' }}>
            数据可信平台
          </Typography>

          <Stack direction="row" spacing={1} sx={{ flexGrow: 1, alignItems: 'center' }}>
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
          </Stack>

          <RoleSwitcher role={role} onChange={(next) => navigate(ROLE_LANDING[next])} />
        </Toolbar>
      </AppBar>

      <Container maxWidth="lg" sx={{ mt: 4, mb: 6 }}>
        <Routes>
          <Route path="/" element={<Navigate to="/board" replace />} />
          <Route path="/board" element={<Board />} />
          <Route path="/value" element={<ValueBoard />} />
          <Route path="/plan" element={<PlanWorkbench />} />
          <Route path="/replenish" element={<Replenishment />} />
          <Route path="/scenario" element={<Scenario />} />
          <Route path="/ops" element={<OpsWorkbench />} />
          <Route path="/data-governance" element={<DataGovernance />} />
          <Route path="/pipeline" element={<PipelineWorkbench />} />
          <Route path="/lab" element={<LabWorkbench />} />
          <Route path="/forecast" element={<ForecastWorkbench />} />
          <Route path="/model-lab" element={<ModelLab />} />
          <Route path="*" element={<Navigate to="/board" replace />} />
        </Routes>

        {role !== 'boss' && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 4 }}>
            预测结果基于历史数据，附证据等级；as_of 选择器无默认值。
          </Typography>
        )}
      </Container>
    </Box>
  );
}
