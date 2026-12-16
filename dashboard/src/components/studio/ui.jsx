// Small shared pieces for the studio screens (garage-workshop styling).
import React from 'react';

export function ScreenHeader({ tape, title, children }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4 mb-6">
      <div>
        {tape && <span className="tape mb-3">{tape}</span>}
        <h1 className="stencil text-3xl sm:text-4xl mt-2">{title}</h1>
      </div>
      {children && <div className="flex flex-wrap gap-2">{children}</div>}
    </div>
  );
}

export function Field({ label, hint, children, className = '' }) {
  return (
    <label className={`block ${className}`}>
      <span className="eyebrow block mb-1.5">{label}</span>
      {children}
      {hint && <span className="block text-[11px] text-muted mt-1">{hint}</span>}
    </label>
  );
}

export function Stat({ label, value, accent = false }) {
  return (
    <div className="bench p-4">
      <p className="eyebrow">{label}</p>
      <p className={`stencil text-2xl mt-1 ${accent ? '!text-brass' : ''}`}>{value}</p>
    </div>
  );
}

export function Empty({ title, children }) {
  return (
    <div className="bench p-8 text-center">
      <p className="stencil text-xl">{title}</p>
      <div className="text-sm text-muted mt-2 max-w-md mx-auto">{children}</div>
    </div>
  );
}

export function SaveNote({ error, loading }) {
  if (loading) return <span className="readout">loading…</span>;
  if (error) return <span className="readout !text-danger">{error}</span>;
  return <span className="readout">saved on this mac</span>;
}
