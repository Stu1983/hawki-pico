"""services.first_reading: the weather is filled in back to the oldest of the tanks' readings and the burner's and
hours (v1.3.212: they reach back before the tank monitor, last spring say). Runs on CPython."""
import os, struct, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'firmware'))
import services

fails = 0


def ok(c, msg):
    global fails
    print(('ok   ' if c else 'FAIL ') + msg)
    fails += 0 if c else 1


D = 946684800
tmp = tempfile.mkdtemp()
hist = os.path.join(tmp, 'h.bin')
with open(hist, 'wb') as f:
    f.write(struct.pack('<IH', D + 9713 * 86400 + 3600, 500))  # a tank reading on day 9713 (2026-08-05)


class Calls:
    def __init__(self, v, err=None):
        self.v, self.err, self.n = v, err, 0

    def __call__(self, *a):
        self.n += 1
        if self.err:
            raise self.err
        return self.v


def setup(bday, berr=None):
    services.cfg = {'tanks': {'aa': {}}}
    services.hist_name = lambda mac: hist
    services.boiler = type('B', (), {})()
    services.boiler.first_day = Calls(bday, berr)


setup(None)
ok(services.first_reading() == D + 9713 * 86400 + 3600, 'no burner hours: the tank\'s first reading, as before')
setup(9545)
ok(services.first_reading() == D + 9545 * 86400, 'the burner\'s hours from 19 Feb: the weather back to then')
setup(9800)
ok(services.first_reading() == D + 9713 * 86400 + 3600, 'hours that start after the tank: the tank\'s reading')
setup(9545, berr=OSError(5))
ok(services.first_reading() == D + 9713 * 86400 + 3600, 'the burner\'s files unreadable: the tank\'s reading, no error')
setup(9600); services.first_reading(); services.boiler.first_day.v = 9500
ok(services.first_reading() == D + 9500 * 86400, 'the burner\'s back-fill reaching further back: followed the next day')
services.hist_name = lambda mac: os.path.join(tmp, 'none.bin')
setup(None); services.hist_name = lambda mac: os.path.join(tmp, 'none.bin')
ok(services.first_reading() is None, 'nothing at all: None (the weather then goes back 30 days, as before)')
sys.exit(1 if fails else 0)
