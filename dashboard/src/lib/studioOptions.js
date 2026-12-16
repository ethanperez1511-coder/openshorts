// Option lists shared by the studio screens and the clip generator.

export const PLATFORMS = [
  { id: 'tiktok', label: 'TikTok' },
  { id: 'youtube', label: 'YouTube Shorts' },
  { id: 'instagram', label: 'Instagram Reels' },
  { id: 'x', label: 'X' },
];

export const HOOK_STYLES = [
  ['pill', 'Pills'], ['classic', 'Classic'], ['dark', 'Dark'], ['yellow', 'Yellow'],
  ['red', 'Red'], ['outline', 'Outline'], ['outline_yellow', 'Outline+'],
];
export const LAYOUTS = [
  ['auto', 'Auto (AI picks per video)'], ['split', 'Two speakers stacked'],
  ['screencast', 'Screen over presenter'], ['none', 'Single crop only'],
];
export const FORMATS = [['vertical', '9:16'], ['square', '1:1'], ['horizontal', '16:9']];

// The MediaInput / batch shape of a preset (what handleProcess reads).
export function presetToProcess(p) {
  if (!p) return {};
  return {
    targetClips: p.targetClips || null,
    clipMinSeconds: p.clipMinSeconds || null,
    clipMaxSeconds: p.clipMaxSeconds || null,
    outputFormat: p.outputFormat || 'vertical',
    layout: p.layout || 'auto',
    autoHook: p.autoHook !== false,
    autoHookStyle: p.autoHookStyle || 'pill',
  };
}
