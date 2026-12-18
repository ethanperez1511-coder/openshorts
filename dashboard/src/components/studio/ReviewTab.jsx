// Review: the paper edits a job is waiting on (paper_edit.py, PAPER_EDIT=1).
// Each candidate shows what it says, how it ranks, what the Clip Brain has
// proven about clips like it, and a preview cut straight from the source.
// Only the clips you approve get rendered.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { CheckCircle2, Circle, Loader2, Play, RefreshCw, Send, Brain } from 'lucide-react';
import { apiFetch } from '../../lib/api';
import { getApiUrl } from '../../config';
import { ScreenHeader, Empty } from './ui';

const secs = (s) => `${Math.round(s)}s`;
const clock = (s) => {
  const m = Math.floor(s / 60);
  return `${m}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
};

function Preview({ src, start, end }) {
  const ref = useRef(null);
  useEffect(() => {
    const v = ref.current;
    if (!v) return undefined;
    const go = () => { v.currentTime = start; v.play().catch(() => {}); };
    const stop = () => { if (v.currentTime >= end) v.pause(); };
    v.addEventListener('loadedmetadata', go);
    v.addEventListener('timeupdate', stop);
    return () => { v.removeEventListener('loadedmetadata', go); v.removeEventListener('timeupdate', stop); };
  }, [start, end]);
  return (
    <video ref={ref} src={getApiUrl(src)} controls preload="metadata"
           className="w-full rounded-lg bg-black max-h-72" />
  );
}

function Rule({ note }) {
  const up = note.x >= 1;
  return (
    <span title={note.claim}
          className={`text-[11px] px-2 py-0.5 rounded-full border ${up ? 'border-lime-500/50 text-lime-300' : 'border-red-500/50 text-red-300'}`}>
      {note.rule}: {note.x}× · {note.confidence} · n={note.n}
    </span>
  );
}

export default function ReviewTab({ onOpenJob }) {
  const [waiting, setWaiting] = useState([]);
  const [jobId, setJobId] = useState(null);
  const [data, setData] = useState(null);
  const [picked, setPicked] = useState({});
  const [open, setOpen] = useState(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [sent, setSent] = useState(null);

  const loadList = useCallback(async () => {
    try {
      const r = await apiFetch('/api/paper');
      if (!r.ok) throw new Error(`${r.status}`);
      const list = await r.json();
      setWaiting(list);
      setJobId((cur) => cur || list[0]?.job_id || null);
    } catch (e) { setError(`Could not load reviews (${e.message})`); }
  }, []);

  useEffect(() => {
    loadList();
    const t = setInterval(loadList, 15000);
    return () => clearInterval(t);
  }, [loadList]);

  useEffect(() => {
    if (!jobId) { setData(null); return; }
    let live = true;
    apiFetch(`/api/paper/${jobId}`).then((r) => r.json()).then((d) => {
      if (!live) return;
      setData(d);
      const order = d.order || d.plans.map((p) => p.index);
      const pre = {};
      order.slice(0, d.top_n || 6).forEach((i) => { pre[i] = true; });
      setPicked(pre);
      setSent(null);
    }).catch((e) => setError(`Could not load this job (${e.message})`));
    return () => { live = false; };
  }, [jobId]);

  const ordered = useMemo(() => {
    if (!data) return [];
    const order = data.order || data.plans.map((p) => p.index);
    return order.map((i) => data.plans[i]).filter(Boolean);
  }, [data]);

  const approved = Object.keys(picked).filter((k) => picked[k]).map(Number);
  const deadline = data?.created && data?.timeout_minutes
    ? new Date((data.created + data.timeout_minutes * 60) * 1000) : null;

  const send = async () => {
    setSending(true);
    setError('');
    try {
      const r = await apiFetch(`/api/paper/${jobId}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approved }),
      });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.status);
      setSent(approved.length);
      loadList();
    } catch (e) { setError(`Not sent: ${e.message}`); }
    setSending(false);
  };

  return (
    <div className="max-w-5xl mx-auto p-4 sm:p-8">
      <ScreenHeader tape="plan first" title="Review">
        <button type="button" className="btn-quiet" onClick={loadList}><RefreshCw size={14} /> Refresh</button>
      </ScreenHeader>

      {error && <p className="text-red-300 text-sm mb-4">{error}</p>}

      {!waiting.length && !data && (
        <Empty title="Nothing waiting">
          Jobs started with plan-first mode stop here before rendering. Approve the clips worth
          posting and only those get rendered.
        </Empty>
      )}

      {waiting.length > 1 && (
        <div className="flex flex-wrap gap-2 mb-4">
          {waiting.map((w) => (
            <button key={w.job_id} type="button" onClick={() => setJobId(w.job_id)}
                    className={jobId === w.job_id ? 'btn-primary' : 'btn-ghost'}>
              {w.count} plans · {new Date(w.created * 1000).toLocaleTimeString()}
            </button>
          ))}
        </div>
      )}

      {data && (
        <>
          <div className="bench p-4 mb-6 text-sm text-ink2 space-y-1">
            <p><strong>{data.plans.length}</strong> candidates, best first. The top {data.top_n} are ticked.</p>
            {deadline && data.waiting && (
              <p>No answer by {deadline.toLocaleTimeString()} renders the ticked top {data.top_n} automatically.</p>
            )}
            {!data.waiting && <p>This job is no longer waiting (already decided or timed out).</p>}
          </div>

          <div className="space-y-3">
            {ordered.map((p, rank) => {
              const on = !!picked[p.index];
              return (
                <div key={p.index} className={`bench p-4 ${on ? 'ring-1 ring-lime-500/60' : 'opacity-80'}`}>
                  <div className="flex items-start gap-3">
                    <button type="button" aria-label={on ? 'Reject' : 'Approve'}
                            onClick={() => setPicked((s) => ({ ...s, [p.index]: !on }))}
                            className="mt-1 shrink-0">
                      {on ? <CheckCircle2 className="text-lime-400" size={26} /> : <Circle className="text-muted" size={26} />}
                    </button>
                    <div className="flex-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
                        <span className="tape">#{rank + 1}</span>
                        <span>rank {p.rank_score ?? '—'}</span>
                        <span>AI score {p.predicted_score ?? '—'}</span>
                        <span>{secs(p.end - p.start)} · {clock(p.start)}–{clock(p.end)}</span>
                        {p.hook_type && <span>{p.hook_type}</span>}
                        {p.topic && <span>{p.topic}</span>}
                      </div>
                      <h3 className="font-bold text-lg mt-1 break-words">{p.video_title_for_youtube_short}</h3>
                      <p className="text-sm mt-1"><span className="eyebrow">Hook</span> {p.viral_hook_text}</p>
                      {p.plan && (
                        <p className="text-sm text-ink2 mt-1 break-words">
                          “{p.plan.first_words} … {p.plan.last_words}”
                        </p>
                      )}
                      {p.why && <p className="text-xs text-muted mt-1">{p.why}</p>}
                      <div className="flex flex-wrap gap-1.5 mt-2 items-center">
                        <Brain size={13} className="text-muted" />
                        {(p.brain || []).length
                          ? p.brain.map((n) => <Rule key={n.rule} note={n} />)
                          : <span className="text-[11px] text-muted">no proven rule applies yet</span>}
                      </div>
                      <button type="button" className="btn-quiet mt-2"
                              onClick={() => setOpen(open === p.index ? null : p.index)}>
                        <Play size={13} /> {open === p.index ? 'Hide preview' : 'Preview'}
                      </button>
                      {open === p.index && data.source_url && (
                        <div className="mt-2"><Preview src={data.source_url} start={p.start} end={p.end} /></div>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {data.waiting && (
            <div className="sticky bottom-0 mt-6 py-4 bg-[var(--bg,#111)] flex flex-wrap items-center gap-3">
              <button type="button" className="btn-primary" disabled={sending || sent !== null} onClick={send}>
                {sending ? <Loader2 className="animate-spin" size={16} /> : <Send size={16} />}
                {' '}Render {approved.length} approved
              </button>
              {sent !== null && (
                <>
                  <span className="text-sm">Sent: rendering {sent} clip(s).</span>
                  {onOpenJob && <button type="button" className="btn-ghost" onClick={() => onOpenJob(jobId)}>Open job</button>}
                </>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
