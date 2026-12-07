"""Stand-ins for app.py's step marks (ph_on/ph_off/ph_planned/@phased), for tests that run parts of app.py on their own."""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', 'firmware'))
import tlsres as _tlsres
STUB = {'tlsres': _tlsres, 'notify_done': lambda: None, 'ph_on': lambda k: None, 'ph_off': lambda k: None, 'ph_planned': lambda *a: None, 'phased': lambda k, a=False: (lambda f: f)}
