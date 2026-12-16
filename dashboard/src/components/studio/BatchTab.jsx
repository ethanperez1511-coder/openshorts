// Batch queue: paste many links, pick a preset, and every video is sent to
// the clipper. The backend runs them one at a time (MAX_CONCURRENT_JOBS=1 on
// a laptop) and this screen follows each job until its clips are ready.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Plus, Trash2, Play, Loader2, FolderOpen, RotateCcw } from 'lucide-react';
import { apiFetch } from '../../lib/api';
import { useStudio, newId } from '../../lib/studio';
import { presetToProcess } from '../../lib/studioOptions';
import { ScreenHeader, Field, Empty, SaveNote } from './ui';

const LIVE = ['submitted', 'queued', 'processing'];
const LABEL = {
  waiting: ['waiting', 'tape tape-cream'],
  submitted: ['sent', 'tape tape-cream'],
  queued: ['in line', 'tape tape-orange'],
  processing: ['chopping…', 'tape tape-orange'],
  done: ['done', 'tape'],
  lowq: ['low quality', 'tape tape-orange'],
  error: ['failed', 'badge-danger'],
  expired: ['expired', 'badge-danger'],
};

function processBody(url, preset, force = false) {
  const p = presetToProcess(preset);
  const body = {
    url,
    acknowledged: true,
    output_format: p.outputFormat || 'vertical',
    force_low_quality: force,
    target_clips: p.targetClips || null,
    clip_min_seconds: p.clipMinSeconds || null,
    clip_max_seconds: p.clipMaxSeconds || null,
    auto_hook: p.autoHook === false ? '0' : '1',
    auto_hook_style: p.autoHook === false ? null : (p.autoHookStyle || 'pill'),
    layouts: p.layout && p.layout !== 'auto' ? p.layout : null,
  };
  return JSON.stringify(Object.fromEntries(Object.entries(body).filter(([, v]) => v != null)));
}

export default function BatchTab({ apiKey, onOpenJob }) {
  const [items, setItems, meta] = useStudio('batch');
  const [presets] = useStudio('presets');
  const [links, setLinks] = useState('');
  const [presetId, setPresetId] = useState('');
  const [ack, setAck] = useState(false);
  const [sending, setSending] = useState(false);
  const itemsRef = useRef(items);
  itemsRef.current = items;

  const patch = (id, fields) => setItems((list) => list.map((i) => (i.id === id ? { ...i, ...fields } : i)));

  const parsed = useMemo(
    () => links.split(/\s+/).map((s) => s.trim()).filter((s) => /^https?:\/\//i.test(s)),
    [links],
  );

  const add = () => {
    if (!parsed.length || !ack) return;
    const now = new Date().toISOString();
    setItems((list) => [...list, ...parsed.map((url) => ({ id: newId(), url, presetId, status: 'waiting', addedAt: now }))]);
    setLinks('');
  };

  const send = async (item, force = false) => {
    const preset = presets.find((p) => p.id === item.presetId);
    const headers = { 'Content-Type': 'application/json', ...(apiKey ? { 'X-Gemini-Key': apiKey } : {}) };
    try {
      const res = await apiFetch('/api/process', { method: 'POST', headers, body: processBody(item.url, preset, force) });
      if (!res.ok) throw new Error((await res.text()).slice(0, 200) || `HTTP ${res.status}`);
      const data = await res.json();
      if (data.needs_confirmation) { patch(item.id, { status: 'lowq', error: 'Below the usual quality. Clip anyway?' }); return; }
      patch(item.id, { status: 'submitted', jobId: data.job_id, error: '', sentAt: new Date().toISOString() });
    } catch (e) {
      patch(item.id, { status: 'error', error: e.message });
    }
  };

  const startAll = async () => {
    setSending(true);
    for (const item of itemsRef.current.filter((i) => i.status === 'waiting')) {
      await send(item);
    }
    setSending(false);
  };

  // Follow every live job while this screen is open (the jobs themselves keep
  // running on the server either way).
  useEffect(() => {
    const tick = async () => {
      for (const item of itemsRef.current.filter((i) => LIVE.includes(i.status) && i.jobId)) {
        try {
          const res = await apiFetch(`/api/status/${item.jobId}`);
          if (res.status === 404) { patch(item.id, { status: 'expired' }); continue; }
          if (!res.ok) continue;
          const data = await res.json();
          if (data.status === 'completed') patch(item.id, { status: 'done', clips: data.result?.clips?.length ?? null, doneAt: new Date().toISOString() });
          else if (data.status === 'failed') patch(item.id, { status: 'error', error: (data.logs || []).slice(-1)[0] || 'job failed' });
          else if (data.status === 'queued') patch(item.id, { status: 'queued', position: data.queue?.position ?? null });
          else if (data.status !== item.status) patch(item.id, { status: 'processing' });
        } catch { /* try again next tick */ }
      }
    };
    tick();
    const t = setInterval(tick, 15000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meta.loading]);

  const waiting = items.filter((i) => i.status === 'waiting').length;
  const presetName = (id) => presets.find((p) => p.id === id)?.name || 'no preset';

  return (
    <div className="max-w-5xl mx-auto p-4 sm:p-6 md:p-8">
      <ScreenHeader tape="batch" title="batch queue">
        <SaveNote {...meta} />
        <button onClick={startAll} disabled={!waiting || sending} className="btn-primary">
          {sending ? <Loader2 size={16} className="animate-spin" /> : <Play size={16} />}
          {waiting ? `chop ${waiting} video${waiting > 1 ? 's' : ''}` : 'nothing waiting'}
        </button>
      </ScreenHeader>

      <div className="bench p-4 sm:p-5 mb-6 grid grid-cols-1 md:grid-cols-3 gap-4">
        <Field label={`links (${parsed.length} found)`} hint="one per line: YouTube, Twitch, Kick…" className="md:col-span-2">
          <textarea rows={5} className="input-field font-mono text-xs" value={links} onChange={(e) => setLinks(e.target.value)} placeholder={'https://www.youtube.com/watch?v=…\nhttps://www.youtube.com/watch?v=…'} />
        </Field>
        <div className="space-y-4">
          <Field label="preset">
            <select className="input-field" value={presetId} onChange={(e) => setPresetId(e.target.value)}>
              <option value="">— default settings —</option>
              {presets.map((p) => <option key={p.id} value={p.id}>{p.name || 'untitled preset'}</option>)}
            </select>
          </Field>
          <label className="flex items-start gap-2 text-xs text-muted cursor-pointer select-none">
            <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} className="mt-0.5 w-4 h-4 accent-[var(--color-accent)]" />
            <span>I have the rights or campaign permission to clip these videos.</span>
          </label>
          <button type="button" onClick={add} disabled={!parsed.length || !ack} className="btn-ghost w-full"><Plus size={14} /> add to queue</button>
        </div>
      </div>

      <p className="text-xs text-muted mb-4">
        Videos run one at a time. Keep the Mac plugged in and awake; each one takes about as long as the video.
        Finished jobs stay for 7 days.
      </p>

      {!meta.loading && items.length === 0 && (
        <Empty title="queue's empty">Paste a few links above, pick a preset, and hit chop. Good for running overnight.</Empty>
      )}

      <div className="space-y-3">
        {[...items].reverse().map((i) => {
          const [label, cls] = LABEL[i.status] || [i.status, 'tape tape-cream'];
          return (
            <div key={i.id} className="bench p-4 flex flex-wrap items-center gap-3">
              <span className={cls}>{label}{i.status === 'queued' && i.position ? ` #${i.position}` : ''}</span>
              <div className="flex-1 min-w-[14rem]">
                <p className="font-mono text-xs text-ink2 truncate">{i.url}</p>
                <p className="text-[11px] text-muted mt-0.5">
                  {presetName(i.presetId)}{i.clips != null ? ` · ${i.clips} clips` : ''}{i.error ? ` · ${i.error}` : ''}
                </p>
              </div>
              {i.status === 'done' && (
                <button type="button" onClick={() => onOpenJob?.(i.jobId)} className="btn-ghost !py-2"><FolderOpen size={14} /> open clips</button>
              )}
              {i.status === 'lowq' && (
                <button type="button" onClick={() => send(i, true)} className="btn-ghost !py-2">clip anyway</button>
              )}
              {(i.status === 'error' || i.status === 'expired') && (
                <button type="button" onClick={() => patch(i.id, { status: 'waiting', error: '', jobId: null })} className="btn-quiet"><RotateCcw size={14} /> retry</button>
              )}
              <button type="button" onClick={() => setItems((list) => list.filter((x) => x.id !== i.id))} className="btn-quiet" title="remove from list"><Trash2 size={14} /></button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
