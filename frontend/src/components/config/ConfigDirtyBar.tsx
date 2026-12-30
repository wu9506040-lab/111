export function ConfigDirtyBar({
  dirty,
  saving,
  onDiscard,
  onSave,
}: {
  dirty: boolean;
  saving?: boolean;
  onDiscard: () => void;
  onSave: () => void;
}) {
  if (!dirty) return null;
  return (
    <div className="ds-sticky-dirty-bar" role="status" data-testid="config-sticky-dirty-bar">
      <span>有未保存的策略参数更改，保存后立即全站生效。</span>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        <button type="button" className="btn btn-sm btn-ghost" style={{ color: '#e2e8f0', borderColor: '#475569' }} disabled={saving} onClick={onDiscard}>
          放弃更改
        </button>
        <button type="button" className="btn btn-sm btn-primary" disabled={saving} onClick={onSave}>
          {saving ? '保存中…' : '保存生效'}
        </button>
      </div>
    </div>
  );
}
