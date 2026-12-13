"""Offline synthetic capture/shadow checks; no serial or cloud access on import."""
import argparse
import base64
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import types
import unittest
from unittest.mock import patch


def run_checks(root):
    root.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).resolve().parents[1] / 'tools' / 'capture_wifi_test.py'
    spec = importlib.util.spec_from_file_location('capture_wifi_test_synthetic', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    properties=dict(ts=1794100000,session_id='abcdef012345',posture_class=3,bad_duration_s=0,
                    pitch=-123,roll=45,motion_var=6,battery=255,fw_ver='0.2.0',trigger=2,ts_valid=1)
    service=dict(service_id='posture',properties=properties,event_time='20261108T030640Z')
    report={'services':[service]}
    shadow={'object_device_id':'synthetic-device','shadow':[{'service_id':'posture','reported':{
        'properties':copy.deepcopy(properties),'event_time':service['event_time']},'desired':{},'version':1}]}

    def lines_for(value,expected=report,ack=True):
        payload=json.dumps(value,ensure_ascii=False,separators=(',',':')).encode('utf-8')
        out=['\x1b[0;32mI (1) telemetry: WINDOW READY\x1b[0m',
             'CAPTURE_SYNC_SENT bytes=730a trigger=WINDOW_READY',
             'I (2) telemetry: REPORT_JSON '+json.dumps(expected,separators=(',',':')),
             'I (3) telemetry: REPORT QUEUED msg_id=17 bytes=300']
        if ack:
            out.append('I (4) iotda: PUBACK msg_id=17')
        out.append('I (5) telemetry: SHADOW REQUEST request_id=test1 msg_id=18 attempt=1')
        out.append('I (5) iotda: SHADOW_TOPIC topic=$oc/devices/synthetic-device/sys/shadow/get/response/request_id=test1')
        for offset in range(0,len(payload),71):
            out.append(f'I (6) iotda: SHADOW_CHUNK offset={offset} total={len(payload)} b64='+base64.b64encode(payload[offset:offset+71]).decode())
        out.extend([','.join(map(str,[1000000]+[0]*17)),','.join(map(str,[1050000]+[0]*17)),
                    'I (7) iotda: PUBACK msg_id=91'])
        return out

    positive=root/'synthetic_positive.log'
    positive.write_text('\n'.join(lines_for(shadow))+'\n',encoding='utf-8')
    result=subprocess.run([sys.executable,str(script),'--analyze',str(positive),'--mqtt','--sync'],capture_output=True,text=True,encoding='utf-8')
    assert result.returncode==0,result.stderr
    summary=json.loads(positive.with_suffix('.summary.json').read_text(encoding='utf-8'))
    validation=json.loads(positive.with_suffix('.shadow-validation.json').read_text(encoding='utf-8'))
    assert summary['samples']==2 and summary['mean_output_hz']==20
    assert summary['published_properties']==1 and summary['puback_matched_reports']==1
    assert summary['unmatched_puback_count']==1 and summary['all_queued_reports_pubacked']
    assert summary['sync_sent_count']==1 and summary['backend_persistence_verified'] is False
    assert validation['matches'] and validation['responses'][0]['received_message']==shadow
    checks=['CLI --analyze complete matching shadow and all 11 fields/event_time; sample/PUBACK statistics']
    wrong_request=[line.replace('request_id=test1', 'request_id=wrong') if 'SHADOW_TOPIC' in line else line for line in lines_for(shadow)]
    assert not module.telemetry_evidence(wrong_request)[3]['matches']
    checks.append('Response request_id without preceding request rejects shadow')
    missing_request=[line for line in lines_for(shadow) if 'SHADOW REQUEST' not in line]
    assert not module.telemetry_evidence(missing_request)[3]['matches']
    checks.append('Missing request evidence rejects shadow')
    wrong_device=copy.deepcopy(shadow)
    wrong_device['object_device_id']='different-device'
    assert not module.telemetry_evidence(lines_for(wrong_device))[3]['matches']
    checks.append('object_device_id differing from response topic rejects shadow')

    wrong=copy.deepcopy(shadow)
    wrong['shadow'][0]['reported']['properties']['pitch']=999
    _,_,_,validation=module.telemetry_evidence(lines_for(wrong))
    assert not validation['matches'] and any('pitch differs' in reason for reason in validation['responses'][0]['reasons'])
    checks.append('Changed property rejects shadow')
    wrong_time=copy.deepcopy(shadow)
    wrong_time['shadow'][0]['reported']['event_time']='20261108T030641Z'
    assert not module.telemetry_evidence(lines_for(wrong_time))[3]['matches']
    checks.append('Changed event_time rejects shadow')
    for field in module.FIELDS:
        missing=copy.deepcopy(shadow)
        del missing['shadow'][0]['reported']['properties'][field]
        assert not module.telemetry_evidence(lines_for(missing))[3]['matches'],field
    checks.append('Every missing contract property rejects shadow')
    missing=lines_for(shadow)
    missing=[line for line in missing if 'SHADOW_CHUNK offset=71 ' not in line]
    assert not module.telemetry_evidence(missing)[3]['matches']
    checks.append('Missing intermediate chunk rejects response')
    changed_total=lines_for(shadow)
    changed_total=[line.replace('offset=71 total=', 'offset=72 total=') for line in changed_total]
    assert not module.telemetry_evidence(changed_total)[3]['matches']
    checks.append('Non-contiguous offset rejects response')
    invalid=lines_for(shadow)
    index=next(i for i,line in enumerate(invalid) if 'SHADOW_CHUNK' in line)
    invalid[index]=invalid[index].split('b64=')[0]+'b64=!!!'
    assert not module.telemetry_evidence(invalid)[3]['matches']
    checks.append('Invalid base64 rejects response')
    _,queued,acks,validation=module.telemetry_evidence(lines_for(shadow,ack=False))
    assert queued[0]['puback_line'] is None and not any(ack['matched_report'] for ack in acks)
    checks.append('Shadow evidence and PUBACK evidence remain independent')
    no_shadow=['telemetry: REPORT_JSON '+json.dumps(report),'telemetry: REPORT QUEUED msg_id=1','iotda: PUBACK msg_id=1']
    assert not module.telemetry_evidence(no_shadow)[3]['matches']
    checks.append('PUBACK alone never counts as shadow/business success')
    assert not module.telemetry_evidence(lines_for(None))[3]['matches']
    checks.append('JSON null cannot count as valid shadow data')
    no_queue=['telemetry: REPORT_JSON '+json.dumps(report)]
    assert len(module.telemetry_evidence(no_queue)[1])==0
    checks.append('REPORT_JSON alone does not count as queued publication')
    combined=lines_for(wrong)+lines_for(shadow)
    validation=module.telemetry_evidence(combined)[3]
    assert len(validation['responses'])==2 and not validation['responses'][0]['matches'] and validation['latest_matches']
    checks.append('Multiple topics are reconstructed and compared independently')

    class FakeSerial:
        writes=[]
        def __init__(self,*args,**kwargs):
            self.parts=[b'telemetry: WINDOW RE',b'ADY\ntelemetry: WINDOW READY\n']
            self.in_waiting=100
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,*args):return self.parts.pop(0) if self.parts else b''
        def write(self,data):self.writes.append(data);return len(data)
    fake=types.SimpleNamespace(Serial=FakeSerial,SerialException=OSError)
    args=argparse.Namespace(sync=True,mqtt=True,reset=False,port='FAKE_ONLY',duration=1)
    ticks=iter(i*.1 for i in range(20))
    with patch.dict(sys.modules,serial=fake),patch.object(module,'ROOT',root),patch.object(module.time,'monotonic',side_effect=lambda:next(ticks)),contextlib.redirect_stdout(io.StringIO()):
        capture_path=module.capture(args)
    assert FakeSerial.writes==[b's\n'],FakeSerial.writes
    assert capture_path.name.startswith('iotda_telemetry_test_')
    assert capture_path.read_text(encoding='utf-8').count('CAPTURE_SYNC_SENT')==1
    checks.append('Mocked serial --sync sends exactly one s-newline after fragmented WINDOW READY; no hardware accessed')
    (root/'synthetic-test-results.json').write_text(json.dumps({'passed':len(checks),'checks':checks},ensure_ascii=False,indent=2),encoding='utf-8')
    return checks


class CaptureTelemetrySyntheticTests(unittest.TestCase):
    def test_eco_diagnostics_wait_for_ready_and_restore_quiet(self):
        import tempfile
        script = Path(__file__).resolve().parents[1] / 'tools' / 'capture_wifi_test.py'
        spec = importlib.util.spec_from_file_location('eco_capture_test', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class FakeSerial:
            writes = []
            def __init__(self, *args, **kwargs):
                self.parts = [b'Manual sync: type ', b's + Enter\nManual sync: type s + Enter\n',
                              b'telemetry: WINDOW READY\ntelemetry: WINDOW READY\n']
                self.in_waiting = 100
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, *args): return self.parts.pop(0) if self.parts else b''
            def write(self, data): self.writes.append(data); return len(data)
            def flush(self): pass
        args = argparse.Namespace(sync=True, mqtt=True, reset=False, diagnostics=True,
                                  port='FAKE_ONLY', duration=1)
        ticks = iter(i * .1 for i in range(20))
        with tempfile.TemporaryDirectory(prefix='eco-capture-') as temporary:
            fake = types.SimpleNamespace(Serial=FakeSerial, SerialException=OSError)
            with patch.dict(sys.modules, serial=fake), patch.object(module, 'ROOT', Path(temporary)), \
                    patch.object(module.time, 'monotonic', side_effect=lambda: next(ticks)), \
                    contextlib.redirect_stdout(io.StringIO()):
                path = module.capture(args)
            self.assertEqual(FakeSerial.writes, [b'v\n', b's\n', b'q\n'])
            self.assertIn('CAPTURE_DIAG_QUIET_SENT', path.read_text(encoding='utf-8'))

    def test_offline_shadow_and_serial_simulation(self):
        root = Path('D:/Espressif/measurements/synthetic_telemetry_validation')
        checks = run_checks(root)
        self.assertEqual(len(checks), 16)


if __name__ == '__main__':
    unittest.main()
