import importlib.util
import json
from pathlib import Path
import re
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('network_config_generator',
    Path(__file__).resolve().parents[1] / 'tools' / 'generate_network_config.py')
config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(config)


class NetworkConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='network-config-')
        self.addCleanup(self.tmp.cleanup)
        self.env = Path(self.tmp.name) / '.env'
        self.out = Path(self.tmp.name) / 'generated' / 'network_config.h'

    def write_env(self, ssid, password):
        self.env.write_text('WIFI_SSID=' + json.dumps(ssid) + '\nWIFI_PASSWORD=' +
                            json.dumps(password) + '\n', encoding='utf-8')

    def test_missing_configuration_disables_network(self):
        config.generate(self.env, self.out)
        self.assertIn('#define NETWORK_CONFIGURED 0', self.out.read_text())

    def test_exact_unicode_and_shell_characters_are_preserved(self):
        ssid, password = '测试热点 8241', 'Test&"\\$()pass'
        self.write_env(ssid, password)
        config.generate(self.env, self.out)
        for name, expected in [('SSID', ssid), ('PASSWORD', password)]:
            value = re.search(r'#define NETWORK_WIFI_' + name + r' "(.*)"', self.out.read_text()).group(1)
            data = bytes(int(octal, 8) for octal in re.findall(r'\\([0-7]{3})', value))
            self.assertEqual(data.decode('utf-8'), expected)

    def test_utf8_byte_limit_and_no_secret_in_errors(self):
        for ssid, password in [('网' * 11, 'private-password'), ('hotspot', 'short'),
                               ('hotspot', 'x' * 64)]:
            with self.subTest(case=len(ssid)):
                self.write_env(ssid, password)
                with self.assertRaises(ValueError) as result:
                    config.generate(self.env, self.out)
                self.assertNotIn(password, str(result.exception))
                self.assertFalse(self.out.exists())

    def test_rebuild_replaces_old_config(self):
        self.write_env('first', 'password-first')
        config.generate(self.env, self.out)
        self.write_env('second', 'password-second')
        config.generate(self.env, self.out)
        self.assertEqual(config.load_values(self.env)['WIFI_SSID'], 'second')
        self.env.unlink()
        config.generate(self.env, self.out)
        self.assertNotIn(config.c_literal('password-second'), self.out.read_text())

    def test_plain_and_single_quoted_values(self):
        self.env.write_text("# comment\nWIFI_SSID='test network'\nWIFI_PASSWORD=plain&pass\n",encoding='utf-8')
        self.assertEqual(config.load_values(self.env)['WIFI_PASSWORD'], 'plain&pass')
        config.generate(self.env, self.out)

    def test_iotda_disabled_without_secret(self):
        self.write_env('test', 'password-test')
        config.generate(self.env, self.out)
        self.assertIn('#define IOTDA_CONFIGURED 0', self.out.read_text())

    def test_iotda_credentials_enable_private_configuration(self):
        self.write_env('test', 'password-test')
        with self.env.open('a',encoding='utf-8') as f:
            f.write('IOTDA_HOST="test.example.com"\nIOTDA_DEVICE_ID="test-001"\nIOTDA_DEVICE_SECRET="test-device-secret"\n')
        config.generate(self.env, self.out)
        self.assertIn('#define IOTDA_CONFIGURED 1', self.out.read_text())
        self.assertNotIn('test-device-secret', self.out.read_text())

    def test_incomplete_iotda_credentials_rejected_without_leaking(self):
        self.write_env('test', 'password-test')
        with self.env.open('a',encoding='utf-8') as f:
            f.write('IOTDA_DEVICE_SECRET="private-device-secret"\n')
        with self.assertRaises(ValueError) as result:
            config.generate(self.env,self.out)
        self.assertNotIn('private-device-secret',str(result.exception))

    def test_ble_cloud_build_does_not_require_a_hardcoded_ssid(self):
        self.env.write_text(
            'BLE_PROV_POP=fixture-PoP_11\nIOTDA_HOST=example.invalid\n'
            'IOTDA_DEVICE_ID=test-001\nIOTDA_DEVICE_SECRET=test-secret\n', encoding='utf-8')
        config.generate(self.env, self.out, ble=True)
        header = self.out.read_text()
        self.assertIn('#define NETWORK_BLE_CONFIGURED 1', header)
        self.assertIn('#define NETWORK_CONFIGURED 0', header)
        self.assertIn('#define IOTDA_CONFIGURED 1', header)
        self.assertNotIn('fixture-PoP_11', header)
        with self.assertRaisesRegex(ValueError, 'IoTDA requires WIFI_SSID'):
            config.generate(self.env, self.out)

    def test_ble_rejects_missing_or_invalid_setup_code(self):
        for value in ('', 'short', 'invalid with spaces'):
            with self.subTest(length=len(value)):
                self.env.write_text('BLE_PROV_POP=' + value, encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'BLE_PROV_POP must contain') as result:
                    config.generate(self.env, self.out, ble=True)
                if value:
                    self.assertNotIn(value, str(result.exception))

    def test_bench_reports_require_explicit_boolean_opt_in(self):
        config.generate(self.env, self.out)
        self.assertIn('#define BENCH_REPORT_ENABLED 0', self.out.read_text())
        self.env.write_text('BENCH_REPORT_ENABLED=1\n', encoding='utf-8')
        config.generate(self.env, self.out)
        self.assertIn('#define BENCH_REPORT_ENABLED 1', self.out.read_text())
        self.env.write_text('BENCH_REPORT_ENABLED=maybe\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            config.generate(self.env, self.out)


if __name__ == '__main__':
    unittest.main()
