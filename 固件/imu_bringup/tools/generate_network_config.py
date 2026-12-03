"""Generate private Wi-Fi/IoTDA C literals only in the external build directory."""
import argparse
import json
from pathlib import Path
import re
import sys


def load_values(path):
    values = {}
    if not path.exists():
        return values
    for number, line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        match = re.fullmatch(r'([A-Z_][A-Z_0-9]*)\s*=\s*(.*)', line)
        if not match:
            raise ValueError(f'Invalid .env syntax on line {number} (value hidden)')
        key, value = match.groups()
        if value.startswith('"'):
            try:
                value = json.loads(value)
            except (ValueError, TypeError):
                raise ValueError(f'Invalid quoted value for {key} (value hidden)') from None
            if not isinstance(value, str):
                raise ValueError(f'{key} must be text (value hidden)')
        elif value.startswith("'"):
            if len(value) < 2 or not value.endswith("'"):
                raise ValueError(f'Unclosed quote for {key} (value hidden)')
            value = value[1:-1]
        if '\x00' in value or '\n' in value or '\r' in value:
            raise ValueError(f'Invalid control character in {key} (value hidden)')
        values[key] = value
    return values


def c_literal(value):
    # Octal bytes preserve exact UTF-8 SSIDs, quotes, ampersands and backslashes.
    return '"' + ''.join(f'\\{byte:03o}' for byte in value.encode('utf-8')) + '"'


def generate(env_path, output_path, ble=False):
    values = load_values(env_path)
    ssid, password = values.get('WIFI_SSID', ''), values.get('WIFI_PASSWORD', '')
    enabled = bool(ssid)
    pop = values.get('BLE_PROV_POP', '') if ble else ''
    if ble and not re.fullmatch(r'[A-Za-z0-9_-]{8,32}', pop):
        raise ValueError('BLE_PROV_POP must contain 8-32 letters, digits, underscores or hyphens (value hidden)')
    if enabled:
        if not 1 <= len(ssid.encode('utf-8')) <= 32:
            raise ValueError('WIFI_SSID must contain 1-32 UTF-8 bytes (value hidden)')
        size = len(password.encode('utf-8'))
        if not (8 <= size <= 63 or (size == 64 and re.fullmatch(r'[0-9a-fA-F]{64}', password))):
            raise ValueError('WIFI_PASSWORD must contain 8-63 bytes or 64 hex digits (value hidden)')
    server = values.get('NTP_SERVER', 'ntp.aliyun.com')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', server):
        raise ValueError('Invalid NTP_SERVER hostname (value hidden)')
    host = values.get('IOTDA_HOST', '')
    device = values.get('IOTDA_DEVICE_ID', '')
    secret = values.get('IOTDA_DEVICE_SECRET', '')
    iotda_enabled = bool(secret)
    bench = values.get('BENCH_REPORT_ENABLED', '0')
    if bench not in ('0', '1'):
        raise ValueError('BENCH_REPORT_ENABLED must be 0 or 1 (value hidden)')
    if iotda_enabled:
        if not (enabled or ble):
            raise ValueError('IoTDA requires WIFI_SSID and WIFI_PASSWORD (values hidden)')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', host):
            raise ValueError('Invalid IOTDA_HOST hostname (value hidden)')
        if not re.fullmatch(r'[A-Za-z0-9_:-]{1,64}', device):
            raise ValueError('Invalid IOTDA_DEVICE_ID (value hidden)')
        if not 1 <= len(secret.encode('utf-8')) <= 256:
            raise ValueError('Invalid IOTDA_DEVICE_SECRET length (value hidden)')
    content = ('// Generated private configuration. Do not copy to the repository.\n#pragma once\n'
               f'#define NETWORK_CONFIGURED {int(enabled)}\n'
               f'#define NETWORK_BLE_CONFIGURED {int(ble)}\n'
               f'#define NETWORK_BLE_POP {c_literal(pop)}\n'
               f'#define NETWORK_WIFI_SSID {c_literal(ssid)}\n'
               f'#define NETWORK_WIFI_PASSWORD {c_literal(password)}\n'
               f'#define NETWORK_NTP_SERVER {c_literal(server)}\n'
               f'#define IOTDA_CONFIGURED {int(iotda_enabled)}\n'
               f'#define IOTDA_HOST {c_literal(host)}\n'
               f'#define IOTDA_DEVICE_ID {c_literal(device)}\n'
               f'#define IOTDA_DEVICE_SECRET {c_literal(secret)}\n'
               f'#define BENCH_REPORT_ENABLED {bench}\n')
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not output_path.exists() or output_path.read_text(encoding='ascii') != content:
        output_path.write_text(content, encoding='ascii')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--env', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--ble', action='store_true')
    args = parser.parse_args()
    try:
        generate(args.env, args.output, ble=args.ble)
    except (ValueError, OSError) as exc:
        # Do not print a traceback or configuration values.
        print(f'Network configuration failed: {exc}', file=sys.stderr)
        sys.exit(1)
