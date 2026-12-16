// Personal studio data (campaigns, presets, schedule, batch queue), saved as
// JSON on this machine by the backend's /api/studio routes (studio_store.py).
import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch } from './api';

export const newId = () =>
  (typeof crypto !== 'undefined' && crypto.randomUUID)
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

export async function loadStudio(name) {
  const res = await apiFetch(`/api/studio/${name}`);
  if (!res.ok) throw new Error(`Could not load ${name} (${res.status})`);
  const data = await res.json();
  return Array.isArray(data.items) ? data.items : [];
}

export async function saveStudio(name, items) {
  const res = await apiFetch(`/api/studio/${name}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ items }),
  });
  if (!res.ok) throw new Error(`Could not save ${name} (${res.status})`);
}

// [items, update, {loading, error, reload}]. `update` takes the next list or a
// function of the current one, shows it at once and saves it in the
// background (a short debounce, so typing in a field is one save, not twenty).
export function useStudio(name) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const latest = useRef([]);
  const timer = useRef(null);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const got = await loadStudio(name);
      latest.current = got;
      setItems(got);
      setError('');
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [name]);

  useEffect(() => { reload(); }, [reload]);

  const flush = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = null;
    saveStudio(name, latest.current).then(() => setError('')).catch((e) => setError(e.message));
  }, [name]);

  useEffect(() => () => { if (timer.current) flush(); }, [flush]);

  const update = useCallback((next) => {
    const value = typeof next === 'function' ? next(latest.current) : next;
    latest.current = value;
    setItems(value);
    clearTimeout(timer.current);
    timer.current = setTimeout(flush, 400);
  }, [flush]);

  return [items, update, { loading, error, reload }];
}

export const money = (n) =>
  `$${(Number(n) || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

// What one posted clip earns on a CPM campaign: views x rate, nothing under
// the minimum payout, never above the per-clip cap.
export function clipEarnings(views, campaign) {
  if (!campaign) return 0;
  const rate = Number(campaign.ratePer1k) || 0;
  const raw = ((Number(views) || 0) / 1000) * rate;
  const min = Number(campaign.minPayout) || 0;
  const max = Number(campaign.maxPayout) || 0;
  if (raw < min) return 0;
  return max > 0 ? Math.min(raw, max) : raw;
}

export const ACTIVE_PRESET_KEY = 'cs_active_preset';
