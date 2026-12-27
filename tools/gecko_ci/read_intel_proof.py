"""Recover the bounded manifest from downloaded *raw engine job* logs.

Check the trusted Actions job, its successful result and public head separately.
A digest in the same log detects transport damage, not a forged log.
"""
import argparse
import base64
import hashlib
import json
import re
import sys

from driver import require
from intel_full import verify_proof

MAX = 192*1024
PREFIX = b'GPT13_FULL_PROOF_'


def recover(stream, head, run):
    require(re.fullmatch('[a-f0-9]{40}', head) and re.fullmatch('[1-9][0-9]*', run),
            'Specify an exact public request commit and numeric engine run ID')
    parts = []
    expected = None
    done = False
    while line := stream.readline(65536):
        _, seen, marker = line.partition(PREFIX)
        if not seen:
            continue
        values = marker.decode('ascii').split()
        require(values and not done, 'Malformed or repeated proof block')
        if values[0] == 'BEGIN':
            require(expected is None and len(values) == 3 and re.fullmatch('[a-f0-9]{64}', values[1])
                    and re.fullmatch('[1-9][0-9]{0,5}', values[2]) and int(values[2]) <= MAX,
                    'Invalid proof header')
            expected, length = values[1], int(values[2])
        elif values[0] == 'PART':
            require(expected and len(values) == 3 and values[1] == str(len(parts)) and len(parts) < 128
                    and 0 < len(values[2]) <= 2048, 'Missing or out-of-order proof chunk')
            parts.append(values[2])
        else:
            require(expected and values == ['END', expected], 'Invalid proof trailer')
            done = True
    require(done, 'Missing or incomplete proof')
    data = base64.b64decode(''.join(parts), validate=True)
    require(len(data) == length and hashlib.sha256(data).hexdigest() == expected, 'Corrupt manifest')
    manifest = json.loads(data)
    require(manifest['schema'] == 'gpt13-intel-full-v1' and manifest['repository'] == 'Aecce/GPT-13'
            and manifest['head'] == head and manifest['run'] == run
            and manifest['applicationValidated'] is False and manifest['enginePayloadRetained'] is False,
            'Manifest identity or scope mismatch')
    try:
        verify_proof(manifest)
    except (KeyError, TypeError, ValueError) as exc:
        raise SystemExit('Incomplete proof: '+str(exc)) from None
    return data


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('log', type=argparse.FileType('rb'))
    p.add_argument('--head', required=True)
    p.add_argument('--run', required=True)
    args = p.parse_args()
    sys.stdout.buffer.write(recover(args.log, args.head, args.run))
