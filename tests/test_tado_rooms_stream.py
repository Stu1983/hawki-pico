"""python3 tests/test_tado_rooms_stream.py - the hops room list read as it arrives (tado.load_report with RKEEP): the
same room names and 'now' figures as decoding it whole, for a reply shaped like tado X's (made-up rooms)."""
import json, os, random, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import tado as T
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


rnd = random.Random(3)


def room(i):
    on = rnd.random() < 0.7
    return {'id': i, 'name': 'Room é "%d"' % i,
            'sensorDataPoints': {'insideTemperature': {'value': round(rnd.uniform(12, 23), 2)}, 'humidity': {'percentage': rnd.randint(40, 70)}},
            'setting': {'power': 'ON' if on else 'OFF', 'temperature': {'value': rnd.choice([10, 15.5, 18, 20])} if on else None},
            'manualControlTermination': None, 'boostMode': None,
            'heatingPower': {'percentage': rnd.choice([0, 0, 28, 100])},
            'connection': {'state': 'CONNECTED'}, 'openWindow': None,
            'nextScheduleChange': {'start': '2026-12-05T06:30:00Z', 'setting': {'power': 'ON', 'temperature': {'value': 19.0}}},
            'nextTimeBlock': {'start': '2026-12-05T06:30:00.000Z'}, 'balanceControl': None, 'holidayMode': {'state': False},
            'awayMode': {'active': False}}


rooms = [room(i) for i in (1, 2, 4, 5, 29, 30, 32, 36, 49)]
rooms[3]['sensorDataPoints'] = {}  # (a room without readings)
rooms[1]['manualControlTermination'] = {'type': 'TIMER', 'remainingTimeInSeconds': 117, 'projectedExpiry': '2026-12-07T23:09:15Z'}  # (boosted: v1.3.193)
rooms[2]['manualControlTermination'] = {'type': 'MANUAL', 'remainingTimeInSeconds': None, 'projectedExpiry': None}  # (until changed)
raw = json.dumps(rooms, indent=1).encode()
for size in (1, 7, 512):
    pos = [0]

    def rd(n, size=size):
        b = raw[pos[0]:pos[0] + min(n, size)]
        pos[0] += len(b)
        return b
    got = T.load_report(rd, b'', T.RKEEP)
    ok(T.now_parse(got) == T.now_parse(rooms), "the 'now' figures as from the whole reply (read %d bytes at a time)" % size)
    ok([(r['id'], r['name']) for r in got] == [(r['id'], r['name']) for r in rooms], '...the room names and ids too')
    ok(all(set(r) <= {'id', 'name', 'sensorDataPoints', 'setting', 'heatingPower', 'manualControlTermination'} for r in got), '...and nothing else kept')
    np = T.now_parse(got)
    ok(np['2'][4] == 1796684955 and np['4'][4] == 0 and np['1'][4] is None, "...a boost's end kept: when, 0 for until changed, None on its schedule (%s)" % [np[k][4] for k in ('1', '2', '4')])
ok(T.keep_for('/homes/7/rooms') == T.RKEEP and T.keep_for('/api/v2/homes/7/zones/2/dayReport?date=2026-12-04') == T.KEEP
   and T.keep_for('/homes/7/rooms/2/schedule') is None and T.keep_for('/api/v2/me') is None, 'which replies are read as they arrive')
raw = b'[{"id": 1, "name": "Bedroom \\ud83d\\udecf", "x": [1e2, -0.5, null]}, {"id": 2, "name": "\\u00e9"}]'
pos = [0]


def rd2(n):
    b = raw[pos[0]:pos[0] + n]
    pos[0] += len(b)
    return b
got = T.load_report(rd2, b'', T.RKEEP)
ok(got[0]['name'] == json.loads(raw)[0]['name'] == 'Bedroom \U0001f6cf', 'an emoji in a room name (a pair of escapes): kept whole, as json.loads (%r)' % got[0]['name'])
ok(got[1]['name'] == '\u00e9', 'an escaped accent kept')
try:
    T.load_report(lambda n, b=[b'[{"id": 2, "name": "lone \\udc00"}]']: (b.pop() if b else b''), b'', T.RKEEP)
    ok(False, 'half a pair alone: an error')
except ValueError:
    ok(True, 'half a pair alone: an error (never a different name quietly)')
ok(T.keep_for('/homes/7/extra/rooms') is None and T.keep_for('/homes/x/rooms') is None, 'only /homes/<number>/rooms is the room list')
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
