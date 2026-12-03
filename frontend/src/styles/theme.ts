import { createTheme } from '@mui/material/styles';

// M1 只定骨架主题，不含任何业务语义或数值口径。
export const theme = createTheme({
  palette: {
    mode: 'light',
    primary: { main: '#1565c0' },
    background: { default: '#f5f7fa' },
  },
  shape: { borderRadius: 8 },
});
