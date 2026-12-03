// 异类 SKU 面板：偏差超阈值标红，不继承群模板，走单独确认（§8.14.3 / §8.14.5）。
// 16 指标缺失输出"证据不足"，标红但不判异类，交人工处理（§6.8）。

import { useState } from 'react';
import { Alert, Box, Button, Chip, List, ListItem, ListItemText, Typography } from '@mui/material';
import type { ConfirmPayload, Envelope, GroupSkuBinding } from './types';

interface Props {
  bindings: GroupSkuBinding[];
  onSingleConfirm: (
    skuKey: string,
    payload: ConfirmPayload,
    credentials: { reviewer: string; audit_ref: string; reviewed_at: string },
  ) => Promise<Envelope<unknown>>;
}

export default function OutlierSkuPanel({ bindings, onSingleConfirm }: Props) {
  const [message, setMessage] = useState<string | null>(null);
  const flagged = bindings.filter((item) => item.outlier_flag || item.review_state === '标红待单独确认');
  const insufficient = flagged.filter((item) => item.deviation_score === null);

  const confirm = async (binding: GroupSkuBinding) => {
    setMessage(null);
    try {
      const response = await onSingleConfirm(
        binding.sku_key,
        { reason: '异类 SKU 单独确认', evidence_ref: 'AUDIT-OUT', expected_state: 'PENDING' },
        {
          reviewer: '审批人',
          audit_ref: 'AUDIT-OUT',
          reviewed_at: new Date().toISOString(),
        },
      );
      setMessage(response.code === 'OK'
        ? `${binding.sku_key} 已单独确认`
        : `${response.code}：${response.message}`);
    } catch (exc) {
      setMessage(exc instanceof Error ? exc.message : '确认失败');
    }
  };

  return (
    <Box component="section" aria-label="异类 SKU 面板">
      <Typography variant="h6" gutterBottom>异类 SKU 单独确认</Typography>
      <Typography variant="body2" color="text.secondary">
        异类不继承群模板；画像 16 指标不足时输出"证据不足"，标红交人工。
      </Typography>
      {insufficient.length > 0 && (
        <Alert severity="warning" sx={{ mt: 2 }}>
          {insufficient.length} 个 SKU 画像不足，既不自动继承也不自动判异类
        </Alert>
      )}
      {message && <Alert severity="info" sx={{ mt: 1 }}>{message}</Alert>}
      <List dense>
        {flagged.map((binding) => (
          <ListItem key={binding.sku_key} divider>
            <ListItemText
              primary={binding.sku_key}
              secondary={`偏差 ${binding.deviation_score === null
                ? '证据不足' : binding.deviation_score.toFixed(3)}`
                + ` · ${binding.outlier_reason ?? ''}`}
            />
            <Chip size="small" color="error" label={binding.review_state} />
            <Button size="small" disabled={binding.review_state === '已单独确认'}
              onClick={() => confirm(binding)}>
              单独确认
            </Button>
          </ListItem>
        ))}
      </List>
    </Box>
  );
}
