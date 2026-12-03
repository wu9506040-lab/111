// T05 通用门禁横幅：三个页面共用的三态结论条，fail-closed 文案统一。
// 证据不足时不显示点估计 / coverage / 净损益排名（W6、W8、R11）。
import { Alert, AlertTitle, Box } from '@mui/material';
import type { Verdict } from '../explanation/types';

interface Props {
  verdict: Verdict;
  title?: string;
  detail?: string;
  evidenceGrade?: string;
}

const DEFAULT_DETAIL: Record<Verdict, string> = {
  通过: '门禁通过；结果仍带模拟字段水印，不是绝对销量，不进 ROI。',
  不通过: '门禁未通过，结果不发布。',
  证据不足: '证据不足：不显示点估计、coverage 与净损益排名。',
};

export default function GateBanner({ verdict, title, detail, evidenceGrade }: Props) {
  const severity = verdict === '通过' ? 'success' : verdict === '不通过' ? 'error' : 'warning';
  return (
    <Alert severity={severity} variant="outlined">
      <AlertTitle>{title ?? `结论：${verdict}`}</AlertTitle>
      <Box component="div">{detail ?? DEFAULT_DETAIL[verdict]}</Box>
      {evidenceGrade && (
        <Box component="div" sx={{ mt: 0.5, fontSize: 12 }}>
          证据等级：{evidenceGrade}
          {verdict === '证据不足' && '（模拟 / 情景假设，不进入 ROI）'}
        </Box>
      )}
    </Alert>
  );
}

export type { Props as GateBannerProps };
