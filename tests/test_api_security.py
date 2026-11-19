import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from api import (
    _decode_jwt,
    _extract_company_id,
    _extract_role,
    _get_jwt_settings,
    _jwt_signing_key,
    _require_insecure_endpoint_enabled,
)


class APIAuthenticationTests(unittest.TestCase):
    def test_symmetric_jwt_requires_an_explicit_secret(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            _jwt_signing_key("HS256", "")
        self.assertEqual(raised.exception.status_code, 500)

    def test_symmetric_jwt_rejects_short_secrets(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            _jwt_signing_key("HS256", "short")
        self.assertEqual(raised.exception.status_code, 500)

    def test_jwt_role_is_required(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            _extract_role({})
        self.assertEqual(raised.exception.status_code, 403)

    def test_company_claim_must_be_a_positive_integer(self) -> None:
        self.assertEqual(_extract_company_id({"company_id": "4"}), 4)
        for value in (None, "invalid", "0", "-1"):
            with self.subTest(value=value):
                with self.assertRaises(HTTPException) as raised:
                    _extract_company_id({"company_id": value})
                self.assertEqual(raised.exception.status_code, 403)

    def test_unknown_jwt_algorithm_is_rejected(self) -> None:
        with patch.dict(os.environ, {"JWT_ALGORITHM": "none"}):
            with self.assertRaises(HTTPException) as raised:
                _get_jwt_settings()
        self.assertEqual(raised.exception.status_code, 500)

    def test_jwt_requires_configured_issuer_and_audience(self) -> None:
        settings = {
            "JWT_SECRET": "x" * 32,
            "JWT_ALGORITHM": "HS256",
            "JWT_ISSUER": "",
            "JWT_AUDIENCE": "",
        }
        with patch.dict(os.environ, settings):
            with self.assertRaises(HTTPException) as raised:
                _decode_jwt("not-a-token")
        self.assertEqual(raised.exception.status_code, 500)

    def test_unauthenticated_routes_are_disabled_by_default(self) -> None:
        with patch.dict(os.environ, {"ENABLE_INSECURE_ENDPOINTS": ""}):
            with self.assertRaises(HTTPException) as raised:
                _require_insecure_endpoint_enabled()
        self.assertEqual(raised.exception.status_code, 404)

    def test_unauthenticated_routes_require_explicit_local_opt_in(self) -> None:
        with patch.dict(os.environ, {"ENABLE_INSECURE_ENDPOINTS": "true"}):
            _require_insecure_endpoint_enabled()


if __name__ == "__main__":
    unittest.main()
