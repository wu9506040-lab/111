import { useState } from 'react';
import {
  Alert,
  AlertTitle,
  Box,
  Button,
  Checkbox,
  FormControlLabel,
  Typography,
} from '@mui/material';

interface Props {
  importStage: boolean;
}

/** 导入期强人工确认：出参考值，但绝不自动发布、不进正式结论。 */
export default function ImportStageNotice({ importStage }: Props) {
  const [confirmed, setConfirmed] = useState(false);

  if (!importStage) return null;

  return (
    <Alert severity="warning" data-testid="import-stage-notice">
      <AlertTitle>导入期 · 必须人工确认后才能使用</AlertTitle>
      <Typography variant="body2">
        当前处于导入期。参考值只供人工判断，
        <strong>不会自动发布，也不作为正式承诺</strong>。
        对外结论必须由人逐条确认、带确认引用后走既有发布流程。
      </Typography>
      <FormControlLabel
        sx={{ mt: 1 }}
        control={
          <Checkbox
            size="small"
            checked={confirmed}
            onChange={(event) => setConfirmed(event.target.checked)}
            data-testid="import-confirm-checkbox"
          />
        }
        label="我已人工核对这条参考值，仅作参考，不作为正式区间"
      />
      <Box sx={{ mt: 1 }}>
        <Button
          size="small"
          variant="outlined"
          disabled={!confirmed}
          data-testid="import-publish-button"
        >
          {confirmed ? '已人工确认（仍不自动发布）' : '待人工确认 · 不可发布'}
        </Button>
      </Box>
    </Alert>
  );
}
