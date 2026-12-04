import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Button,
  Chip,
  Paper,
  Stack,
  Tab,
  Tabs,
  Typography,
} from '@mui/material';
import { useState } from 'react';
import { useForecastContext } from '../store/forecastContext';
import {
  FactorClaimForm,
  FeatureSetPreview,
  GroupTemplateBatchConfirm,
  OutlierSkuPanel,
  type AdmissionTicket,
  type ConfirmPayload,
  type Envelope,
  type FeatureSetData,
  type GroupFactorTemplate,
  type GroupSkuBinding,
} from '../components/features';
import BatchList from '../components/cleaning/BatchList';
import CleaningStepper from '../components/cleaning/CleaningStepper';
import DualTimePanel from '../components/cleaning/DualTimePanel';
import GlobalFilterBar from '../components/cleaning/GlobalFilterBar';
import IngestCard from '../components/cleaning/IngestCard';
import PromoStripCompare from '../components/cleaning/PromoStripCompare';
import QualityTagPanel from '../components/cleaning/QualityTagPanel';
import RestorationCompare from '../components/cleaning/RestorationCompare';
import TriCaliberCard from '../components/cleaning/TriCaliberCard';
import type {
  BatchItem,
  CleaningStepDef,
  PromoStripRow,
  RestorationRow,
  TagResultRow,
  TriCaliberData,
} from '../components/cleaning/types';

// 真实字段占位数据（临时输入将来整体替换真实企业数据；此处不渲染伪造金额）。
const BATCH_ID = '4783d7f5-d55b-507d-84cd-40a2e555f867';
const SHA256 = '4eb7654d8c0591476ea921220525a9fc91e2741be62dc4d92c368ede62188f36';

const STEPS: CleaningStepDef[] = [
  { index: 1, key: 'dedup', name: '去重', description: '按业务主键+发生时间去重，保留版本号最大一条' },
  { index: 2, key: 'unit_normalize', name: '单位归一', description: '箱/件/吨/打归一，系数进配置' },
  { index: 3, key: 'calendar_map', name: '日历映射', description: '自然周/ISO周/4-5-4财周显式映射' },
  { index: 4, key: 'returns_negative', name: '退货与负值', description: '负值拆独立度量或置零打标' },
  { index: 5, key: 'stockout_mark', name: '缺货标记', description: '缺货日观测0不当真值' },
  { index: 6, key: 'promo_mark', name: '促销标记', description: 'discount<1 记促销，必须在离群检测之前' },
  { index: 7, key: 'structural_break', name: '结构断点', description: '断点前后当作两条序列' },
  { index: 8, key: 'outlier_detect', name: '离群检测', description: 'STL残差中位数±k×MAD，k=3' },
  { index: 9, key: 'stockout_restore', name: '缺货需求还原', description: '只输出敏感性区间' },
  { index: 10, key: 'promo_strip', name: '促销增量剔除', description: '无对照组标情景假设' },
  { index: 11, key: 'missing_fill', name: '缺失填补', description: '按数据充分性自动选策略' },
  { index: 12, key: 'tag', name: '打标签', description: '实测/派生/估算/填补' },
];

const BATCHES: BatchItem[] = [
  {
    batchId: BATCH_ID,
    sha256: SHA256,
    rowCount: 37471,
    sourceType: 'file',
    status: 'succeeded',
    ingestedAt: '2026-12-03T00:00:00Z',
    evidenceGrades: {
      known_at_grade: '模拟',
      price_cost_grade: '模拟',
      channel_grade: '模拟',
      business_known_grade: '不适用',
    },
  },
];

const RESTORATION_ROWS: RestorationRow[] = [
  {
    productId: '222',
    occurredAt: '2023-06-05',
    observedValue: 0,
    intervalLow: 1.36,
    intervalHigh: 1.88,
    ruleVersion: '1.0.0',
    evidenceGrade: '品类默认',
    evidenceNote: '敏感性区间：情景假设、不可证伪',
    isScenario: true,
  },
  {
    productId: '222',
    occurredAt: '2023-06-09',
    observedValue: 0,
    intervalLow: 1.53,
    intervalHigh: 2.11,
    ruleVersion: '1.0.0',
    evidenceGrade: '品类默认',
    evidenceNote: '敏感性区间：情景假设、不可证伪',
    isScenario: true,
  },
];

const PROMO_ROWS: PromoStripRow[] = [
  {
    productId: '222',
    occurredAt: '2023-06-18',
    observedValue: 2.82,
    baselineValue: 1.80,
    lift: 0.567,
    evidenceGrade: '实证',
    evidenceNote: '有对照组实测销售差作 lift 真值',
    evidenceRef: 'CTRL-2023W25-222',
    hasControlGroup: true,
  },
  {
    productId: '222',
    occurredAt: '2023-07-05',
    observedValue: 2.36,
    baselineValue: 1.70,
    lift: 0.388,
    evidenceGrade: '品类默认',
    evidenceNote: '情景假设，不可证伪；无对照组，仅做敏感性分析',
    evidenceRef: null,
    hasControlGroup: false,
  },
];

const TAG_ROWS: TagResultRow[] = [
  { productId: '222', occurredAt: '2023-06-05', status: '缺货', qualityFlag: '估算', reason: '第9步缺货还原，区间见还原对比' },
  { productId: '222', occurredAt: '2023-06-18', status: '正常', qualityFlag: '派生', reason: '第10步促销剥离，lift 带证据等级' },
  { productId: '222', occurredAt: '2023-06-19', status: '正常', qualityFlag: '实测', reason: '无更正，纯净实测日' },
];

const TRI_CALIBER: TriCaliberData = {
  strict: {
    label: '严格口径',
    value: 1.86,
    verdict: '证据不足',
    nPoints: 20570,
    note: '只用纯净实测日；覆盖率 <80% 标注代表性不足',
    coverageRate: 0.549,
  },
  restored: {
    label: '还原口径',
    value: 2.12,
    verdict: '证据不足',
    nPoints: 16901,
    note: '还原口径只给敏感性区间，永不标实证',
    errorInterval: [1.80, 2.44],
    ruleVersion: '1.0.0',
  },
  full: {
    label: '全量口径',
    value: 1.72,
    verdict: '证据不足',
    nPoints: 37471,
    note: '原始观测含污染，标注污染项与污染率',
    pollutionRate: 0.882,
    pollutionCodes: ['缺货', '促销'],
  },
  disclaimer: '三套实际值口径同时呈现，单一口径不得单独作为达标依据；数值为归一化销量，非金额。',
};

// 首屏结论的数据源：与下方折叠区展示的数据同源，从数据派生，不另写死一句话。
const SUMMARY = {
  skuCount: 101,
  rowCount: BATCHES[0].rowCount,
  qualityFlags: Array.from(new Set(TAG_ROWS.map((row) => row.qualityFlag))),
};

const EXPAND_ICON = (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
    <path d="M6 9l6 6 6-6" />
  </svg>
);

export default function DataGovernance() {
  const { navigateWithContext } = useForecastContext();
  const [asOf, setAsOf] = useState('');
  const [selectedProduct, setSelectedProduct] = useState('');
  const [tab, setTab] = useState(0);

  // M2 因子体系：显式占位状态，待接入真实后端；不伪造任何业务数值/确认结果。
  const [featureSet] = useState<FeatureSetData | null>(null);
  const [templates] = useState<GroupFactorTemplate[]>([]);
  const [bindings] = useState<GroupSkuBinding[]>([]);

  async function claimFactor(_ticket: AdmissionTicket): Promise<Envelope<unknown>> {
    return {
      code: 'NOT_CONNECTED',
      data: null,
      message: '演示占位：因子认领待接入真实接口，未提交任何业务数据',
    };
  }

  async function confirmTemplate(
    _templateId: string,
    _payload: ConfirmPayload,
    _credentials: { reviewer: string; audit_ref: string; reviewed_at: string },
  ): Promise<Envelope<{ affected_sku_count: number; outlier_sku_count: number }>> {
    return {
      code: 'NOT_CONNECTED',
      data: { affected_sku_count: 0, outlier_sku_count: 0 },
      message: '演示占位：群模板批量确认待接入真实接口，未提交任何业务数据',
    };
  }

  async function confirmOutlier(
    _skuKey: string,
    _payload: ConfirmPayload,
    _credentials: { reviewer: string; audit_ref: string; reviewed_at: string },
  ): Promise<Envelope<unknown>> {
    return {
      code: 'NOT_CONNECTED',
      data: null,
      message: '演示占位：异类 SKU 单独确认待接入真实接口，未提交任何业务数据',
    };
  }

  return (
    <Stack spacing={2}>
      {/* 首屏只给结论：一句人话 + as_of 人话旁注；技术细节全部下沉折叠区。 */}
      <Paper variant="outlined" sx={{ p: 3 }}>
        <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 1 }}>
          <Typography variant="h5" sx={{ fontWeight: 700 }}>
            数据治理
          </Typography>
          <Chip size="small" label="演示数据 · 含模拟字段" color="warning" variant="outlined" />
        </Stack>
        <Typography variant="body1" sx={{ fontWeight: 600 }}>
          当前演示数据覆盖 {SUMMARY.skuCount} 个商品、{(SUMMARY.rowCount / 10000).toFixed(1)} 万条记录，
          已标记 {SUMMARY.qualityFlags.length} 类数据质量标记（{SUMMARY.qualityFlags.join(' / ')}）。
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          选一个日期，系统只用它之前已知的数据。
        </Typography>
      </Paper>

      <Tabs
        value={tab}
        onChange={(_event, value) => setTab(Number(value))}
        sx={{ borderBottom: 1, borderColor: 'divider' }}
      >
        <Tab label="数据清洗" />
        <Tab label="因子体系" />
      </Tabs>

      {tab === 0 && (
        <>
          <GlobalFilterBar
            asOf={asOf}
            onAsOfChange={setAsOf}
            products={['222']}
            selectedProduct={selectedProduct}
            onProductChange={setSelectedProduct}
          />
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
            <Button
              variant="contained"
              size="small"
              disabled={!selectedProduct}
              onClick={() =>
                navigateWithContext('/forecast', {
                  sku: selectedProduct,
                  as_of: asOf ? `${asOf}T00:00:00Z` : null,
                })
              }
            >
              用此商品做预测
            </Button>
            <Typography variant="caption" color="text.secondary">
              {selectedProduct
                ? `将商品 ${selectedProduct} 带入预测工作台，SKU 与日期无需重填`
                : '先在上方选择一个商品'}
            </Typography>
          </Stack>
          <Accordion defaultExpanded={false} variant="outlined" disableGutters>
            <AccordionSummary expandIcon={EXPAND_ICON}>
              <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap">
                <Typography sx={{ fontWeight: 700 }}>技术详情</Typography>
                <Typography variant="caption" color="text.secondary">
                  批次指纹 / 清洗步骤 / 时间口径 / 还原与剥离 / 打标签 / 三口径明细
                </Typography>
              </Stack>
            </AccordionSummary>
            <AccordionDetails>
              <Stack spacing={2}>
                <Typography variant="body2" color="text.secondary">
                  数据可信域 F01–F07：接入 / 清洗 12 步 / 还原 / 剥离 / 双时间 / 语义映射 / 血缘 /
                  三口径同屏。以下明细供追溯核对，首屏只给结论。前端只展示，不改写原件、不替用户挑口径。
                </Typography>
                <IngestCard
                  batchId={BATCH_ID}
                  sha256={SHA256}
                  rowCount={37471}
                  columnCount={34}
                  skuCount={101}
                  sourceRef="PoC演示数据-真实底座加模拟补丁.csv"
                />
                <BatchList batches={BATCHES} />
                <CleaningStepper steps={STEPS} currentStep={12} />
                <DualTimePanel
                  occurredAt="2023-06-05"
                  knownAt="2023-06-09"
                  businessKnownAt={null}
                  approvalRef={null}
                  asOf={asOf}
                />
                <RestorationCompare rows={RESTORATION_ROWS} />
                <PromoStripCompare rows={PROMO_ROWS} />
                <QualityTagPanel rows={TAG_ROWS} />
                <TriCaliberCard data={TRI_CALIBER} />
              </Stack>
            </AccordionDetails>
          </Accordion>
        </>
      )}

      {tab === 1 && (
        <Stack spacing={2}>
          <Alert severity="info">
            M2 因子体系组件已接入；当前为演示占位状态——因子集版本、群模板、异类 SKU 清单均
            待接入真实数据，认领 / 确认接口不提交任何业务数据，不渲染伪造结果。
          </Alert>
          <FactorClaimForm onSubmit={claimFactor} />
          <FeatureSetPreview featureSet={featureSet} />
          <GroupTemplateBatchConfirm templates={templates} onConfirm={confirmTemplate} />
          <OutlierSkuPanel bindings={bindings} onSingleConfirm={confirmOutlier} />
        </Stack>
      )}
    </Stack>
  );
}
