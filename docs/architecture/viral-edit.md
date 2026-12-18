# The edit pass (`viral_edit.py`, `main.tighten_clip`)

After a clip is framed, one ffmpeg run turns it into an edited clip. The
canonical reframe is never touched; the edit is a `recut_<ts>_tight_` file
next to it, like pro mode's.

| Switch | What it does |
| --- | --- |
| `TIGHTEN_PAUSES=1` | cut filler words and pauses over `TIGHTEN_MAX_GAP` s |
| `FLASH_HOOK=1` | open on the model's `teaser_start/teaser_end`, then play from the start |
| `EDIT_PUNCH_IN=1` | alternate the framing (`EDIT_PUNCH_SCALE`) on every cut and every `SHOT_MAX_SECONDS` |
| `EDIT_STYLE=1` | music bed, impact sounds, slow-motion graded ending (`EDIT_MUSIC`, `EDIT_SFX`, `EDIT_AURA` turn each off) |

`EDIT_PUNCH_IN` is **not** `PUNCH_IN`. `PUNCH_IN=1` belongs to `punch_in.py`,
which changes the crop size frame by frame inside the reframe; on the ffmpeg
build of the image that loses the frames of every push (about 2.1 s each) and
the clip's picture ends up shorter than its sound.

## Timing is exact by construction

- Every kept stretch is moved onto the clip's frame grid
  (`viral_edit.on_frame_grid`), the picture is cut by frame count and the sound
  by the same length in samples. A stretch cut between two frames comes out a
  fraction of a frame longer in picture than in sound, and a dozen of them
  put captions and voice visibly apart.
- A crossfade is a whole number of frames (`fade_on_grid`). `render` reports
  how much of each stretch went into a blend (`overlaps`), which is how the
  captions and layout ranges are remapped.
- No filter changes frame size mid-stream (zooms are fixed per stretch; the
  ending uses `zoompan` with a fixed output size).
- `main.clip_in_sync` (`viral_edit.sync_report`) checks the framed clip, the
  edit and the delivered file: picture and sound within 0.35 s of each other
  and no hole in the picture. A framed or delivered clip that fails is failed
  (the job retries it once); an edit that fails is dropped for the canonical.

## The ending

`aura_source` picks the stretch the ending replays in slow motion: the moment
the model named (`aura_start/aura_end`: the main person landing a line), else
the clip's last moment. It must sit inside one face-tracked shot. Captions
stop where the speech stops; the ending has none.

Music comes from `studio_data/music/` (the owner's files, never committed),
else `edit_assets/music_default.m4a` (synthesised by
`tools/make_edit_sounds.py`). `analyse_track` finds the track's drop and
`render` lines it up with the first frame of the ending. B-roll shots after
the replay come from `studio_data/broll/` (`EDIT_BROLL_SHOTS`, 5; fewer files
than shots go round again from another moment).

The ending is cut to the music: `beat_seconds` finds the track's beat after
its drop (numpy only, no new dependency; it may answer twice or half the true
beat, which still lands cuts on beats) and `montage_plan` makes the replay and
every shot a whole number of beats. Cut positions are rounded on the running
total, in frames, never shot by shot.

Clip ends: `clip_selection.settle_end_on_thought` ends a clip on a finished
sentence, forward first, then backward; `CLIP_END_GRACE_SECONDS` lets it pass
`CLIP_MAX_SECONDS` to get there.

## Who is talking (`speakers.py`)

Right after transcription every word gets a `speaker` ("S1", "S2"...) and the
transcript a `speakers` summary; S1 is whoever talks most (the guest on an
interview). It runs Resemblyzer's voice encoder in numpy (no new dependency;
weights in `edit_assets/voice_encoder.npz`), groups 1-3 s stretches of speech
by voice and folds any "voice" under 10% of the talking into its neighbour.
About two minutes for a 100-minute source on a laptop CPU.

Measured on a 100-minute two-person interview: S1 was the guest in 92% of the
close-ups that show one person, and most of the host's questions fell outside
it. Two similar voices are the hard case; treat the labels as a strong hint.

Used three ways, all as preferences, none as a hard rule:
- the clip picker reads `[S1]`/`[S2]` tags in the transcript windows
  (`segment["speaker_text"]`) and is told S1 is the main person;
- `snap_clip_to_words(main_speaker=...)` ends a clip on the main person's last
  three words when it can (on that job: 3 of 26 clips ended on the host before,
  0 after);
- `main.pick_aura` replays the main person's line (the model's, if it is
  theirs, else their latest line inside one face-framed shot); with voices
  known and no such line, there is no replay rather than one of the host.

`SPEAKER_LABELS=0` turns it off; an unlabelled transcript behaves as before.
