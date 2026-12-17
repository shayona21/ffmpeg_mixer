# AD Mixer

Mixes an audio description (AD) track into an episode's original audio with FFmpeg only.
While AD plays, any part of the original louder than a ceiling (episode P95 momentary
loudness minus 5 dB) is brought down to it; quieter parts are untouched. The AD is
declicked and set to the episode's median loudness. Outputs a stereo WAV, Left / Right
mono WAVs and a level graph.

## Run

    python3 -m venv venv && venv/bin/pip install -r requirements.txt   # needs ffmpeg on PATH
    venv/bin/python app.py                                             # http://localhost:5073

Production:

    venv/bin/gunicorn -w 1 --threads 4 --timeout 3600 -b 0.0.0.0:5073 app:app

Logo: `static/zibanka_logo.png`. All tuning values: `config.py`.
