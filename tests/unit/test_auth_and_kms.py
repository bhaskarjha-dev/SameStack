"""Unit tests for edge OIDC verification (IAP, ALB ES256, OIDC), GCP/AWS KMS receipt signing, and S2S auth."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from jwt.algorithms import ECAlgorithm

from samestack.auth import EdgeAuthVerifier, KmsReceiptSigner, client_auth_headers_from_env, gcp_s2s_headers


def _make_es256_pair() -> tuple[ec.EllipticCurvePrivateKey, dict[str, str]]:
    priv = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(ECAlgorithm.to_jwk(priv.public_key()))
    jwk["kid"] = "test-kid-1"
    return priv, jwk


def test_iap_jwt_verification_and_s2s_tenant_forwarding() -> None:
    priv, jwk = _make_es256_pair()
    aud = "/projects/12345/locations/asia-south1/services/citeright"
    token = jwt.encode(
        {
            "sub": "accounts.google.com:1001",
            "email": "reviewer@synthetic.local",
            "iss": "https://cloud.google.com/iap",
            "aud": aud,
            "exp": int(time.time()) + 300,
        },
        priv,
        algorithm="ES256",
        headers={"kid": "test-kid-1"},
    )
    verifier = EdgeAuthVerifier(auth_mode="iap", audience=aud, local_jwks={"keys": [jwk]})
    # Human user cannot spoof x-samestack-tenant header
    principal = verifier.verify_headers({"X-Goog-IAP-JWT-Assertion": token, "x-samestack-tenant": "tenant_b"})
    assert principal.auth_mode == "iap"
    assert principal.subject == "accounts.google.com:1001"
    assert principal.tenant_id == "tenant_a"

    # Trusted internal Cloud Run SA can forward tenant/sub context after cryptographic IAP check
    sa_tok = jwt.encode(
        {
            "sub": "dutybound-sa",
            "email": "dutybound-sa@demo-proj.iam.gserviceaccount.com",
            "iss": "https://cloud.google.com/iap",
            "aud": aud,
            "exp": int(time.time()) + 300,
        },
        priv,
        algorithm="ES256",
        headers={"kid": "test-kid-1"},
    )
    sa_principal = verifier.verify_headers(
        {"X-Goog-IAP-JWT-Assertion": sa_tok, "x-samestack-tenant": "tenant_b", "x-samestack-sub": "b@corp.in"}
    )
    assert sa_principal.tenant_id == "tenant_b"
    assert sa_principal.subject == "b@corp.in"

    with pytest.raises(HTTPException) as exc:
        verifier.verify_headers({})
    assert exc.value.status_code == 401


def test_alb_signer_mismatch_rejected() -> None:
    priv, jwk = _make_es256_pair()
    expected_arn = "arn:aws:elasticloadbalancing:ap-south-1:123456789012:loadbalancer/app/samestack/111"
    bad_token = jwt.encode(
        {"sub": "cognito-sub-1", "exp": int(time.time()) + 300},
        priv,
        algorithm="ES256",
        headers={
            "kid": "test-kid-1",
            "signer": "arn:aws:elasticloadbalancing:ap-south-1:999:loadbalancer/app/evil/222",
        },
    )
    verifier = EdgeAuthVerifier(auth_mode="alb", expected_alb_arn=expected_arn, local_jwks={"keys": [jwk]})
    with pytest.raises(HTTPException) as exc:
        verifier.verify_headers({"X-Amzn-Oidc-Data": bad_token})
    assert exc.value.status_code == 401

    good_token = jwt.encode(
        {"sub": "cognito-sub-1", "custom:tenant_id": "tenant_b", "exp": int(time.time()) + 300},
        priv,
        algorithm="ES256",
        headers={"kid": "test-kid-1", "signer": expected_arn},
    )
    principal = verifier.verify_headers({"X-Amzn-Oidc-Data": good_token})
    assert principal.tenant_id == "tenant_b"
    assert principal.auth_mode == "alb"


def test_kms_receipt_tamper_rejected() -> None:
    signer = KmsReceiptSigner(cloud_mode="local")
    receipt = signer.sign_receipt(
        approval_id="apr-01",
        action_hash="a" * 64,
        approver_sub="cco@synthetic.local",
        tenant_id="tenant_a",
    )
    assert signer.verify_receipt(receipt) is True

    tampered = dict(receipt)
    tampered["payload_b64"] = "e30="
    assert signer.verify_receipt(tampered) is False


def test_gcp_and_aws_kms_receipt_signers_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    pub_der = priv.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )

    class _FakeGcpKmsClient:
        def get_public_key(self, *, request: dict[str, Any]) -> Any:
            assert request["name"].endswith("/cryptoKeyVersions/1")
            return SimpleNamespace(pem=pub_pem.decode("utf-8"))

        def asymmetric_sign(self, *, request: dict[str, Any]) -> Any:
            digest = request["digest"]["sha256"]
            from cryptography.hazmat.primitives.asymmetric.utils import Prehashed

            sig = priv.sign(digest, ec.ECDSA(Prehashed(hashes.SHA256())))
            return SimpleNamespace(signature=sig)

    fake_kms_v1 = SimpleNamespace(KeyManagementServiceClient=_FakeGcpKmsClient)
    monkeypatch.setitem(sys.modules, "google.cloud.kms_v1", fake_kms_v1)

    gcp_signer = KmsReceiptSigner(
        cloud_mode="gcp",
        kms_key_resource="projects/demo/locations/asia-south1/keyRings/r/cryptoKeys/k",
    )
    gcp_rec = gcp_signer.sign_receipt(
        approval_id="apr-gcp-1", action_hash="b" * 64, approver_sub="cco@synthetic.local", tenant_id="tenant_a"
    )
    assert gcp_signer.verify_receipt(gcp_rec) is True
    assert gcp_rec["claims"]["iss"] == "samestack-kms-gcp"

    class _FakeBotoKms:
        def get_public_key(self, *, KeyId: str) -> dict[str, Any]:
            assert KeyId.startswith("arn:aws:kms")
            return {"PublicKey": pub_der}

        def sign(self, *, KeyId: str, Message: bytes, MessageType: str, SigningAlgorithm: str) -> dict[str, Any]:
            assert MessageType == "DIGEST" and SigningAlgorithm == "ECDSA_SHA_256"
            from cryptography.hazmat.primitives.asymmetric.utils import Prehashed

            return {"Signature": priv.sign(Message, ec.ECDSA(Prehashed(hashes.SHA256())))}

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(client=lambda svc, region_name=None: _FakeBotoKms()))
    aws_signer = KmsReceiptSigner(cloud_mode="aws", kms_key_resource="arn:aws:kms:ap-south-1:123:key/abc")
    aws_rec = aws_signer.sign_receipt(
        approval_id="apr-aws-1", action_hash="c" * 64, approver_sub="cco@synthetic.local", tenant_id="tenant_b"
    )
    assert aws_signer.verify_receipt(aws_rec) is True
    assert aws_rec["claims"]["iss"] == "samestack-kms-aws"


def test_client_auth_headers_and_gcp_s2s_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAMESTACK_BEARER_TOKEN", "tok-123")
    monkeypatch.setenv("SAMESTACK_IAP_TOKEN", "iap-456")
    monkeypatch.setenv("SAMESTACK_CLOUD", "gcp")
    monkeypatch.setenv("SAMESTACK_GCP_ID_TOKEN", "oidc-s2s-789")
    hdrs = client_auth_headers_from_env()
    assert hdrs["authorization"] == "Bearer tok-123"
    assert hdrs["x-goog-iap-jwt-assertion"] == "iap-456"

    s2s = asyncio.run(gcp_s2s_headers("https://tools.run.app/v1/execute"))
    assert s2s == {"authorization": "Bearer oidc-s2s-789"}
