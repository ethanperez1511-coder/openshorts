// Campaign tracker: every clipping campaign joined, its pay terms and rules,
// and what the posts logged in the schedule have earned against it.
import React, { useMemo, useState } from 'react';
import { Plus, Trash2, ExternalLink, Copy, Check } from 'lucide-react';
import { useStudio, newId, money, clipEarnings } from '../../lib/studio';
import { ScreenHeader, Field, Stat, Empty, SaveNote } from './ui';
import { PLATFORMS } from '../../lib/studioOptions';

const STATUSES = ['active', 'paused', 'ended'];

const blank = () => ({
  id: newId(),
  name: '',
  agency: '',
  url: '',
  ratePer1k: '',
  minPayout: '',
  maxPayout: '',
  platforms: ['tiktok', 'youtube'],
  status: 'active',
  hashtags: '',
  rules: '',
  sourceLinks: '',
  joinedAt: new Date().toISOString().slice(0, 10),
});

export default function CampaignsTab() {
  const [campaigns, setCampaigns, meta] = useStudio('campaigns');
  const [schedule] = useStudio('schedule');
  const [openId, setOpenId] = useState(null);
  const [copied, setCopied] = useState('');

  const stats = useMemo(() => {
    const byCampaign = {};
    for (const c of campaigns) byCampaign[c.id] = { posts: 0, views: 0, earned: 0 };
    for (const p of schedule) {
      const c = campaigns.find((x) => x.id === p.campaignId);
      if (!c || p.status !== 'posted') continue;
      const s = byCampaign[c.id];
      s.posts += 1;
      s.views += Number(p.views) || 0;
      s.earned += clipEarnings(p.views, c);
    }
    return byCampaign;
  }, [campaigns, schedule]);

  const totals = useMemo(() => {
    const vals = Object.values(stats);
    return {
      active: campaigns.filter((c) => c.status === 'active').length,
      posts: vals.reduce((a, s) => a + s.posts, 0),
      views: vals.reduce((a, s) => a + s.views, 0),
      earned: vals.reduce((a, s) => a + s.earned, 0),
    };
  }, [stats, campaigns]);

  const patch = (id, fields) =>
    setCampaigns((list) => list.map((c) => (c.id === id ? { ...c, ...fields } : c)));

  const add = () => {
    const c = blank();
    setCampaigns((list) => [c, ...list]);
    setOpenId(c.id);
  };

  const remove = (id) => {
    if (!window.confirm('Delete this campaign from the tracker? (Your posts in the schedule stay.)')) return;
    setCampaigns((list) => list.filter((c) => c.id !== id));
    if (openId === id) setOpenId(null);
  };

  const copy = async (text, key) => {
    try { await navigator.clipboard.writeText(text); setCopied(key); setTimeout(() => setCopied(''), 1500); } catch { /* ignore */ }
  };

  return (
    <div className="max-w-6xl mx-auto p-4 sm:p-6 md:p-8">
      <ScreenHeader tape="campaigns" title="campaign tracker">
        <SaveNote {...meta} />
        <button onClick={add} className="btn-primary"><Plus size={16} /> add campaign</button>
      </ScreenHeader>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-8">
        <Stat label="active campaigns" value={totals.active} />
        <Stat label="clips posted" value={totals.posts} />
        <Stat label="views logged" value={totals.views.toLocaleString()} />
        <Stat label="est. earned" value={money(totals.earned)} accent />
      </div>

      {!meta.loading && campaigns.length === 0 && (
        <Empty title="no campaigns yet">
          Join a campaign on Content Rewards, then add it here with its pay rate and rules.
          Log your posts in the schedule and this page adds up what you&apos;ve earned.
        </Empty>
      )}

      <div className="space-y-4">
        {campaigns.map((c) => {
          const s = stats[c.id] || { posts: 0, views: 0, earned: 0 };
          const open = openId === c.id;
          const rate = Number(c.ratePer1k) || 0;
          const viewsForMin = rate > 0 && Number(c.minPayout) > 0
            ? Math.ceil((Number(c.minPayout) / rate) * 1000) : null;
          return (
            <div key={c.id} className="bench">
              <button
                type="button"
                onClick={() => setOpenId(open ? null : c.id)}
                className="w-full text-left p-4 sm:p-5 flex flex-wrap items-center gap-x-6 gap-y-2"
              >
                <div className="flex-1 min-w-[12rem]">
                  <p className="stencil text-xl">{c.name || 'untitled campaign'}</p>
                  <p className="text-xs text-muted mt-0.5">{c.agency || 'no agency set'} · joined {c.joinedAt || '—'}</p>
                </div>
                <span className={c.status === 'active' ? 'tape' : c.status === 'paused' ? 'tape tape-orange' : 'tape tape-cream'}>{c.status}</span>
                <div className="text-right">
                  <p className="readout">per 1k views</p>
                  <p className="text-ink font-mono">{rate ? money(rate) : '—'}</p>
                </div>
                <div className="text-right">
                  <p className="readout">posts / views</p>
                  <p className="text-ink font-mono">{s.posts} / {s.views.toLocaleString()}</p>
                </div>
                <div className="text-right">
                  <p className="readout">est. earned</p>
                  <p className="text-brass font-mono">{money(s.earned)}</p>
                </div>
              </button>

              {open && (
                <div className="bench-row p-4 sm:p-5 grid grid-cols-1 md:grid-cols-2 gap-4 animate-fade">
                  <Field label="campaign name">
                    <input className="input-field" value={c.name} onChange={(e) => patch(c.id, { name: e.target.value })} placeholder="CoreBoys x Gentle Monster" />
                  </Field>
                  <Field label="run by (agency / brand)">
                    <input className="input-field" value={c.agency} onChange={(e) => patch(c.id, { agency: e.target.value })} placeholder="Clip Farm" />
                  </Field>
                  <Field label="campaign link">
                    <div className="flex gap-2">
                      <input className="input-field" value={c.url} onChange={(e) => patch(c.id, { url: e.target.value })} placeholder="https://contentrewards.com/c/campaigns/…" />
                      {c.url && <a href={c.url} target="_blank" rel="noopener noreferrer" className="btn-quiet shrink-0" title="open"><ExternalLink size={14} /></a>}
                    </div>
                  </Field>
                  <Field label="status">
                    <select className="input-field" value={c.status} onChange={(e) => patch(c.id, { status: e.target.value })}>
                      {STATUSES.map((s2) => <option key={s2} value={s2}>{s2}</option>)}
                    </select>
                  </Field>
                  <div className="grid grid-cols-3 gap-3 md:col-span-2">
                    <Field label="$ per 1k views">
                      <input type="number" step="0.01" min="0" className="input-field" value={c.ratePer1k} onChange={(e) => patch(c.id, { ratePer1k: e.target.value })} placeholder="1.25" />
                    </Field>
                    <Field label="min payout $" hint={viewsForMin ? `a clip needs ${viewsForMin.toLocaleString()} views to pay` : null}>
                      <input type="number" step="0.01" min="0" className="input-field" value={c.minPayout} onChange={(e) => patch(c.id, { minPayout: e.target.value })} placeholder="2.50" />
                    </Field>
                    <Field label="max per clip $">
                      <input type="number" step="1" min="0" className="input-field" value={c.maxPayout} onChange={(e) => patch(c.id, { maxPayout: e.target.value })} placeholder="750" />
                    </Field>
                  </div>
                  <Field label="platforms" className="md:col-span-2">
                    <div className="flex flex-wrap gap-2">
                      {PLATFORMS.map((p) => {
                        const on = (c.platforms || []).includes(p.id);
                        return (
                          <button
                            type="button"
                            key={p.id}
                            onClick={() => patch(c.id, { platforms: on ? c.platforms.filter((x) => x !== p.id) : [...(c.platforms || []), p.id] })}
                            className={on ? 'tape' : 'btn-quiet !py-1 !px-3 text-xs'}
                          >{p.label}</button>
                        );
                      })}
                    </div>
                  </Field>
                  <Field label="required hashtags / tags">
                    <div className="flex gap-2">
                      <input className="input-field" value={c.hashtags} onChange={(e) => patch(c.id, { hashtags: e.target.value })} placeholder="#ad #gentlemonster @coreboys" />
                      {c.hashtags && (
                        <button type="button" onClick={() => copy(c.hashtags, `h-${c.id}`)} className="btn-quiet shrink-0" title="copy">
                          {copied === `h-${c.id}` ? <Check size={14} /> : <Copy size={14} />}
                        </button>
                      )}
                    </div>
                  </Field>
                  <Field label="joined on">
                    <input type="date" className="input-field" value={c.joinedAt} onChange={(e) => patch(c.id, { joinedAt: e.target.value })} />
                  </Field>
                  <Field label="videos you're allowed to clip (one link per line)" className="md:col-span-2">
                    <textarea rows={3} className="input-field font-mono text-xs" value={c.sourceLinks} onChange={(e) => patch(c.id, { sourceLinks: e.target.value })} placeholder="https://www.youtube.com/@TJRTrades" />
                  </Field>
                  <Field label="rules (paste them from the campaign page)" className="md:col-span-2">
                    <textarea rows={5} className="input-field text-sm" value={c.rules} onChange={(e) => patch(c.id, { rules: e.target.value })} placeholder="Length, disclosure, what's banned…" />
                  </Field>
                  <div className="md:col-span-2 flex justify-end">
                    <button type="button" onClick={() => remove(c.id)} className="btn-danger"><Trash2 size={14} /> delete campaign</button>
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
