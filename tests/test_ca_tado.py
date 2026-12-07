"""ca_tado.pem: tado's two Amazon roots, unchanged, then Amazon ECDSA 256 M01 (v1.3.180: login.tado.com's intermediate,
trusted directly so its chain costs one ECDSA check instead of two on the Pico). Pinned by SHA-256 fingerprint."""
import hashlib
import os
import re
import ssl
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PEM = os.path.join(HERE, '..', 'firmware', 'ca_tado.pem')

WANT = [
    ('Amazon Root CA 1', '8ecde6884f3d87b1125ba31ac3fcb13d7016de7f57cc904fe1cb97c6ae98196e'),
    ('Amazon Root CA 3', '18ce6cfe7bf14e60b2e347b8dfe868cb31d02ebb3ada271569f50343b46db3a4'),
    ('Amazon ECDSA 256 M01', '332b101539fa89ca4e228719fe5287ab6869af31ab21cbf110f5dd3c5994c1c7'),
]


def blocks(text):
    return re.findall(r'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----', text, re.S)


def main():
    with open(PEM) as f:
        text = f.read()
    bs = blocks(text)
    assert len(bs) == len(WANT), 'ca_tado.pem: %d certificates, want %d' % (len(bs), len(WANT))
    for b, (name, fp) in zip(bs, WANT):
        got = hashlib.sha256(ssl.PEM_cert_to_DER_cert(b)).hexdigest()
        assert got == fp, '%s: fingerprint %s, want %s' % (name, got, fp)
    # nothing but the certificates (mbedtls is handed the file whole)
    rest = text
    for b in bs:
        rest = rest.replace(b, '')
    assert not rest.strip(), 'ca_tado.pem: text outside the certificates: %r' % rest.strip()[:60]
    # the comment in tado.py that says why the intermediate is there
    with open(os.path.join(HERE, '..', 'firmware', 'tado.py')) as f:
        assert 'Amazon ECDSA 256 M01' in f.read()
    print('ca_tado.pem: OK (%d certificates)' % len(bs))


if __name__ == '__main__':
    try:
        main()
    except AssertionError as ex:
        print('FAIL', ex)
        sys.exit(1)
