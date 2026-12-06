"""python3 tests/test_ca.py - the certificate lists the Pico trusts (v1.3.114): ca_wx.pem, Open-Meteo's short list
(a secure connection in 3.8 s on the Pico, not 7.6: see weather.py), holds exactly the ISRG / Let's Encrypt certificates
it should, and weather.py uses it for Open-Meteo's hosts only."""
import hashlib, os, re, ssl, sys, tempfile, types
FW = os.path.join(os.path.dirname(__file__), '..', 'firmware')
sys.path.insert(0, FW)
fails = 0


def ok(c, m):
    global fails
    print(('ok   ' if c else 'FAIL ') + m)
    fails += 0 if c else 1


def certs(name):
    t = open(os.path.join(FW, name)).read()
    return [hashlib.sha256(ssl.PEM_cert_to_DER_cert(c)).hexdigest() for c in re.findall(r'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----', t, re.S)]


# SHA-256 fingerprints, as letsencrypt.org/certificates publishes them (the Gen Y hierarchy and the X roots)
WANT = {'Let\'s Encrypt YE1': 'a2372d06431e9716365eeed47ec020351497d182fcc038e457e58168a03cac07',
        'Let\'s Encrypt YE2': '97658de8c68dfa98ace1e5028a63d54a1aae911b3e21471076c6850cd08cbab4',
        'Let\'s Encrypt YE3': '82bcfc482cc19f71e6f98f4a027616ebda6d47096d408b336160d1c0ef8b995a',
        'ISRG Root YE': 'e14ffcad5b0025731006caa43a121a22d8e9700f4fb9cf852f02a708aa5d5666'}
wx, ca = certs('ca_wx.pem'), certs('ca.pem')
ok(len(wx) == 6 and len(set(wx)) == 6, "Open-Meteo's list: six certificates, none twice (each costs ~0.17 s a connection on the Pico)")
ok(all(v in wx for v in WANT.values()), "it has Let's Encrypt's YE1-YE3 and ISRG's Root YE, by fingerprint (missing: %s)" % [k for k, v in WANT.items() if v not in wx])
rest = [c for c in wx if c not in WANT.values()]
ok(len(rest) == 2 and all(c in ca for c in rest), 'the other two are roots ca.pem already trusts (ISRG Root X2 and X1): any other chain still checks out')
ok(len(ca) == 5, 'ca.pem itself is as it was (five roots): nothing added for every host to pay for')
# weather.py: Open-Meteo's hosts use it; every other host, and an install without the file, ca.pem
import weather
asked = []
weather.tlsres = types.SimpleNamespace(ctx=lambda name, make: asked.append(name) or name, ROOM=40960)
os.chdir(tempfile.mkdtemp())
ok(weather._ctx('api.open-meteo.com') == 'ca.pem' and weather._ctx('www.cheapestoil.co.uk') == 'ca.pem', 'without the file (an older install): ca.pem, as before')
open(weather.CA_WX, 'wb').write(b'x')
ok(weather._ctx('api.open-meteo.com') == 'ca_wx.pem' and weather._ctx('archive-api.open-meteo.com') == 'ca_wx.pem', "Open-Meteo's two hosts: the short list")
ok(weather._ctx('www.cheapestoil.co.uk') == 'ca.pem' and weather._ctx('') == 'ca.pem' and weather._ctx('open-meteo.com.evil.example') == 'ca.pem' and weather._ctx('evilopen-meteo.com') == 'ca.pem', 'any other host, look-alikes too: ca.pem')
core = open(os.path.join(FW, 'core.py')).read()
ok("weather._ctx('api.open-meteo.com')" in core, 'made at the start with the other TLS contexts, while memory is whole')
src = open(os.path.join(FW, 'weather.py')).read()
ok(src.count('tlsres.wrap(_ctx(host), s, host, _need(host))') == 2, 'both of its fetches choose by host')
del asked[:]
ok(weather._need('api.open-meteo.com') == 0 and weather._need('archive-api.open-meteo.com') == 0, "Open-Meteo's short ECDSA list: no room made for its handshake (v1.3.134)")
ok(asked == [], '...worked out from the host alone: no certificate list read or context made to find out')
ok(weather._need('www.cheapestoil.co.uk') == weather.tlsres.ROOM and weather._need('open-meteo.com.evil.example') == weather.tlsres.ROOM, 'any other host (ca.pem, long RSA chains): the full room')
os.remove(weather.CA_WX)
ok(weather._need('api.open-meteo.com') == weather.tlsres.ROOM, "...and Open-Meteo too when it is checked against ca.pem (an install without the short list)")
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
