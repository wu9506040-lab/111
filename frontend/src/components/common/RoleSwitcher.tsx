import { Button, Stack } from '@mui/material';

/** 四类角色；切换只改变主界面与默认落地路径，不模拟权限、不叠加功能。 */
export type Role = 'boss' | 'plan' | 'ops' | 'lab';

export const ROLE_LANDING: Record<Role, string> = {
  boss: '/board',
  plan: '/plan',
  ops: '/ops',
  lab: '/lab',
};

export const ROLE_OPTIONS: { value: Role; label: string }[] = [
  { value: 'boss', label: '老板' },
  { value: 'plan', label: '计划员' },
  { value: 'ops', label: '实施' },
  { value: 'lab', label: '算法' },
];

interface Props {
  role: Role;
  onChange: (role: Role) => void;
}

export default function RoleSwitcher({ role, onChange }: Props) {
  return (
    <Stack direction="row" spacing={0.5} role="group" aria-label="角色切换">
      {ROLE_OPTIONS.map((option) => (
        <Button
          key={option.value}
          size="small"
          color="inherit"
          variant={role === option.value ? 'contained' : 'text'}
          onClick={() => onChange(option.value)}
          sx={{ whiteSpace: 'nowrap', px: 1, minWidth: 0 }}
        >
          {option.label}
        </Button>
      ))}
    </Stack>
  );
}
