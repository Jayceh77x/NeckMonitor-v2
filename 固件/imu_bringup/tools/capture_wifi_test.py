"""Capture IMU/network diagnostics and verify IoTDA telemetry evidence.

PUBACK confirms MQTT transport only. Shadow matching is separate and does not
prove backend or database persistence. --analyze never opens a serial port.
"""
import argparse
import base64
import binascii
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import statistics
import time

ROOT = Path(r'D:\Espressif\measurements')
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
FIELDS = ('ts', 'session_id', 'posture_class', 'bad_duration_s', 'pitch',
          'roll', 'motion_var', 'battery', 'fw_ver', 'trigger', 'ts_valid')
HEADER = ('uptime_us,ax_raw,ay_raw,az_raw,gx_raw,gy_raw,gz_raw,calibrated,angle_valid,'
          'pitch_deg,roll_deg,pitch_rel_deg,roll_rel_deg,gx_dps,gy_dps,gz_dps,acc_norm_g,acc_usable').split(',')
VISIBLE = re.compile(r'network:|iotda:|telemetry:|esp_crt_bundle:|CALIBRATION OK|'
                     r'power:|SAMPLE_STATS|Read failed|Guru Meditation|assert failed|CAPTURE_SYNC_|CAPTURE_DIAG_')


def capture(args):
    import serial
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S')
    prefix = 'iotda_telemetry_test' if args.sync else ('iotda_login_test' if args.mqtt else 'wifi_sntp_test')
    path = ROOT / f'{prefix}_{stamp}.log'
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / 'latest_wifi_test_path.txt').write_text(str(path), encoding='utf-8')
    sync_attempted = False
    diagnostics_sent = False
    boot_seen = not args.reset
    with serial.Serial(args.port, 115200, timeout=.25, write_timeout=2) as port, path.open('wb') as log:
        if args.reset:
            from esptool.reset import HardReset
            port.dtr = False
            HardReset(port, uses_usb=True)()
        deadline = time.monotonic() + args.duration
        pending = b''
        try:
            while time.monotonic() < deadline:
                data = port.read(max(1, min(port.in_waiting, 8192)))
                if not data:
                    continue
                pending += data
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    # Whole lines keep host markers from splitting sensor CSV or JSON.
                    log.write(line + b'\n')
                    text = ANSI.sub('', line.decode('utf-8', errors='replace')).strip()
                    if 'ESP-ROM:' in text:
                        boot_seen = True
                    if VISIBLE.search(text):
                        print(text, flush=True)
                    if (getattr(args, 'diagnostics', False) and boot_seen and not diagnostics_sent
                            and 'Manual sync: type s' in text):
                        if port.write(b'v\n') != 2:
                            raise OSError('Partial diagnostics command write')
                        diagnostics_sent = True
                        log.write(b'CAPTURE_DIAG_ENABLED command=v\n')
                        print('CAPTURE_DIAG_ENABLED command=v', flush=True)
                    if args.sync and boot_seen and not sync_attempted and re.search(r'\bWINDOW READY\b', text):
                        sync_attempted = True
                        try:
                            written = port.write(b's\n')
                            if written != 2:
                                raise OSError(f'partial serial write: {written}/2 bytes')
                            marker = 'CAPTURE_SYNC_SENT bytes=730a trigger=WINDOW_READY'
                        except (OSError, serial.SerialException) as exc:
                            marker = f'CAPTURE_SYNC_ERROR {type(exc).__name__}: {exc}'
                        log.write((marker + '\n').encode('utf-8'))
                        print(marker, flush=True)
                    log.flush()
        finally:
            if diagnostics_sent:
                try:
                    if port.write(b'q\n') != 2:
                        raise OSError('Partial quiet command write')
                    port.flush()
                    log.write(b'CAPTURE_DIAG_QUIET_SENT command=q\n')
                except (OSError, serial.SerialException):
                    log.write(b'CAPTURE_DIAG_QUIET_FAILED\n')
            if pending:
                log.write(pending)
            log.flush()
    return path


def posture_reports(value):
    if not isinstance(value, dict) or not isinstance(value.get('services'), list):
        return []
    return [service for service in value['services']
            if isinstance(service, dict) and service.get('service_id') == 'posture']


def reported_candidates(value):
    """Find documented service_id/reported entries inside shadow envelopes."""
    candidates = []
    if isinstance(value, dict):
        if value.get('service_id') == 'posture' and isinstance(value.get('reported'), dict):
            candidates.append(value['reported'])
        for child in value.values():
            candidates.extend(reported_candidates(child))
    elif isinstance(value, list):
        for child in value:
            candidates.extend(reported_candidates(child))
    return candidates


def compare_report(expected, actual):
    errors = []
    wanted, received = expected.get('properties'), actual.get('properties')
    if not isinstance(wanted, dict):
        return ['REPORT_JSON posture.properties is not an object']
    if not isinstance(received, dict):
        return ['shadow posture.reported.properties is not an object']
    for name in FIELDS:
        if name not in wanted:
            errors.append(f'expected report is missing {name}')
        elif name not in received:
            errors.append(f'shadow is missing {name}')
        elif type(received[name]) is not type(wanted[name]) or received[name] != wanted[name]:
            errors.append(f'{name} differs: expected={wanted[name]!r}, received={received[name]!r}')
    if 'event_time' in expected:
        if actual.get('event_time') != expected['event_time']:
            errors.append(f'event_time differs: expected={expected["event_time"]!r}, received={actual.get("event_time")!r}')
    elif wanted.get('ts_valid') == 1:
        errors.append('expected report has ts_valid=1 but no event_time')
    # With ts_valid=0 the platform may assign event_time; device time cannot be compared.
    return errors


def validate_shadow(group):
    errors = list(group['parse_errors'])
    chunks, expected = group.pop('_chunks'), group.pop('_expected')
    group['expected_report'] = expected
    totals = {chunk['total'] for chunk in chunks}
    payload = bytearray()
    if not chunks:
        errors.append('No SHADOW_CHUNK received')
    if len(totals) > 1:
        errors.append('SHADOW_CHUNK total changed within one response')
    for chunk in chunks:
        if chunk['offset'] != len(payload):
            errors.append(f'Non-contiguous chunk: offset={chunk["offset"]}, expected={len(payload)}')
            break
        try:
            decoded = base64.b64decode(chunk['b64'], validate=True)
        except (ValueError, binascii.Error):
            errors.append(f'Invalid base64 at offset={chunk["offset"]}')
            break
        if len(payload) + len(decoded) > chunk['total']:
            errors.append('Decoded chunks exceed total response length')
            break
        payload.extend(decoded)
    total = next(iter(totals)) if len(totals) == 1 else None
    group['total_bytes'], group['received_bytes'] = total, len(payload)
    group['chunk_count'] = len(chunks)
    if total is not None and len(payload) != total:
        errors.append(f'Incomplete response: received={len(payload)}, total={total}')
    group['received_text'] = payload.decode('utf-8', errors='replace')
    group['received_message'] = None
    complete = bool(chunks) and not errors
    if complete:
        try:
            group['received_message'] = json.loads(payload.decode('utf-8'))
            if not isinstance(group['received_message'], dict):
                errors.append('Shadow response must be a JSON object')
        except (UnicodeDecodeError, ValueError) as exc:
            errors.append(f'Response is not valid UTF-8 JSON: {exc}')
    errors.extend(group.pop('_correlation_errors', []))
    if isinstance(group['received_message'], dict):
        actual_device = group['received_message'].get('object_device_id')
        group['device_identity_matches'] = bool(group['topic_device_id']) and actual_device == group['topic_device_id']
        if not group['device_identity_matches']:
            errors.append(f'object_device_id differs from response topic: received={actual_device!r}, topic_device_id={group["topic_device_id"]!r}')
    if expected is None:
        errors.append('No preceding valid REPORT_JSON posture service to compare')
    if group['received_message'] is not None and expected is not None:
        candidates = reported_candidates(group['received_message'])
        if not candidates:
            errors.append('No service_id=posture with reported data in shadow response')
        else:
            comparisons = [compare_report(expected, candidate) for candidate in candidates]
            group['reported_candidate_count'], group['comparison_errors'] = len(candidates), comparisons
            if not any(not result for result in comparisons):
                errors.extend(min(comparisons, key=len))
    group['complete'], group['matches'], group['reasons'] = complete, not errors, errors
    return group


def telemetry_evidence(lines):
    reports, queued, acks, groups, parse_errors, orphan_chunks = [], [], [], [], [], []
    shadow_requests = []
    latest_report, active = None, None
    for number, line in enumerate(lines, 1):
        match = re.search(r'\bREPORT_JSON\s+(.*)$', line)
        if match:
            try:
                value = json.loads(match.group(1))
                candidates = posture_reports(value)
                reports.append({'line': number, 'message': value})
                if len(candidates) != 1:
                    raise ValueError('REPORT_JSON must have exactly one posture service')
                latest_report = candidates[0]
            except (ValueError, TypeError) as exc:
                latest_report = None
                parse_errors.append({'line': number, 'reason': str(exc)})
        match = re.search(r'\bREPORT QUEUED msg_id=(\d+)\b', line)
        if match:
            queued.append({'line': number, 'msg_id': int(match.group(1)), 'puback_line': None})
        match = re.search(r'\bPUBACK msg_id=(\d+)\b', line)
        if match:
            msg_id = int(match.group(1))
            pending = next((item for item in queued if item['msg_id'] == msg_id and item['puback_line'] is None), None)
            if pending is not None:
                pending['puback_line'] = number
            acks.append({'line': number, 'msg_id': msg_id, 'matched_report': pending is not None})
        match = re.search(r'\bSHADOW REQUEST request_id=(\S+) msg_id=(-?\d+)\b', line)
        if match:
            shadow_requests.append({'line': number, 'request_id': match.group(1), 'msg_id': int(match.group(2))})
        match = re.search(r'\bSHADOW_TOPIC topic=(\S+)\s*$', line)
        if match:
            active = {'line': number, 'topic': match.group(1), '_expected': latest_report,
                      '_chunks': [], 'parse_errors': [], '_correlation_errors': [],
                      'topic_device_id': None, 'request_id': None, 'matched_request': None}
            topic = re.fullmatch(r'\$oc/devices/([^/]+)/sys/shadow/get/response/request_id=([^/\s]+)', active['topic'])
            if topic:
                active['topic_device_id'], active['request_id'] = topic.groups()
                active['matched_request'] = next((request for request in reversed(shadow_requests)
                                                  if request['request_id'] == active['request_id'] and request['msg_id'] >= 0), None)
                if active['matched_request'] is None:
                    active['_correlation_errors'].append('Response request_id has no preceding queued SHADOW REQUEST')
            else:
                active['_correlation_errors'].append('Malformed shadow response topic')
            active['request_correlated'] = active['matched_request'] is not None
            groups.append(active)
        match = re.search(r'\bSHADOW_CHUNK offset=(\d+) total=(\d+) b64=(\S*)\s*$', line)
        if match:
            chunk = {'offset': int(match.group(1)), 'total': int(match.group(2)), 'b64': match.group(3)}
            if active is None:
                orphan_chunks.append({'line': number, **chunk})
            else:
                active['_chunks'].append(chunk)
        elif 'SHADOW_CHUNK' in line:
            issue = {'line': number, 'reason': 'Malformed SHADOW_CHUNK line'}
            if active is None:
                orphan_chunks.append(issue)
            else:
                active['parse_errors'].append(issue['reason'])
    validated = [validate_shadow(group) for group in groups]
    matched = any(group['matches'] for group in validated)
    validation = {
        'matches': matched,
        'latest_matches': validated[-1]['matches'] if validated else None,
        'compared_fields': list(FIELDS) + ['event_time'],
        'responses': validated,
        'requests': shadow_requests,
        'report_json_parse_errors': parse_errors,
        'orphan_chunks': orphan_chunks,
        'reasons': [] if matched else (['No shadow responses captured'] if not validated else
                   ['No captured shadow response matches its latest preceding report']),
        'scope': 'IoTDA device shadow only; PUBACK is transport acknowledgement and does not verify backend/database persistence',
    }
    return reports, queued, acks, validation


def analyze(path, args):
    content = ANSI.sub('', path.read_text(encoding='utf-8', errors='replace'))
    pre_reset_rows = 0
    if args.reset and 'ESP-ROM:' in content:
        boot_index = content.rfind('ESP-ROM:')
        pre_reset_rows = sum(bool(re.match(r'^\d+,', line)) for line in content[:boot_index].splitlines())
        content = content[boot_index:]
    lines = content.splitlines()
    rows, header = [], list(HEADER)
    for line in lines:
        if line.startswith('uptime_us,') and len(line.split(',')) == 18:
            header = line.split(',')
        parts = line.split(',')
        if not re.match(r'^\d+,', line) or len(parts) != 18:
            continue
        try:
            rows.append(list(map(float, parts)))
        except ValueError:
            continue
    intervals = [b[0] - a[0] for a, b in zip(rows, rows[1:])]
    mean_interval = statistics.mean(intervals) if intervals else None
    reports, queued, acks, shadow = telemetry_evidence(lines)
    matched = sum(item['puback_line'] is not None for item in queued)
    summary = dict(
        log=str(path), samples=len(rows), reset_requested=args.reset,
        pre_reset_buffered_rows_excluded=pre_reset_rows,
        boot_messages=[line for line in lines if re.search(r'ESP-ROM:|rst:', line)],
        duration_s=(rows[-1][0] - rows[0][0]) / 1e6 if len(rows) > 1 else None,
        mean_output_hz=1e6 / mean_interval if mean_interval and mean_interval > 0 else None,
        interval_min_us=min(intervals) if intervals else None,
        interval_max_us=max(intervals) if intervals else None,
        gaps_over_75ms=sum(i > 75000 for i in intervals),
        gaps_over_150ms=sum(i > 150000 for i in intervals),
        nonpositive_intervals=sum(i <= 0 for i in intervals),
        wifi_connected_messages=[line for line in lines if 'WIFI CONNECTED:' in line],
        time_sync_messages=[line for line in lines if 'TIME SYNC OK:' in line],
        calibration_messages=[line for line in lines if 'CALIBRATION OK:' in line],
        network_status_messages=[line for line in lines if 'network: STATUS' in line],
        errors=[line for line in lines if re.search(r'\bE \(|Read failed|Guru Meditation|assert failed', line)],
        mqtt_connected_messages=[line for line in lines if 'IOTDA CONNECTED:' in line],
        tls_bundle_messages=[line for line in lines if 'esp_crt_bundle:' in line],
        auth_self_test_messages=[line for line in lines if 'AUTH SELFTEST OK:' in line],
        mqtt_tested=args.mqtt or args.sync or bool(queued or acks),
        sync_requested=args.sync,
        sync_sent_count=sum('CAPTURE_SYNC_SENT' in line for line in lines),
        sync_errors=[line for line in lines if 'CAPTURE_SYNC_ERROR' in line],
        window_ready_messages=[line for line in lines if 'WINDOW READY' in line],
        report_json_count=len(reports),
        published_properties=len(queued),
        published_properties_meaning='REPORT QUEUED count; not evidence of business persistence',
        report_queued_count=len(queued), report_queued=queued,
        puback_messages=acks, puback_matched_reports=matched,
        all_queued_reports_pubacked=bool(queued) and matched == len(queued),
        unmatched_puback_count=sum(not item['matched_report'] for item in acks),
        shadow_response_count=len(shadow['responses']),
        shadow_matches=shadow['matches'], shadow_latest_matches=shadow['latest_matches'],
        backend_persistence_verified=False,
        backend_persistence_note='This capture does not inspect backend or database writes.',
    )
    path.with_suffix('.summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    path.with_suffix('.shadow-validation.json').write_text(json.dumps(shadow, ensure_ascii=False, indent=2), encoding='utf-8')
    if rows:
        with path.with_suffix('.csv').open('w', newline='', encoding='utf-8') as output:
            writer = csv.writer(output)
            writer.writerow(header)
            writer.writerows(rows)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary, shadow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('duration', type=float, nargs='?', default=65)
    parser.add_argument('--mqtt', action='store_true')
    parser.add_argument('--sync', action='store_true', help='Send s\\n once after the first WINDOW READY')
    parser.add_argument('--reset', action='store_true')
    parser.add_argument('--diagnostics', action='store_true',
                        help='With --reset, enable v diagnostics for Eco test; send q when done')
    parser.add_argument('--port', default='COM14')
    parser.add_argument('--analyze', type=Path, help='Analyze an existing log; never opens a serial port')
    args = parser.parse_args()
    if args.duration <= 0:
        parser.error('duration must be positive')
    if args.diagnostics and not args.reset and args.analyze is None:
        parser.error('--diagnostics capture requires --reset to observe the command-ready boot marker')
    path = args.analyze if args.analyze is not None else capture(args)
    analyze(path, args)


if __name__ == '__main__':
    main()
