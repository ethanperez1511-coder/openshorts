// Sources: channels the server watches for new uploads (source_watcher.py).
// A new video that passes the filters is clipped automatically with the
// watcher's preset; everything found is listed here with its job's progress.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Plus, Trash2, RefreshCw, Loader2, FolderOpen, Send, Radio } from 'lucide-react';
import { apiFetch } from '../../lib/api';
import { useStudio, newId, loadStudio } from '../../lib/studio';
import { ScreenHeader, Field, Empty, SaveNote } from './ui';

const DEFAULT_SKIP = 'stake, gambling, casino, slots, roulette, blackjack';

const blank = (presetId = '') => ({
  id: newId(), name: '', type: 'youtube', channel: '', presetId, enabled: true,
  autoStart: true, skipWords: DEFAULT_SKIP, needWords: '', maxMinutes: '', firstMinutes: '60',
  includeShorts: false, backfill: 0,
});

const STATUS = {
  submitted: ['clipping', 'tape tape-orange'], processing: ['clipping', 'tape tape-orange'],
  queued: ['in line', 'tape tape-orange'], completed: ['clips ready', 'tape'],
  failed: ['failed', 'badge-danger'], error: ['failed', 'badge-danger'],
  found: ['found', 'tape tape-cream'], skipped: ['skipped', 'readout'], sent: ['in batch', 'tape tape-cream'],
};

const ago = (iso) => {
  if (!iso) return 'never';
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 90) return 'just now';
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
};

export default function SourcesTab({ onOpenJob }) {
  const [watchers, setWatchers, meta] = useStudio('watchers');
  const [presets] = useStudio('presets');
  const [, setBatch] = useStudio('batch');
  const [state, setState] = useState([]);
  const [server, setServer] = useState(null);
  const [checking, setChecking] = useState(false);
  const [openId, setOpenId] = useState(null);
  const [jobStatus, setJobStatus] = useState({});
  const [sentIds, setSentIds] = useState({});

  const reloadState = useCallback(async () => {
    try { setState(await loadStudio('watch_state')); } catch { /* shown via meta */ }
  }, []);

  useEffect(() => {
    reloadState();
    apiFetch('/api/studio-watch/status').then((r) => (r.ok ? r.json() : null)).then(setServer).catch(() => {});
    const t = setInterval(reloadState, 60000);
    return () => clearInterval(t);
  }, [reloadState]);

  // follow the jobs the watcher started
  const liveJobs = useMemo(() => state.flatMap((s) => (s.finds || []))
    .filter((f) => f.jobId && !['completed', 'failed'].includes(jobStatus[f.jobId]))
    .map((f) => f.jobId), [state, jobStatus]);
  useEffect(() => {
    if (!liveJobs.length) return undefined;
    const tick = async () => {
      for (const id of liveJobs) {
        try {
          const r = await apiFetch(`/api/status/${id}`);
          const st = r.status === 404 ? 'failed' : r.ok ? (await r.json()).status : null;
          if (st) setJobStatus((m) => (m[id] === st ? m : { ...m, [id]: st }));
        } catch { /* next tick */ }
      }
    };
    tick();
    const t = setInterval(tick, 20000);
    return () => clearInterval(t);
  }, [liveJobs.join(',')]); // eslint-disable-line react-hooks/exhaustive-deps

  const patch = (id, f) => setWatchers((l) => l.map((w) => (w.id === id ? { ...w, ...f } : w)));
  const tjrPreset = presets.find((p) => /tjr/i.test(p.name || ''))?.id || '';
  const add = () => { const w = blank(tjrPreset); setWatchers((l) => [w, ...l]); setOpenId(w.id); };
  const addTjr = () => setWatchers((l) => [
    { ...blank(tjrPreset), name: 'TJR · YouTube (TJRTrades)', channel: 'UCGHBUXjDCeiIXNdKR0HUZnA' },
    { ...blank(tjrPreset), name: 'TJR · YouTube (TRichesTrades)', channel: '@TRichesTrades' },
    { ...blank(tjrPreset), name: 'TJR · Kick streams', type: 'kick', channel: 'tjr' },
    ...l,
  ]);

  const checkNow = async () => {
    setChecking(true);
    try { await apiFetch('/api/studio-watch/check', { method: 'POST' }); } catch { /* shown below */ }
    await reloadState();
    setChecking(false);
  };

  const sendToBatch = (f) => {
    setBatch((l) => [...l, { id: newId(), url: f.url, presetId: f.presetId || '', status: 'waiting', addedAt: new Date().toISOString(), title: f.title }]);
    setSentIds((m) => ({ ...m, [f.id]: true }));
  };

  const finds = useMemo(() => state
    .flatMap((s) => (s.finds || []).map((f) => ({ ...f, watcher: watchers.find((w) => w.id === s.id)?.name || '' })))
    .sort((a, b) => (b.foundAt || '').localeCompare(a.foundAt || '')).slice(0, 30), [state, watchers]);

  return (
    <div className="max-w-6xl mx-auto p-4 sm:p-6 md:p-8">
      <ScreenHeader tape="sources" title="auto-finder">
        <SaveNote {...meta} />
        <button onClick={checkNow} disabled={checking} className="btn-ghost">
          {checking ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} check now
        </button>
        <button onClick={add} className="btn-primary"><Plus size={16} /> add source</button>
      </ScreenHeader>

      {server && (!server.enabled || !server.serverKey) && (
        <div className="bench p-4 mb-6 text-sm text-ink2 space-y-1">
          {!server.enabled && <p>⚠️ The watcher is off. Add <span className="font-mono text-brass">WATCH_ENABLED=1</span> to your .env and restart the backend.</p>}
          {!server.serverKey && <p>⚠️ No Gemini key on the server, so new videos are only listed, not clipped. Add <span className="font-mono text-brass">GEMINI_API_KEY=…</span> to your .env and restart.</p>}
        </div>
      )}
      {server?.enabled && server?.serverKey && (
        <p className="text-xs text-muted mb-6">Checking every {server.intervalMinutes} minutes. New videos that pass your filters start clipping on their own.</p>
      )}

      {!meta.loading && watchers.length === 0 && (
        <Empty title="no sources yet">
          <p>Add a YouTube channel or a Kick channel, or start with TJR&apos;s.</p>
          <button onClick={addTjr} className="btn-primary mt-4">add TJR&apos;s YouTube + Kick</button>
        </Empty>
      )}

      <div className="space-y-4 mb-10">
        {watchers.map((w) => {
          const st = state.find((s) => s.id === w.id) || {};
          const open = openId === w.id;
          return (
            <div key={w.id} className="bench">
              <div className="p-4 sm:p-5 flex flex-wrap items-center gap-4">
                <button type="button" onClick={() => setOpenId(open ? null : w.id)} className="flex-1 min-w-[14rem] text-left">
                  <p className="stencil text-xl">{w.name || w.channel || 'untitled source'}</p>
                  <p className="text-xs text-muted mt-0.5">
                    {w.type === 'kick' ? 'Kick' : 'YouTube'} · {w.channel || 'no channel set'} · checked {ago(st.lastChecked)}
                    {st.lastError ? <span className="text-danger"> · {st.lastError}</span> : null}
                  </p>
                </button>
                {st.live && <span className="tape tape-orange inline-flex items-center gap-1"><Radio size={12} /> live now</span>}
                <span className={w.enabled ? (w.autoStart ? 'tape' : 'tape tape-cream') : 'readout'}>
                  {w.enabled ? (w.autoStart ? 'auto-clip' : 'list only') : 'paused'}
                </span>
              </div>
              {open && (
                <div className="bench-row p-4 sm:p-5 grid grid-cols-1 md:grid-cols-3 gap-4 animate-fade">
                  <Field label="name"><input className="input-field" value={w.name} onChange={(e) => patch(w.id, { name: e.target.value })} placeholder="TJR · Kick streams" /></Field>
                  <Field label="platform">
                    <select className="input-field" value={w.type} onChange={(e) => patch(w.id, { type: e.target.value })}>
                      <option value="youtube">YouTube channel</option><option value="kick">Kick channel</option>
                    </select>
                  </Field>
                  <Field label={w.type === 'kick' ? 'kick channel' : 'youtube channel'} hint={w.type === 'kick' ? 'e.g. tjr or kick.com/tjr' : 'e.g. @TJRTrades or a channel link'}>
                    <input className="input-field" value={w.channel} onChange={(e) => patch(w.id, { channel: e.target.value })} />
                  </Field>
                  <Field label="preset">
                    <select className="input-field" value={w.presetId} onChange={(e) => patch(w.id, { presetId: e.target.value })}>
                      <option value="">— default settings —</option>
                      {presets.map((p) => <option key={p.id} value={p.id}>{p.name || 'untitled preset'}</option>)}
                    </select>
                  </Field>
                  <Field label="when something new drops">
                    <select className="input-field" value={w.autoStart ? 'auto' : 'list'} onChange={(e) => patch(w.id, { autoStart: e.target.value === 'auto' })}>
                      <option value="auto">clip it automatically</option><option value="list">just list it here</option>
                    </select>
                  </Field>
                  <Field label="status">
                    <select className="input-field" value={w.enabled ? 'on' : 'off'} onChange={(e) => patch(w.id, { enabled: e.target.value === 'on' })}>
                      <option value="on">watching</option><option value="off">paused</option>
                    </select>
                  </Field>
                  <Field label="skip videos whose title has" hint="whole words, comma separated" className="md:col-span-2">
                    <input className="input-field" value={w.skipWords ?? DEFAULT_SKIP} onChange={(e) => patch(w.id, { skipWords: e.target.value })} />
                  </Field>
                  <Field label="only titles with (optional)">
                    <input className="input-field" value={w.needWords} onChange={(e) => patch(w.id, { needWords: e.target.value })} placeholder="podcast, interview" />
                  </Field>
                  <Field label="clip only the first … min" hint="keeps long streams fast on the Mac; blank = whole video">
                    <input type="number" min="5" className="input-field" value={w.firstMinutes} onChange={(e) => patch(w.id, { firstMinutes: e.target.value })} />
                  </Field>
                  <Field label="skip videos longer than … min" hint="Kick only (YouTube's feed has no length)">
                    <input type="number" min="1" className="input-field" value={w.maxMinutes} onChange={(e) => patch(w.id, { maxMinutes: e.target.value })} placeholder="no limit" />
                  </Field>
                  <Field label="on first check, also clip the newest…" hint="0 = only what's posted from now on">
                    <input type="number" min="0" max="5" className="input-field" value={w.backfill} onChange={(e) => patch(w.id, { backfill: Number(e.target.value) || 0 })} />
                  </Field>
                  <label className="flex items-center gap-2 text-xs text-ink2 md:col-span-2">
                    <input type="checkbox" checked={!!w.includeShorts} onChange={(e) => patch(w.id, { includeShorts: e.target.checked })} className="w-4 h-4 accent-[var(--color-accent)]" />
                    also clip their YouTube Shorts (usually not worth it)
                  </label>
                  <div className="flex justify-end">
                    <button onClick={() => setWatchers((l) => l.filter((x) => x.id !== w.id))} className="btn-danger"><Trash2 size={14} /> remove</button>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>

      <h2 className="stencil text-2xl mb-4">latest finds</h2>
      {finds.length === 0 && <p className="text-sm text-muted">Nothing new yet. The first check only remembers what&apos;s already posted; new uploads show up here.</p>}
      <div className="space-y-3">
        {finds.map((f) => {
          const live = f.jobId ? (jobStatus[f.jobId] || f.status) : (sentIds[f.id] ? 'sent' : f.status);
          const [label, cls] = STATUS[live] || [live, 'tape tape-cream'];
          return (
            <div key={`${f.id}-${f.foundAt}`} className="bench p-4 flex flex-wrap items-center gap-3">
              <span className={cls}>{label}</span>
              <div className="flex-1 min-w-[14rem]">
                <p className="text-sm text-ink truncate">{f.title || f.url}</p>
                <p className="text-[11px] text-muted mt-0.5">
                  {f.watcher} · found {ago(f.foundAt)}{f.minutes ? ` · ${Math.round(f.minutes)} min` : ''}{f.reason ? ` · ${f.reason}` : ''}
                </p>
              </div>
              {live === 'completed' && <button onClick={() => onOpenJob?.(f.jobId)} className="btn-ghost !py-2"><FolderOpen size={14} /> open clips</button>}
              {!f.jobId && !sentIds[f.id] && (f.status === 'found' || f.status === 'skipped' || f.status === 'error') && (
                <button onClick={() => sendToBatch(f)} className="btn-quiet"><Send size={14} /> {f.status === 'skipped' ? 'clip anyway' : 'send to batch'}</button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
