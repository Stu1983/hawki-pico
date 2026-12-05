"""Ask a HAWKi to measure now, over Bluetooth, when it is stuck starting up (runs on MicroPython; due() on CPython too).

After a battery change a monitor sends placeholders (its clock at 0, no level or a 1% battery) and, on 2026-11-20,
went 2 hours without measuring until the Pico connected to it. This does what the Magnus app's "measure" does: no
pairing, no magnet. Service 00001923-1322-ffdd-3533-886fdadce133: notifications on TRIGGER_MEASUREMENT (1960), the
byte 0x07 (depth + battery + temperature) to TX_ON_DEMAND (1963); 1960 then notifies 01 initialized, 02 measured,
05 completed, and the next advert carries the reading.
"""

WAIT_S = 900      # stuck this long before asking (it may just be about to measure)
AGAIN_S = 1800    # ask again after this, while it stays stuck
MOST = 6          # then leave it: a monitor that never answers shouldn't be kept awake
SVC = '00001923-1322-ffdd-3533-886fdadce133'


LATE_S = 4500     # no new measurement for this long (it measures hourly) counts as stuck too


def stuck(d, age=None):
    """Starting up: its clock at 0, and no level yet or no new measurement for over an hour (age: seconds since its
    last new one). Not the 1% placeholder battery alone: that stays after it measures again (seen 2026-11-20)."""
    return d.get('timestamp') == 0 and bool(d.get('isUnknownLevel') or age is not None and age > LATE_S)


def due(d, st, now, age=None):
    """Whether to ask this monitor to measure now. st: this monitor's {'since', 'last', 'n'}, updated here
    (a monitor that stops being stuck starts afresh next time)."""
    if not stuck(d, age):
        st.clear()
        return False
    st.setdefault('since', now)
    if now - st['since'] < WAIT_S or st.get('n', 0) >= MOST or 'last' in st and now - st['last'] < AGAIN_S:
        return False
    return True


CLOCK_WAIT_S = 600       # its clock looks unset this long before it's set (one bad advert is not enough)
CLOCK_AGAIN_S = 6 * 3600  # set again after this if it still looks unset
CLOCK_MOST = 4           # then leave it until it looks right again (or the Pico restarts)
CLOCK_OFF_S = 86400      # an advert time further than this from the Pico's (NTP) time: the clock isn't set


def clock_bad(d, now):
    """Its clock is unset: the advert's time is 0 (just after a battery change) or more than a day from the Pico's.
    A clock that is merely minutes out (an app-installed one ran 4-30 min off) is left alone: readings are placed by
    the Pico's own time anyway (listen.py), and setting a clock moves the monitor's hourly slot."""
    ts = d.get('timestamp')
    return ts is not None and (ts == 0 or abs(now - ts) > CLOCK_OFF_S)


def clock_due(d, st, now, mono):
    """Whether to set this monitor's clock now. now: the Pico's epoch time (must be set: NTP); mono: seconds since
    start. st: this monitor's {'since', 'last', 'n'}, updated here (cleared once its clock looks right)."""
    if now < 1700000000:
        return False
    if not clock_bad(d, now):
        st.clear()
        return False
    st.setdefault('since', mono)
    if mono - st['since'] < CLOCK_WAIT_S or st.get('n', 0) >= CLOCK_MOST or 'last' in st and mono - st['last'] < CLOCK_AGAIN_S:
        return False
    return True


def __getattr__(name):
    # the Bluetooth sessions (measure, set_clock, read_offset and their parts) live in pokeg.py, loaded the first time
    # one is wanted: the decisions above run every scan, the sessions seldom (a monitor stuck or its clock unset), and
    # pokeg's code was 4.7 KB of the Pico's heap held all the time (v1.3.92, measured)
    import pokeg
    try:
        return getattr(pokeg, name)
    except AttributeError:
        raise AttributeError(name)
