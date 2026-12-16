// Campaign presets: a named set of clip-generator settings (length, count,
// layout, hook style) plus the tags a campaign requires, picked in one click
// from the clip generator and the batch queue.
import React, { useState } from 'react';
import { Plus, Trash2, Play } from 'lucide-react';
import { useStudio, newId, ACTIVE_PRESET_KEY } from '../../lib/studio';
import { ScreenHeader, Field, Empty, SaveNote } from './ui';
import { HOOK_STYLES, LAYOUTS, FORMATS } from '../../lib/studioOptions';

const blank = () => ({
  id: newId(),
  name: '',
  campaignId: '',
  targetClips: '',
  clipMinSeconds: '25',
  clipMaxSeconds: '60',
  outputFormat: 'vertical',
  layout: 'auto',
  autoHook: true,
  autoHookStyle: 'pill',
  captionTags: '',
  notes: '',
});

export default function PresetsTab({ onUse }) {
  const [presets, setPresets, meta] = useStudio('presets');
  const [campaigns] = useStudio('campaigns');
  const [openId, setOpenId] = useState(null);

  const patch = (id, fields) =>
    setPresets((list) => list.map((p) => (p.id === id ? { ...p, ...fields } : p)));

  const add = () => {
    const p = blank();
    setPresets((list) => [p, ...list]);
    setOpenId(p.id);
  };

  const remove = (id) => {
    if (!window.confirm('Delete this preset?')) return;
    setPresets((list) => list.filter((p) => p.id !== id));
  };

  const use = (p) => {
    try { localStorage.setItem(ACTIVE_PRESET_KEY, p.id); } catch { /* ignore */ }
    onUse?.(p);
  };

  return (
    <div className="max-w-5xl mx-auto p-4 sm:p-6 md:p-8">
      <ScreenHeader tape="presets" title="campaign presets">
        <SaveNote {...meta} />
        <button onClick={add} className="btn-primary"><Plus size={16} /> new preset</button>
      </ScreenHeader>

      {!meta.loading && presets.length === 0 && (
        <Empty title="no presets yet">
          Save the settings a campaign wants (clip length, layout, hook style, required tags)
          once, then pick the preset in the clip generator or the batch queue.
        </Empty>
      )}

      <div className="space-y-4">
        {presets.map((p) => {
          const open = openId === p.id;
          const camp = campaigns.find((c) => c.id === p.campaignId);
          return (
            <div key={p.id} className="bench">
              <div className="p-4 sm:p-5 flex flex-wrap items-center gap-4">
                <button type="button" onClick={() => setOpenId(open ? null : p.id)} className="flex-1 min-w-[12rem] text-left">
                  <p className="stencil text-xl">{p.name || 'untitled preset'}</p>
                  <p className="text-xs text-muted mt-0.5">
                    {camp ? `for ${camp.name || 'a campaign'}` : 'no campaign'} · {p.clipMinSeconds || 15}–{p.clipMaxSeconds || 60}s
                    · {p.targetClips ? `${p.targetClips} clips` : 'auto count'} · hook {p.autoHook === false ? 'off' : p.autoHookStyle}
                  </p>
                </button>
                <button type="button" onClick={() => use(p)} className="btn-ghost"><Play size={14} /> use in clip generator</button>
              </div>

              {open && (
                <div className="bench-row p-4 sm:p-5 grid grid-cols-1 md:grid-cols-2 gap-4 animate-fade">
                  <Field label="preset name">
                    <input className="input-field" value={p.name} onChange={(e) => patch(p.id, { name: e.target.value })} placeholder="TJR · 30-45s talking head" />
                  </Field>
                  <Field label="campaign">
                    <select className="input-field" value={p.campaignId} onChange={(e) => {
                      const c = campaigns.find((x) => x.id === e.target.value);
                      patch(p.id, { campaignId: e.target.value, ...(c && !p.captionTags ? { captionTags: c.hashtags || '' } : {}) });
                    }}>
                      <option value="">— none —</option>
                      {campaigns.map((c) => <option key={c.id} value={c.id}>{c.name || 'untitled campaign'}</option>)}
                    </select>
                  </Field>
                  <div className="grid grid-cols-3 gap-3 md:col-span-2">
                    <Field label="clips to aim for" hint="blank = AI decides">
                      <input type="number" min="1" max="15" className="input-field" value={p.targetClips} onChange={(e) => patch(p.id, { targetClips: e.target.value })} placeholder="auto" />
                    </Field>
                    <Field label="min length (s)">
                      <input type="number" min="5" max="175" className="input-field" value={p.clipMinSeconds} onChange={(e) => patch(p.id, { clipMinSeconds: e.target.value })} />
                    </Field>
                    <Field label="max length (s)">
                      <input type="number" min="10" max="180" className="input-field" value={p.clipMaxSeconds} onChange={(e) => patch(p.id, { clipMaxSeconds: e.target.value })} />
                    </Field>
                  </div>
                  <Field label="format">
                    <select className="input-field" value={p.outputFormat} onChange={(e) => patch(p.id, { outputFormat: e.target.value })}>
                      {FORMATS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                    </select>
                  </Field>
                  <Field label="layout">
                    <select className="input-field" value={p.layout} onChange={(e) => patch(p.id, { layout: e.target.value })}>
                      {LAYOUTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                    </select>
                  </Field>
                  <Field label="hook title on clips">
                    <div className="flex gap-2">
                      <select className="input-field" value={p.autoHook === false ? 'off' : 'on'} onChange={(e) => patch(p.id, { autoHook: e.target.value === 'on' })}>
                        <option value="on">on</option>
                        <option value="off">off</option>
                      </select>
                      {p.autoHook !== false && (
                        <select className="input-field" value={p.autoHookStyle} onChange={(e) => patch(p.id, { autoHookStyle: e.target.value })}>
                          {HOOK_STYLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                        </select>
                      )}
                    </div>
                  </Field>
                  <Field label="tags to add when posting" hint="copied next to each clip's caption">
                    <input className="input-field" value={p.captionTags} onChange={(e) => patch(p.id, { captionTags: e.target.value })} placeholder="#ad #tjr" />
                  </Field>
                  <Field label="notes" className="md:col-span-2">
                    <textarea rows={3} className="input-field text-sm" value={p.notes} onChange={(e) => patch(p.id, { notes: e.target.value })} placeholder="Only clips about trading psychology. No music." />
                  </Field>
                  <div className="md:col-span-2 flex justify-end">
                    <button type="button" onClick={() => remove(p.id)} className="btn-danger"><Trash2 size={14} /> delete preset</button>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
