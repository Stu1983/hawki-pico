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
YE = [WANT["Let's Encrypt YE%d" % i] for i in (1, 2, 3)]
ok(wx == YE, "Open-Meteo's list (v1.3.182): Let's Encrypt's YE1-YE3 alone, in order, by fingerprint (6.3 KB of heap kept, not 11.8)")
X1, X2 = '96bcec06264976f37460779acf28c5a7cfe8a3c0aae11a8ffcee05c0bddf08c6', '69729b8e15a86efc177a57afb7171dfc64add28c2fca8cf1507e34453ccb1470'
ok(X1 in ca and X2 in ca, 'ca.pem has ISRG Root X1 and X2: whatever the short list refuses is checked against them (weather._open)')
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
ok(src.count('raw, s = _open(host, ') == 2, 'both of its fetches go through _open (the lists in turn)')
del asked[:]
ok(weather._need('api.open-meteo.com') == 0 and weather._need('archive-api.open-meteo.com') == 0, "Open-Meteo's short ECDSA list: no room made for its handshake (v1.3.134)")
ok(asked == [], '...worked out from the host alone: no certificate list read or context made to find out')
ok(weather._need('www.cheapestoil.co.uk') == weather.tlsres.ROOM and weather._need('open-meteo.com.evil.example') == weather.tlsres.ROOM, 'any other host (ca.pem, long RSA chains): the full room')
os.remove(weather.CA_WX)
ok(weather._need('api.open-meteo.com') == weather.tlsres.ROOM, "...and Open-Meteo too when it is checked against ca.pem (an install without the short list)")
print('\n%d failed' % fails if fails else '\nall passed')
sys.exit(1 if fails else 0)
