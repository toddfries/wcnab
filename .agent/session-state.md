# Session state

agent-core index timestamp: 2026-10-29
Last ingest: 2026-12-01
Repo: wcnab
OpenBSD highest-resolution single-frame capture is in place. Linux V4L2 path was not changed.
glow.py samples ss boxes, including tilted ones, across a frame series and calls light_value in light.py. light_value adds the samples.
glow.py --mark paints each box a different color. The key is a 5px band added above the frame, split by box count, then grey, white, grey.
