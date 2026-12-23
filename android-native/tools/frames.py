"""How long the app itself worked on each frame, from "dumpsys gfxinfo <app> framestats" on
standard input: the time on the main thread, without the drawing (which an emulator does in
software, and a phone does not)."""
import sys

seen, columns, inside = {}, None, False
for line in sys.stdin:
    line = line.strip()
    if line == '---PROFILEDATA---':
        inside, columns = not inside, None
    elif inside and columns is None:
        columns = line.rstrip(',').split(',')
    elif inside:
        row = dict(zip(columns, line.split(',')))
        if row.get('Flags') == '0':
            began, ended = int(row['HandleInputStart']), int(row['SyncQueued'])
            if 0 < began < ended:
                seen[row['IntendedVsync']] = (ended - began) / 1e6
times = sorted(seen.values())
if not times:
    print(f'{sys.argv[1]:34} no frames')
else:
    at = lambda part: times[min(len(times) - 1, int(len(times) * part))]
    late = sum(t > 8.3 for t in times) / len(times)
    print(f'{sys.argv[1]:34} {len(times):4} frames  half {at(.5):5.1f}  90% {at(.9):5.1f}  '
          f'99% {at(.99):5.1f}  most {times[-1]:5.1f} ms  over 8.3 ms: {late:.0%}')
