// 特征集预览：人工假设因子被排除的事实必须显式展示，不静默丢弃（§8.4 注）。
// 展示门禁复用 EvidenceGradeTag；人工假设带"情景假设"水印，不进贡献排名。

import { Alert, Box, Chip, List, ListItem, ListItemText, Stack, Typography } from '@mui/material';
import EvidenceGradeTag from '../common/EvidenceGradeTag';
import type { FeatureSetData, LineageExpansion } from './types';

interface Props {
  featureSet: FeatureSetData | null;
  lineage?: LineageExpansion | null;
}

export default function FeatureSetPreview({ featureSet, lineage }: Props) {
  if (!featureSet) {
    return <Alert severity="info">尚未组装特征集版本。</Alert>;
  }
  const hypothesisCount = featureSet.excluded_members.filter(
    (item) => item.reason === '人工假设',
  ).length;
  const disabledCount = featureSet.excluded_members.filter(
    (item) => item.reason === '未启用',
  ).length;

  return (
    <Box component="section" aria-label="特征集预览">
      <Typography variant="h6" gutterBottom>
        特征集版本 {featureSet.version}
      </Typography>
      <Typography variant="body2" color="text.secondary">
        绑定快照 {featureSet.snapshot_id} · 参与预测因子 {featureSet.members.length} 个
      </Typography>

      {hypothesisCount > 0 && (
        <Alert severity="warning" sx={{ mt: 2 }}>
          {hypothesisCount} 个人工假设因子未参与本次预测（已按证据等级门禁物理过滤）
        </Alert>
      )}
      {disabledCount > 0 && (
        <Alert severity="info" sx={{ mt: 1 }}>
          {disabledCount} 个非启用因子未进入本次特征集
        </Alert>
      )}

      <Typography variant="subtitle1" sx={{ mt: 2 }}>进入预测输入的因子</Typography>
      <List dense>
        {featureSet.members.map((member) => (
          <ListItem key={`${member.feature_id}@${member.feature_version}`} divider>
            <ListItemText
              primary={`${member.feature_id} @ ${member.feature_version}`}
              secondary={`认领单 ${member.claim_id ?? '缺失'} · ${member.known_at_strategy}`}
            />
            <EvidenceGradeTag grade={member.evidence_grade} />
          </ListItem>
        ))}
      </List>

      {featureSet.excluded_members.length > 0 && (
        <>
          <Typography variant="subtitle1">被排除的因子（显式留痕）</Typography>
          <List dense>
            {featureSet.excluded_members.map((item) => (
              <ListItem key={`${item.feature_id}@${item.feature_version}`}>
                <ListItemText
                  primary={`${item.feature_id} @ ${item.feature_version}`}
                  secondary={item.reason}
                />
                <Chip size="small" label={item.reason} color="default" variant="outlined" />
              </ListItem>
            ))}
          </List>
        </>
      )}

      {lineage && (
        <Stack spacing={1} sx={{ mt: 2 }}>
          <Typography variant="subtitle1">血缘展开</Typography>
          <Typography variant="body2">
            {lineage.expanded}/{lineage.total} 预测点完整展开到原始批次
            （{Math.round(lineage.rate * 100)}%）
          </Typography>
          {lineage.points.filter((point) => !point.complete).map((point) => (
            <Alert severity="error" key={point.point_id}>
              {point.point_id} 血缘断点：{point.missing.join('、')}
            </Alert>
          ))}
        </Stack>
      )}
    </Box>
  );
}
