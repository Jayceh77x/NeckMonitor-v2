"""Check TLS/MQTT login without publishing; run while the real device is offline.

Configuration is read from the project's ignored .env. Importing this module
does not open a connection or read credentials. Authentication material is
never printed or included in the result.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import socket
import ssl
import struct

from generate_network_config import load_values


def field(value):
    data = value.encode('utf-8')
    return struct.pack('!H', len(data)) + data


def remaining_length(value):
    result = bytearray()
    while True:
        byte = value % 128
        value //= 128
        result.append(byte | (128 if value else 0))
        if not value:
            return bytes(result)


def probe(values):
    for key in ('IOTDA_HOST', 'IOTDA_DEVICE_ID', 'IOTDA_DEVICE_SECRET'):
        if not values.get(key):
            raise ValueError(f'Missing {key} (value hidden)')
    host, device = values['IOTDA_HOST'], values['IOTDA_DEVICE_ID']
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d%H')
    password = hmac.new(stamp.encode(), values['IOTDA_DEVICE_SECRET'].encode(),
                        hashlib.sha256).hexdigest()
    client = device + '_0_0_' + stamp
    body = b'\x00\x04MQTT\x04\xc2\x00\x78' + field(client) + field(device) + field(password)
    result = dict(host=host, port=8883, device_id=device, utc_hour=stamp,
                  tls_verified=False, mqtt_connected=False, published_messages=0)
    try:
        with socket.create_connection((host, 8883), timeout=12) as raw:
            with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as connection:
                result.update(tls_verified=True, tls_version=connection.version())
                connection.sendall(b'\x10' + remaining_length(len(body)) + body)
                reply = b''
                while len(reply) < 4:
                    chunk = connection.recv(4 - len(reply))
                    if not chunk:
                        break
                    reply += chunk
                if len(reply) == 4 and reply[:2] == b'\x20\x02':
                    connected = reply[2] == 0 and reply[3] == 0
                    result.update(connack_code=reply[3], mqtt_connected=connected)
                    if connected:
                        connection.sendall(b'\xe0\x00')
                else:
                    result['unexpected_response_length'] = len(reply)
    except (OSError, ssl.SSLError) as exc:
        # Exception type is enough for diagnosis; do not echo config values.
        result['error_type'] = type(exc).__name__
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env', type=Path,
                        default=Path(__file__).resolve().parents[1] / '.env')
    parser.add_argument('--output', type=Path, help='Optional JSON result file; use a D-drive path')
    args = parser.parse_args()
    try:
        result = probe(load_values(args.env))
    except (ValueError, OSError) as exc:
        print(json.dumps({'error_type': type(exc).__name__, 'mqtt_connected': False}))
        return 1
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded + '\n', encoding='utf-8')
    print(encoded)
    return 0 if result['mqtt_connected'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
