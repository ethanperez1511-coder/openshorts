// Brain: what the Clip Brain has learned (BRAIN.md), how our own posts are
// doing (WEEKLY.md), and the post tracker's state. Read-only: the work runs
// in the backend (clip_brain/).
import React, { useCallback, useEffect, useState } from 'react';
import { Loader2, RefreshCw } from 'lucide-react';
import { apiFetch } from '../../lib/api';
import { ScreenHeader, Stat, Empty } from './ui';

// Just enough Markdown for the Brain's own reports: headings, bullets,
// tables, **bold**, `code`, _italic_ and [links](url).
function inline(text, key) {
  const parts = [];
  const re = /(\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\)|`[^`]+`|_[^_]+_)/g;
  let last = 0;
  let m;
  let i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    const t = m[0];
    if (t.startsWith('**')) parts.push(<strong key={`${key}-${i}`}>{t.slice(2, -2)}</strong>);
    else if (t.startsWith('`')) parts.push(<code key={`${key}-${i}`} className="font-mono text-xs">{t.slice(1, -1)}</code>);
    else if (t.startsWith('_')) parts.push(<em key={`${key}-${i}`}>{t.slice(1, -1)}</em>);
    else {
      const lm = /\[([^\]]+)\]\(([^)]+)\)/.exec(t);
      const safe = /^https?:\/\//.test(lm[2]) ? lm[2] : '#';
      parts.push(<a key={`${key}-${i}`} href={safe} target="_blank" rel="noopener noreferrer" className="underline">{lm[1]}</a>);
    }
    last = m.index + t.length;
    i += 1;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

function Markdown({ text }) {
  const lines = (text || '').split('\n');
  const out = [];
  for (let n = 0; n < lines.length; n += 1) {
    const line = lines[n];
    if (line.startsWith('|')) {
      const rows = [];
      while (n < lines.length && lines[n].startsWith('|')) { rows.push(lines[n]); n += 1; }
      n -= 1;
      const cells = rows.filter((r) => !/^\|[-| ]+\|$/.test(r))
        .map((r) => r.slice(1, -1).split('|').map((c) => c.trim()));
      out.push(
        <div key={n} className="overflow-x-auto my-3">
          <table className="text-xs w-full">
            <tbody>{cells.map((r, ri) => (
              <tr key={ri} className={ri === 0 ? 'font-bold' : ''}>
                {r.map((c, ci) => <td key={ci} className="pr-3 py-1 align-top">{inline(c, `${n}-${ri}-${ci}`)}</td>)}
              </tr>))}
            </tbody>
          </table>
        </div>,
      );
    } else if (line.startsWith('# ')) out.push(<h2 key={n} className="stencil text-2xl mt-2 mb-2">{inline(line.slice(2), n)}</h2>);
    else if (line.startsWith('## ')) out.push(<h3 key={n} className="font-bold text-lg mt-5 mb-2">{inline(line.slice(3), n)}</h3>);
    else if (line.startsWith('  - ')) out.push(<p key={n} className="text-xs text-muted ml-6 break-words">{inline(line.slice(4), n)}</p>);
    else if (line.startsWith('- ')) out.push(<p key={n} className="text-sm ml-2 mt-1 break-words">• {inline(line.slice(2), n)}</p>);
    else if (line.trim()) out.push(<p key={n} className="text-sm my-1 break-words">{inline(line, n)}</p>);
  }
  return <div>{out}</div>;
}

export default function BrainTab() {
  const [data, setData] = useState(null);
  const [view, setView] = useState('weekly');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      const r = await apiFetch('/api/brain');
      if (!r.ok) throw new Error(`${r.status}`);
      setData(await r.json());
    } catch (e) { setError(`Could not load the Brain (${e.message})`); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const trackNow = async () => {
    setBusy(true);
    try { await apiFetch('/api/brain/track', { method: 'POST' }); await load(); } catch { /* shown below */ }
    setBusy(false);
  };

  const c = data?.counts || {};
  return (
    <div className="max-w-5xl mx-auto p-4 sm:p-8">
      <ScreenHeader tape="evidence, not vibes" title="Brain">
        <button type="button" className="btn-quiet" onClick={trackNow} disabled={busy}>
          {busy ? <Loader2 className="animate-spin" size={14} /> : <RefreshCw size={14} />} Check my posts now
        </button>
      </ScreenHeader>
      {error && <p className="text-red-300 text-sm mb-4">{error}</p>}
      {data && (
        <>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-6">
            <Stat label="clips studied" value={c['shorts opened'] ?? 0} />
            <Stat label="matched to source" value={c.matched ?? 0} />
            <Stat label="labelled" value={c.labelled ?? 0} />
            <Stat label="my posts tracked" value={c['our posts tracked'] ?? 0} accent />
          </div>
          <div className="flex gap-2 mb-4">
            <button type="button" className={view === 'weekly' ? 'btn-primary' : 'btn-ghost'} onClick={() => setView('weekly')}>My posts</button>
            <button type="button" className={view === 'brain' ? 'btn-primary' : 'btn-ghost'} onClick={() => setView('brain')}>What wins</button>
          </div>
          <div className="bench p-5">
            {view === 'weekly'
              ? (data.weekly_md ? <Markdown text={data.weekly_md} /> : <Empty title="No report yet">Mark a post as posted in the Schedule tab and paste its link.</Empty>)
              : (data.brain_md ? <Markdown text={data.brain_md} /> : <Empty title="Nothing learned yet">Run the Brain's collection first.</Empty>)}
          </div>
          {data.tracker?.last_error && <p className="text-xs text-red-300 mt-3">Tracker: {data.tracker.last_error}</p>}
        </>
      )}
    </div>
  );
}
