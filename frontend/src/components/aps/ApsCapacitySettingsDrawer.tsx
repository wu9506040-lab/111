import type { Dispatch, SetStateAction } from 'react';
import { fmtNum } from '../../api/client';
import { SlideDrawer } from '../SlideDrawer';
import type { LineCapacityItem } from './apsTypes';

export interface ApsCapacitySettingsDrawerProps {
  open: boolean;
  onClose: () => void;
  lineCapacities: LineCapacityItem[];
  capDraft: Record<string, string>;
  setCapDraft: Dispatch<SetStateAction<Record<string, string>>>;
  savingCapLine: string;
  uom: string;
  rateUom: string;
  onSaveLineCapacity: (lineCode: string) => void;
}

export function ApsCapacitySettingsDrawer({
  open,
  onClose,
  lineCapacities,
  capDraft,
  setCapDraft,
  savingCapLine,
  uom,
  rateUom,
  onSaveLineCapacity,
}: ApsCapacitySettingsDrawerProps) {
  return (
    <SlideDrawer
      open={open}
      title="产线日产能基准设置"
      subtitle={`调整各产线标准日产能（${uom}/天）后，实时重算工单耗时与甘特图条宽`}
      width={480}
      onClose={onClose}
    >
      <div className="v3-cap-list">
        {lineCapacities.map((lc) => (
          <div key={lc.line_code} className="v3-cap-row" data-cap-line={lc.line_code}>
            <div>
              <strong>{lc.line_name}</strong>
              <small className="tnum">当前节拍 {fmtNum(lc.net_rate, 1)} {rateUom} · {lc.hours_per_day}h/天 · {lc.workdays_per_wk}天/周</small>
            </div>
            <div className="v3-cap-ctrl">
              <input
                type="number"
                className="text-input tnum"
                min={100}
                max={20000}
                step={50}
                value={capDraft[lc.line_code] ?? String(Math.round(lc.daily_capacity_cases))}
                onChange={(e) => setCapDraft((prev) => ({ ...prev, [lc.line_code]: e.target.value }))}
              />
              <span>{uom}/天</span>
              <button
                type="button"
                className="btn btn-xs btn-primary"
                disabled={savingCapLine === lc.line_code}
                onClick={() => onSaveLineCapacity(lc.line_code)}
              >
                {savingCapLine === lc.line_code ? '重算中…' : '保存重算'}
              </button>
            </div>
          </div>
        ))}
      </div>
    </SlideDrawer>
  );
}
