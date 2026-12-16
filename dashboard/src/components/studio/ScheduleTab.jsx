// Posting schedule: plan which clip goes out where and when, mark it posted,
// and log its views so the campaign tracker can add up the earnings.
import React, { useMemo, useState } from 'react';
import { Plus, Trash2, ChevronLeft, ChevronRight, ExternalLink } from 'lucide-react';
import { useStudio, newId, money, clipEarnings } from '../../lib/studio';
import { ScreenHeader, Field, SaveNote } from './ui';
import { PLATFORMS } from '../../lib/studioOptions';

const iso = (d) => {
  const z = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
  return z.toISOString().slice(0, 10);
};
const startOfWeek = (d) => {
  const x = new Date(d);
  x.setHours(0, 0, 0, 0);
  x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); // Monday
  return x;
};
const DAY = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];

const blank = (date) => ({
  id: newId(), date, time: '18:00', platform: 'tiktok', account: '',
  campaignId: '', title: '', status: 'planned', postUrl: '', views: '',
});

export default function ScheduleTab() {
  const [posts, setPosts, meta] = useStudio('schedule');
  const [campaigns] = useStudio('campaigns');
  const [week, setWeek] = useState(() => startOfWeek(new Date()));
  const [editId, setEditId] = useState(null);

  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => {
    const d = new Date(week); d.setDate(d.getDate() + i); return d;
  }), [week]);
  const today = iso(new Date());

  const patch = (id, fields) => setPosts((list) => list.map((p) => (p.id === id ? { ...p, ...fields } : p)));
  const add = (date) => { const p = blank(date); setPosts((list) => [...list, p]); setEditId(p.id); };
  const shift = (n) => setWeek((w) => { const x = new Date(w); x.setDate(x.getDate() + 7 * n); return x; });

  const weekPosts = posts.filter((p) => p.date >= iso(days[0]) && p.date <= iso(days[6]));
  const posted = weekPosts.filter((p) => p.status === 'posted');
  const weekEarned = posted.reduce((a, p) => a + clipEarnings(p.views, campaigns.find((c) => c.id === p.campaignId)), 0);
  const editing = posts.find((p) => p.id === editId);
  const platformLabel = (id) => PLATFORMS.find((x) => x.id === id)?.label || id;

  return (
    <div className="max-w-7xl mx-auto p-4 sm:p-6 md:p-8">
      <ScreenHeader tape="schedule" title="posting schedule">
        <SaveNote {...meta} />
        <button onClick={() => add(today)} className="btn-primary"><Plus size={16} /> plan a post</button>
      </ScreenHeader>

      <div className="flex flex-wrap items-center gap-3 mb-4">
        <button onClick={() => shift(-1)} className="btn-quiet"><ChevronLeft size={14} /></button>
        <button onClick={() => setWeek(startOfWeek(new Date()))} className="btn-quiet">this week</button>
        <button onClick={() => shift(1)} className="btn-quiet"><ChevronRight size={14} /></button>
        <span className="readout ml-1">{iso(days[0])} → {iso(days[6])}</span>
        <span className="ml-auto text-xs text-muted">
          {weekPosts.length} planned · {posted.length} posted · <span className="text-brass">{money(weekEarned)}</span> est.
        </span>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-7 gap-3">
        {days.map((d, i) => {
          const key = iso(d);
          const list = weekPosts.filter((p) => p.date === key).sort((a, b) => (a.time || '').localeCompare(b.time || ''));
          return (
            <div key={key} className={`bench p-3 min-h-[10rem] ${key === today ? '!border-[var(--color-accent)]' : ''}`}>
              <div className="flex items-center justify-between mb-2">
                <span className="stencil text-base">{DAY[i]} <span className="font-mono text-xs text-muted">{d.getDate()}</span></span>
                <button onClick={() => add(key)} className="text-muted hover:text-brass" title="add"><Plus size={14} /></button>
              </div>
              <div className="space-y-2">
                {list.map((p) => (
                  <button
                    key={p.id}
                    onClick={() => setEditId(p.id)}
                    className={`w-full text-left p-2 rounded-input border text-xs transition-colors ${p.status === 'posted' ? 'border-[var(--color-accent)] bg-paper3' : p.status === 'skipped' ? 'border-rule opacity-50' : 'border-rule2 hover:border-[var(--color-accent)]'}`}
                  >
                    <span className="font-mono text-muted">{p.time}</span> · {platformLabel(p.platform)}
                    <span className="block text-ink2 truncate">{p.title || 'untitled clip'}</span>
                    {p.status === 'posted' && <span className="block text-brass font-mono">{(Number(p.views) || 0).toLocaleString()} views</span>}
                  </button>
                ))}
              </div>
            </div>
          );
        })}
      </div>

      {editing && (
        <div className="bench mt-6 p-4 sm:p-5 grid grid-cols-1 md:grid-cols-3 gap-4 animate-fade">
          <Field label="clip" className="md:col-span-2">
            <input className="input-field" value={editing.title} onChange={(e) => patch(editing.id, { title: e.target.value })} placeholder="Why Tyler Perry puts his name on everything" />
          </Field>
          <Field label="status">
            <select className="input-field" value={editing.status} onChange={(e) => patch(editing.id, { status: e.target.value })}>
              <option value="planned">planned</option>
              <option value="posted">posted</option>
              <option value="skipped">skipped</option>
            </select>
          </Field>
          <Field label="date">
            <input type="date" className="input-field" value={editing.date} onChange={(e) => patch(editing.id, { date: e.target.value })} />
          </Field>
          <Field label="time">
            <input type="time" className="input-field" value={editing.time} onChange={(e) => patch(editing.id, { time: e.target.value })} />
          </Field>
          <Field label="platform">
            <select className="input-field" value={editing.platform} onChange={(e) => patch(editing.id, { platform: e.target.value })}>
              {PLATFORMS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
            </select>
          </Field>
          <Field label="account">
            <input className="input-field" value={editing.account} onChange={(e) => patch(editing.id, { account: e.target.value })} placeholder="@yourclippage" />
          </Field>
          <Field label="campaign">
            <select className="input-field" value={editing.campaignId} onChange={(e) => patch(editing.id, { campaignId: e.target.value })}>
              <option value="">— none (own page) —</option>
              {campaigns.map((c) => <option key={c.id} value={c.id}>{c.name || 'untitled campaign'}</option>)}
            </select>
          </Field>
          <Field label="views so far" hint={editing.campaignId ? `≈ ${money(clipEarnings(editing.views, campaigns.find((c) => c.id === editing.campaignId)))} on this campaign` : null}>
            <input type="number" min="0" className="input-field" value={editing.views} onChange={(e) => patch(editing.id, { views: e.target.value })} placeholder="0" />
          </Field>
          <Field label="post link" className="md:col-span-2">
            <div className="flex gap-2">
              <input className="input-field" value={editing.postUrl} onChange={(e) => patch(editing.id, { postUrl: e.target.value })} placeholder="https://www.tiktok.com/@…/video/…" />
              {editing.postUrl && <a href={editing.postUrl} target="_blank" rel="noopener noreferrer" className="btn-quiet shrink-0"><ExternalLink size={14} /></a>}
            </div>
          </Field>
          <div className="flex items-end justify-end gap-2">
            <button onClick={() => { setPosts((list) => list.filter((p) => p.id !== editing.id)); setEditId(null); }} className="btn-danger"><Trash2 size={14} /> delete</button>
            <button onClick={() => setEditId(null)} className="btn-ghost">done</button>
          </div>
          <p className="md:col-span-3 text-[11px] text-muted">
            This is your plan and log. To have a clip go out by itself at a set time, use the schedule button on
            the clip (it posts through Upload-Post once your accounts are connected there).
          </p>
        </div>
      )}
    </div>
  );
}
