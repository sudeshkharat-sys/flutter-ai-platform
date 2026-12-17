import React, { useEffect, useState } from 'react';
import { HardDrive, Trash2 } from 'lucide-react';
import { getLeftovers, deleteLeftovers } from '../api';
import ConfirmModal from './ConfirmModal';

// Deleting an app or a model from the dashboard only removes its database row; its folder
// stays on the disk. This panel lists those folders (in blue) so they can be selected and
// deleted from here, to free the disk.

const BLUE = '#2563eb';
const BLUE_BG = 'rgba(37, 99, 235, 0.10)';
const BLUE_BORDER = 'rgba(37, 99, 235, 0.45)';

function formatSize(bytes) {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

export default function LeftoverData() {
  const [items, setItems] = useState([]);
  const [totalBytes, setTotalBytes] = useState(0);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState(new Set());
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');

  const keyOf = (it) => `${it.kind}:${it.id}`;

  const load = () => {
    setLoading(true);
    getLeftovers()
      .then(r => {
        setItems(r.data.items || []);
        setTotalBytes(r.data.total_bytes || 0);
        setSelected(new Set());
      })
      .catch(() => setItems([]))
      .finally(() => setLoading(false));
  };

  useEffect(load, []);

  const toggle = (it) => {
    setSelected(prev => {
      const next = new Set(prev);
      const k = keyOf(it);
      if (next.has(k)) next.delete(k); else next.add(k);
      return next;
    });
  };

  const allSelected = items.length > 0 && selected.size === items.length;
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(items.map(keyOf)));

  const selectedItems = items.filter(it => selected.has(keyOf(it)));
  const selectedBytes = selectedItems.reduce((sum, it) => sum + it.bytes, 0);

  const doDelete = async () => {
    setConfirmOpen(false);
    setBusy(true);
    try {
      const r = await deleteLeftovers(selectedItems.map(it => ({ kind: it.kind, id: it.id })));
      const failed = r.data.failed || [];
      setMessage(`Freed ${formatSize(r.data.freed_bytes || 0)}.` + (failed.length ? ` ${failed.length} could not be deleted (${failed[0].reason}).` : ''));
    } catch {
      setMessage('Delete failed. Make sure the backend is running.');
    }
    setBusy(false);
    load();
  };

  // nothing left over: show nothing (and no empty box)
  if (!loading && items.length === 0 && !message) return null;

  return (
    <div style={{ marginTop: 32, border: `1px solid ${BLUE_BORDER}`, borderRadius: 12, background: BLUE_BG, padding: 18 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <HardDrive size={20} color={BLUE} />
        <div style={{ flex: 1, minWidth: 220 }}>
          <div style={{ fontWeight: 700, fontSize: 16, color: BLUE }}>Deleted from the dashboard, still on this PC</div>
          <div style={{ fontSize: 12, opacity: 0.8 }}>
            {loading ? 'Checking the disk...' : `${items.length} folder${items.length === 1 ? '' : 's'}, ${formatSize(totalBytes)} in total. Select the ones to delete for good.`}
          </div>
        </div>
        {items.length > 0 && (
          <>
            <button className="btn-secondary" onClick={toggleAll} disabled={busy}>
              {allSelected ? 'Clear selection' : 'Select all'}
            </button>
            <button className="btn-danger" onClick={() => setConfirmOpen(true)} disabled={busy || selected.size === 0}
              style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Trash2 size={15} />
              {busy ? 'Deleting...' : `Delete selected${selected.size ? ` (${formatSize(selectedBytes)})` : ''}`}
            </button>
          </>
        )}
      </div>

      {message && <div style={{ marginTop: 10, fontSize: 13, color: BLUE, fontWeight: 600 }}>{message}</div>}

      {items.length > 0 && (
        <div style={{ marginTop: 14, display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 12 }}>
          {items.map(it => {
            const on = selected.has(keyOf(it));
            return (
              <label key={keyOf(it)} style={{
                display: 'flex', gap: 10, alignItems: 'flex-start', cursor: 'pointer', padding: 12, borderRadius: 10,
                border: `2px solid ${on ? BLUE : BLUE_BORDER}`, background: on ? 'rgba(37, 99, 235, 0.22)' : 'rgba(37, 99, 235, 0.06)',
              }}>
                <input type="checkbox" checked={on} onChange={() => toggle(it)} disabled={busy} style={{ marginTop: 3 }} />
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ fontWeight: 700, color: BLUE, wordBreak: 'break-all' }}>
                    {it.label || (it.kind === 'app' ? 'Deleted app' : 'Deleted model')}
                  </div>
                  <div style={{ fontSize: 11, opacity: 0.75, wordBreak: 'break-all' }}>
                    {it.kind === 'app' ? 'App build folder' : 'Model files'} · {it.id}
                  </div>
                  <div style={{ fontSize: 12, marginTop: 4 }}>
                    <b>{formatSize(it.bytes)}</b>
                    {it.modified ? ` · last changed ${new Date(it.modified).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}` : ''}
                  </div>
                </div>
              </label>
            );
          })}
        </div>
      )}

      <ConfirmModal
        isOpen={confirmOpen}
        title="Delete from this PC"
        message={`${selectedItems.length} folder${selectedItems.length === 1 ? '' : 's'} (${formatSize(selectedBytes)}) will be deleted from the disk for good. This cannot be undone.`}
        confirmLabel="Delete"
        onConfirm={doDelete}
        onCancel={() => setConfirmOpen(false)}
      />
    </div>
  );
}
