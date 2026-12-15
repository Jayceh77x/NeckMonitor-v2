"""Validate both upload channels without live network or database connections."""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.api import iotda
from app.schemas import EventCreate, IoTDAPostureProperties, QueuedPostureEvent


def posture_payload():
    return {
        "ts": 1793629800,
        "session_id": "a1b2c3d4e5f6",
        "posture_class": 2,
        "bad_duration_s": 15,
        "pitch": 3200,
        "roll": 120,
        "motion_var": 340,
        "battery": 88,
        "fw_ver": "0.4.3",
        "trigger": 2,
        "ts_valid": 1,
    }


def event_time(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class PropertiesValidationTest(unittest.TestCase):
    def test_ordinary_iotda_report_requires_each_contract_field(self):
        for field in posture_payload():
            with self.subTest(field=field):
                props = posture_payload()
                props.pop(field)
                with self.assertRaises(ValidationError):
                    IoTDAPostureProperties.model_validate(props)

    def test_baseline_keeps_short_form(self):
        baseline = {"ts": 1793629800, "battery": 70, "fw_ver": "0.3.0-wear", "trigger": 3, "ts_valid": 1}
        props = IoTDAPostureProperties.model_validate(baseline)
        props.validate_event_time(event_time(props.ts))
        self.assertIsNone(props.session_id)
        self.assertIsNone(props.posture_class)
        EventCreate.model_validate({**baseline, "device_id": "neck-001"})

    def test_event_time_is_required_excluded_and_equal_as_applicable(self):
        valid = IoTDAPostureProperties.model_validate(posture_payload())
        valid.validate_event_time(event_time(valid.ts))
        for bad_time in (None, "20261102T143100Z", "2026-11-02T14:30:00Z", 1793629800):
            with self.subTest(bad_time=bad_time), self.assertRaises(ValueError):
                valid.validate_event_time(bad_time)
        unsynced = IoTDAPostureProperties.model_validate({**posture_payload(), "ts_valid": 0})
        unsynced.validate_event_time()
        for invalid in (None, event_time(valid.ts)):
            with self.assertRaises(ValueError):
                unsynced.validate_event_time(invalid)

    def test_numeric_and_version_validation(self):
        for key, value in (("battery", "88"), ("pitch", True), ("fw_ver", "v0.4.3"),
                           ("fw_ver", "00.4.3"), ("fw_ver", "0.4.3-01"), ("fw_ver", "")):
            with self.subTest(key=key, value=value), self.assertRaises(ValidationError):
                IoTDAPostureProperties.model_validate({**posture_payload(), key: value})

    def test_manual_report_retains_its_shape_but_rejects_missing_metrics(self):
        payload = {"device_id": "neck-001", **posture_payload()}
        self.assertEqual(EventCreate.model_validate(payload).as_properties().ts_valid, 0)
        payload.pop("pitch")
        with self.assertRaises(ValidationError):
            EventCreate.model_validate(payload)

    def test_queued_device_id_rejects_blank_and_non_printable_values(self):
        payload = {"device_id": "neck-001", **posture_payload()}
        self.assertEqual(QueuedPostureEvent.model_validate(payload).device_id, "neck-001")
        for device_id in ("", " ", "\t", "neck\n001", "neck\x00001"):
            with self.subTest(device_id=repr(device_id)), self.assertRaises(ValidationError):
                QueuedPostureEvent.model_validate({**payload, "device_id": device_id})


class IoTDAValidationTest(unittest.IsolatedAsyncioTestCase):
    def make_request(self, services, *, device_id="neck-001", product_id="demo"):
        request = SimpleNamespace(json=AsyncMock(return_value={
            "event_time_ms": 1793629800123,
            "request_id": "test",
            "notify_data": {
                "header": {"device_id": device_id, "product_id": product_id, "tags": {}},
                "body": {"services": services},
            },
        }))
        return request

    async def test_invalid_items_do_not_discard_the_other_services(self):
        props = posture_payload()
        valid = {"service_id": "posture", "properties": props, "event_time": event_time(props["ts"])}
        request = self.make_request([
            11, {**valid, "properties": []}, {**valid, "event_time": "invalid"},
            {**valid, "service_id": "other"}, {**valid, "platform_extra": True},
        ])
        with patch.object(iotda, "require_iotda_callback"), patch.object(iotda, "ingest_event") as ingest:
            result = await iotda.push(request, SimpleNamespace(db=None))
        self.assertEqual(result.result_code, 0)
        ingest.assert_called_once()
        self.assertEqual(ingest.call_args.args[1], "neck-001")
        self.assertEqual(ingest.call_args.args[2].ts, props["ts"])

    async def test_invalid_header_stays_compatible_without_ingesting(self):
        for metadata in ({"device_id": "x" * 65}, {"device_id": "with space"}, {"product_id": "x" * 65}):
            with self.subTest(metadata=metadata):
                request = self.make_request([], **metadata)
                with patch.object(iotda, "ingest_event") as ingest:
                    result = await iotda.push(request, SimpleNamespace(db=None))
                self.assertEqual(result.result_code, 0)
                ingest.assert_not_called()

    async def test_authorization_failure_is_not_acknowledged(self):
        request = self.make_request([])
        with patch.object(iotda, "require_iotda_callback", side_effect=HTTPException(403)):
            with self.assertRaises(HTTPException) as denied:
                await iotda.push(request, SimpleNamespace(db=None))
        self.assertEqual(denied.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
