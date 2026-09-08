"""Black-box verifier tests; fixtures contain only public RFC 8032 values."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


PROBE = Path(__file__).resolve().parent / "tools" / "crypto_probe.py"
VECTORS = (
    {
        "public_key_hex": "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "payload_hex": "",
        "signature_hex": (
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
        ),
    },
    {
        "public_key_hex": "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "payload_hex": "72",
        "signature_hex": (
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
            "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
        ),
    },
)


class CryptoProbeTests(unittest.TestCase):
    def invoke(self, request, expected_code):
        self.assertTrue(PROBE.is_file(), "Ed25519 verification probe is not implemented")
        result = subprocess.run(
            [sys.executable, "-I", str(PROBE)], input=json.dumps(request),
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(expected_code, result.returncode, result.stdout + result.stderr)
        self.assertEqual("", result.stderr)
        return json.loads(result.stdout)

    def test_accepts_two_public_rfc_vectors(self):
        for vector in VECTORS:
            with self.subTest(payload=vector["payload_hex"]):
                report = self.invoke(vector, 0)
                self.assertIs(report["accepted"], True)
                self.assertEqual(64, report["signature_bytes"])
                self.assertFalse(report["compiled"])
                self.assertIn("_rust", report["module_files"])

    def test_rejects_modified_payload(self):
        request = dict(VECTORS[1], payload_hex="73")
        self.assertIs(self.invoke(request, 1)["accepted"], False)

    def test_rejects_modified_signature(self):
        request = dict(VECTORS[1], signature_hex="93" + VECTORS[1]["signature_hex"][2:])
        self.assertIs(self.invoke(request, 1)["accepted"], False)

    def test_rejects_signature_from_another_public_key(self):
        request = dict(VECTORS[1], public_key_hex=VECTORS[0]["public_key_hex"])
        self.assertIs(self.invoke(request, 1)["accepted"], False)

    def test_rejects_truncated_signature(self):
        request = dict(VECTORS[1], signature_hex=VECTORS[1]["signature_hex"][:-2])
        self.assertIs(self.invoke(request, 1)["accepted"], False)

    def test_rejects_invalid_public_key_length(self):
        request = dict(VECTORS[1], public_key_hex="00")
        self.assertIs(self.invoke(request, 1)["accepted"], False)

    def test_malformed_request_is_not_reported_as_signature_verification(self):
        for request in ({}, [], dict(VECTORS[1], payload_hex="zz")):
            with self.subTest(request=request):
                self.assertEqual({"error": "invalid_request"}, self.invoke(request, 2))


if __name__ == "__main__":
    unittest.main()
