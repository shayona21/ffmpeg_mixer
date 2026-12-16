# AD Mixer

Mixes an audio description (AD) track into an episode's original audio with FFmpeg only:
ducks the original while AD plays (ramped), normalises loudness to the original episode,
and exports a stereo WAV plus Left / Right mono WAVs.

## Run

    pip install -r requirements.txt        # needs ffmpeg + ffprobe on PATH
    python app.py                          # http://localhost:5073

Production:

    gunicorn -w 1 --threads 4 --timeout 3600 -b 0.0.0.0:5073 app:app

Use one worker (jobs run in background threads). Put the logo at `static/zibanka_logo.png`.

## Tuning

All duck, loudness and output settings are in `config.py`.

## Disk

A 45-min episode needs roughly 4 GB of temporary space while it runs
(intermediates are deleted afterwards; job folders are removed after 24 h).
