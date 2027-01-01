"""
The behaviour reader: what is a person DOING over time, and is it unusual
here and now? One file per step, in the order they run:

    tracks.py     1. Track      where each temporary number has been
    measure.py    2. Measure    metres and seconds, and how far to trust them
    recognise.py  3. Recognise  "this is somebody staying near the fence"
    score.py      4. Score      behaviour + place + time = WATCH, CHECK or ALERT
    explain.py    5. Explain    one plain sentence for the guard

    reader.py     runs the steps on live camera reports
    records.py    what is written down, who reviewed it, and when it's deleted

Steps 1 to 5 need no camera, drone or AI model, so tests can feed them
made-up walks. Nothing in here sends a flight command.

Fixed limits, on purpose not settings: no faces, no identities, and nothing
about a person's looks. Observation (tracks.py) is all the rules ever get,
and it has nowhere to put such a thing.
"""
