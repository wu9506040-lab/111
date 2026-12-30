export interface KittingJobLike {
  kitting_status?: string;
  shortage_material?: string;
  qms_quarantined_qty?: number;
  qms_blocked?: boolean;
}

export interface KittingPartition<T extends KittingJobLike> {
  shortageJobs: T[];
  partialJobs: T[];
  qmsOnlyJobs: T[];
  fullKittedJobs: T[];
  qmsTotalJobs: T[];
  qmsOverlapCount: number;
  kittingRate: number | null;
}

export function isJobQmsFlagged(j: KittingJobLike): boolean {
  return (
    Boolean(j.qms_blocked)
    || Number(j.qms_quarantined_qty || 0) > 0
    || String(j.kitting_status || '').includes('隔离')
    || String(j.kitting_status || '').includes('质检')
  );
}

/**
 * 严格互斥的四分桶：shortage + partial + qmsOnly + fullKitted === jobs.length。
 * 同时返回 qmsTotalJobs 与 qmsOverlapCount 供页面透明披露「缺料叠加质检」重叠单数。
 */
export function partitionKittingJobs<T extends KittingJobLike>(
  jobs: T[],
  isQmsFn: (job: T) => boolean = isJobQmsFlagged,
): KittingPartition<T> {
  const shortageJobs: T[] = [];
  const partialJobs: T[] = [];
  const qmsOnlyJobs: T[] = [];
  const fullKittedJobs: T[] = [];
  const qmsTotalJobs: T[] = [];

  for (const j of jobs) {
    const kitStr = String(j.kitting_status || '');
    const isShort = kitStr.includes('缺') || Boolean(j.shortage_material);
    const isPartial = !isShort && kitStr.includes('部分');
    const isQms = isQmsFn(j);

    if (isQms) qmsTotalJobs.push(j);

    if (isShort) {
      shortageJobs.push(j);
    } else if (isPartial) {
      partialJobs.push(j);
    } else if (isQms) {
      qmsOnlyJobs.push(j);
    } else {
      fullKittedJobs.push(j);
    }
  }

  return {
    shortageJobs,
    partialJobs,
    qmsOnlyJobs,
    fullKittedJobs,
    qmsTotalJobs,
    qmsOverlapCount: Math.max(0, qmsTotalJobs.length - qmsOnlyJobs.length),
    kittingRate: jobs.length > 0 ? (fullKittedJobs.length / jobs.length) * 100 : null,
  };
}
