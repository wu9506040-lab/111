import { useState } from 'react';
import { Box, Button, Divider, Drawer, Typography } from '@mui/material';

interface Props {
  open: boolean;
  title: string;
  lines: string[];
  table?: { head: [string, string]; rows: [string, string][] };
  action?: string;
  actionHref?: string;
  onClose: () => void;
}

export default function BoardExplanationDrawer({
  open,
  title,
  lines,
  table,
  action,
  actionHref,
  onClose,
}: Props) {
  const [acted, setActed] = useState(false);

  return (
    <Drawer anchor="right" open={open} onClose={onClose} PaperProps={{ sx: { width: { xs: '100%', sm: 420 }, p: 3 } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <Typography variant="h6" sx={{ fontWeight: 700 }}>
          {title}
        </Typography>
        <Button size="small" onClick={onClose}>关闭</Button>
      </Box>
      <Divider sx={{ my: 2 }} />
      {lines.map((line) => (
        <Typography key={line} variant="body2" sx={{ mb: 1.5, lineHeight: 1.8 }}>
          {line}
        </Typography>
      ))}
      {table && (
        <Box sx={{ mt: 1 }}>
          <Typography variant="body2" sx={{ fontWeight: 700, mb: 1 }}>
            {table.head[0]}　｜　{table.head[1]}
          </Typography>
          {table.rows.map(([label, value]) => (
            <Box key={label} sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, py: 0.5 }}>
              <Typography variant="body2">{label}</Typography>
              <Typography variant="body2" sx={{ fontWeight: 600, textAlign: 'right' }}>{value}</Typography>
            </Box>
          ))}
        </Box>
      )}
      {action && (
        <Box sx={{ mt: 3 }}>
          {actionHref ? (
            <Button variant="outlined" size="small" component="a" href={actionHref}>
              {action}
            </Button>
          ) : (
            <Button variant="outlined" size="small" onClick={() => setActed(true)}>
              {action}
            </Button>
          )}
          {acted && (
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
              本页只读，不会替您提交；请把这一条发给数据团队核实。
            </Typography>
          )}
        </Box>
      )}
      <Typography variant="caption" color="text.secondary" sx={{ mt: 4, display: 'block' }}>
        看完关掉即可回到总览。
      </Typography>
    </Drawer>
  );
}
