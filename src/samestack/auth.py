"""Cloud-agnostic edge OIDC verification (IAP, ALB ES256, OIDC) and KMS asymmetric receipt signing."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException, status

_IAP_JWKS_URL = "https://www.gstatic.com/iap/verify/public_key-jwk"
_GCP_META_ID_URL = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity"
_ID_TOKEN_CACHE: dict[str, tuple[str, float]] = {}


@dataclass(frozen=True, slots=True)
class Principal:
    """Verified caller identity extracted from edge assertions or OIDC bearer tokens."""

    subject: str
    tenant_id: str
    groups: tuple[str, ...]
    scopes: tuple[str, ...]
    auth_mode: str


class EdgeAuthVerifier:
    """Verifies IAP, AWS ALB ES256, generic OIDC JWTs, or local dev-insecure headers."""

    def __init__(
        self,
        *,
        auth_mode: str | None = None,
        issuer: str | None = None,
        audience: str | None = None,
        jwks_url: str | None = None,
        expected_alb_arn: str | None = None,
        local_jwks: dict[str, Any] | None = None,
    ) -> None:
        self.auth_mode = auth_mode or os.getenv("SAMESTACK_AUTH_MODE", "dev-insecure")
        self.issuer = issuer or os.getenv("OAUTH_ISSUER", "")
        self.audience = audience or os.getenv("OAUTH_AUDIENCE", "")
        self.jwks_url = jwks_url or os.getenv("OAUTH_JWKS_URL", "")
        self.expected_alb_arn = expected_alb_arn or os.getenv("ALB_EXPECTED_ARN", "")
        self.local_jwks = local_jwks
        self._key_cache: dict[str, Any] = {}

    def verify_headers(self, headers: Mapping[str, str]) -> Principal:
        norm = {k.lower(): v for k, v in headers.items()}
        mode = self.auth_mode

        if mode == "iap":
            token = norm.get("x-goog-iap-jwt-assertion", "")
            if not token:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Missing X-Goog-IAP-JWT-Assertion header",
                )
            return self._verify_iap(token, headers=norm)

        if mode == "alb":
            token = norm.get("x-amzn-oidc-data", "")
            if not token:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Missing X-Amzn-Oidc-Data header",
                )
            return self._verify_alb(token)

        if mode == "oidc":
            authz = norm.get("authorization", "")
            if not authz.lower().startswith("bearer "):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Missing Bearer token",
                )
            return self._verify_oidc(authz.split(" ", 1)[1].strip())

        if mode == "dev-insecure":
            sub = norm.get("x-samestack-sub", "dev-analyst@synthetic.local")
            tenant = norm.get("x-samestack-tenant", "tenant_a")
            scopes_raw = norm.get("x-samestack-scopes", "citeright:read dutybound:run")
            groups_raw = norm.get("x-samestack-groups", f"{tenant},compliance")
            return Principal(
                subject=sub,
                tenant_id=tenant,
                groups=tuple(g.strip() for g in groups_raw.split(",") if g.strip()),
                scopes=tuple(s.strip() for s in scopes_raw.replace(",", " ").split() if s.strip()),
                auth_mode="dev-insecure",
            )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unsupported SAMESTACK_AUTH_MODE: {mode}",
        )

    def _resolve_jwk(self, kid: str, source_url: str) -> Any:
        if self.local_jwks is not None:
            for jwk in self.local_jwks.get("keys", []):
                if jwk.get("kid") == kid:
                    return jwt.PyJWK.from_dict(jwk).key
        if source_url in self._key_cache:
            cached = self._key_cache[source_url]
            if kid in cached:
                return cached[kid]
        if source_url and Path(source_url).exists():
            data = json.loads(Path(source_url).read_text(encoding="utf-8"))
        else:
            resp = httpx.get(source_url, timeout=5.0)
            resp.raise_for_status()
            data = resp.json()
        key_map = {k["kid"]: jwt.PyJWK.from_dict(k).key for k in data.get("keys", []) if "kid" in k}
        self._key_cache[source_url] = key_map
        if kid not in key_map:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown JWT kid")
        return key_map[kid]

    def _verify_iap(self, token: str, *, headers: Mapping[str, str] | None = None) -> Principal:
        try:
            header = jwt.get_unverified_header(token)
            key = self._resolve_jwk(str(header.get("kid", "")), self.jwks_url or _IAP_JWKS_URL)
            claims = jwt.decode(
                token,
                key=key,
                algorithms=["ES256"],
                audience=self.audience or None,
                issuer="https://cloud.google.com/iap",
                options={"verify_aud": bool(self.audience)},
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid IAP JWT: {exc}"
            ) from exc
        return _principal_from_claims(claims, auth_mode="iap", headers=headers)

    def _verify_alb(self, token: str) -> Principal:
        try:
            header = jwt.get_unverified_header(token)
            signer = str(header.get("signer", ""))
            if not self.expected_alb_arn:
                raise ValueError("ALB_EXPECTED_ARN must be configured in alb auth mode")
            if signer != self.expected_alb_arn:
                raise ValueError(f"ALB JWT signer mismatch: got '{signer}'")
            kid = str(header.get("kid", ""))
            if self.local_jwks is not None:
                key = self._resolve_jwk(kid, "")
            else:
                region = os.getenv("AWS_REGION", "ap-south-1")
                url = self.jwks_url or f"https://public-keys.auth.elb.{region}.amazonaws.com/{kid}"
                if url in self._key_cache and "pem" in self._key_cache[url]:
                    key = self._key_cache[url]["pem"]
                else:
                    resp = httpx.get(url, timeout=5.0)
                    resp.raise_for_status()
                    key = resp.text
                    self._key_cache[url] = {"pem": key}
            claims = jwt.decode(
                token,
                key=key,
                algorithms=["ES256"],
                options={"verify_aud": False},
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid ALB JWT: {exc}"
            ) from exc
        return _principal_from_claims(claims, auth_mode="alb")

    def _verify_oidc(self, token: str) -> Principal:
        try:
            header = jwt.get_unverified_header(token)
            key = self._resolve_jwk(str(header.get("kid", "")), self.jwks_url)
            claims = jwt.decode(
                token,
                key=key,
                algorithms=["ES256", "RS256"],
                audience=self.audience or None,
                issuer=self.issuer or None,
                options={"verify_aud": bool(self.audience), "verify_iss": bool(self.issuer)},
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid OIDC JWT: {exc}"
            ) from exc
        return _principal_from_claims(claims, auth_mode="oidc")


def _principal_from_claims(
    claims: dict[str, Any],
    *,
    auth_mode: str,
    headers: Mapping[str, str] | None = None,
) -> Principal:
    sub = str(claims.get("sub") or claims.get("email") or "anonymous")
    email = str(claims.get("email") or "")
    trusted_s2s = auth_mode == "iap" and email.endswith(".gserviceaccount.com") and headers is not None
    tenant = (str(headers.get("x-samestack-tenant") or "") if trusted_s2s and headers is not None else "") or str(
        claims.get("custom:tenant_id") or claims.get("tenant_id") or "tenant_a"
    )
    if trusted_s2s and headers is not None and headers.get("x-samestack-sub"):
        sub = str(headers["x-samestack-sub"])
    raw_groups = claims.get("cognito:groups") or claims.get("groups") or [tenant]
    groups = tuple(str(g) for g in raw_groups) if isinstance(raw_groups, list) else (str(raw_groups),)
    if trusted_s2s and headers is not None and headers.get("x-samestack-scopes"):
        raw_scopes: Any = headers["x-samestack-scopes"]
    else:
        raw_scopes = claims.get("scope", "citeright:read dutybound:run")
    scopes = (
        tuple(str(s) for s in raw_scopes.replace(",", " ").split() if s)
        if isinstance(raw_scopes, str)
        else tuple(str(s) for s in raw_scopes)
    )
    return Principal(
        subject=sub,
        tenant_id=tenant,
        groups=groups,
        scopes=scopes,
        auth_mode=auth_mode,
    )


def client_auth_headers_from_env() -> dict[str, str]:
    """Return optional edge auth headers configured in env for live cloud/authenticated HTTP calls."""
    hdrs: dict[str, str] = {}
    bearer = os.getenv("SAMESTACK_BEARER_TOKEN", "").strip()
    if bearer:
        hdrs["authorization"] = f"Bearer {bearer}"
    iap_tok = os.getenv("SAMESTACK_IAP_TOKEN", "").strip()
    if iap_tok:
        hdrs["x-goog-iap-jwt-assertion"] = iap_tok
    alb_tok = os.getenv("SAMESTACK_ALB_TOKEN", "").strip()
    if alb_tok:
        hdrs["x-amzn-oidc-data"] = alb_tok
    return hdrs


async def fetch_gcp_identity_token(audience: str) -> str | None:
    """Fetch a GCP Metadata Server OIDC ID token for service-to-service Cloud Run IAM / IAP calls."""
    override = os.getenv("SAMESTACK_GCP_ID_TOKEN", "").strip()
    if override:
        return override
    if not audience:
        return None
    cached = _ID_TOKEN_CACHE.get(audience)
    now = time.monotonic()
    if cached and cached[1] > now + 60.0:
        return cached[0]
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(
                _GCP_META_ID_URL,
                params={"audience": audience, "format": "full"},
                headers={"Metadata-Flavor": "Google"},
            )
            resp.raise_for_status()
            token = resp.text.strip()
            if token:
                _ID_TOKEN_CACHE[audience] = (token, now + 1800.0)
                return token
    except Exception:
        return None
    return None


async def gcp_s2s_headers(target_url: str, *, explicit_audience: str = "") -> dict[str, str]:
    """Build Authorization Bearer header with a GCP OIDC identity token when running on GCP HTTPS endpoints."""
    if os.getenv("SAMESTACK_CLOUD", "local") != "gcp" or not target_url.startswith("https://"):
        return {}
    parsed = urlparse(target_url)
    default_aud = f"{parsed.scheme}://{parsed.netloc}"
    audience = explicit_audience.strip() or default_aud
    token = await fetch_gcp_identity_token(audience)
    if not token:
        return {}
    return {"authorization": f"Bearer {token}"}


@dataclass(slots=True)
class KmsReceiptSigner:
    """Asymmetric P-256 approval receipt signer backed by Cloud KMS, AWS KMS, or local ephemeral ECDSA."""

    cloud_mode: str = field(default_factory=lambda: os.getenv("SAMESTACK_CLOUD", "local"))
    kms_key_resource: str = field(default_factory=lambda: os.getenv("KMS_KEY_RESOURCE", ""))
    _private_key: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.generate_private_key(ec.SECP256R1()),
        init=False,
    )

    def _resolve_gcp_key_version_name(self, client: Any | None = None) -> str:
        if "/cryptoKeyVersions/" in self.kms_key_resource:
            return self.kms_key_resource
        ver = os.getenv("KMS_KEY_VERSION", "").strip()
        if ver and ver != "auto":
            return f"{self.kms_key_resource}/cryptoKeyVersions/{ver}"
        if client is not None and ver == "auto":
            versions = list(client.list_crypto_key_versions(request={"parent": self.kms_key_resource}))
            enabled = [
                str(v.name)
                for v in versions
                if str(getattr(v, "state", "")) in {"1", "CryptoKeyVersionState.ENABLED"}
            ]
            if enabled:
                return enabled[-1]
        return f"{self.kms_key_resource}/cryptoKeyVersions/1"

    @property
    def public_pem(self) -> bytes:
        if self.cloud_mode == "gcp" and self.kms_key_resource:
            from google.cloud import kms_v1

            client = kms_v1.KeyManagementServiceClient()
            ver_name = self._resolve_gcp_key_version_name(client)
            pub_resp = client.get_public_key(request={"name": ver_name})
            return str(pub_resp.pem).encode("utf-8")
        if self.cloud_mode == "aws" and self.kms_key_resource:
            import boto3

            kms = boto3.client("kms", region_name=os.getenv("AWS_REGION", "ap-south-1"))
            der = kms.get_public_key(KeyId=self.kms_key_resource)["PublicKey"]
            pub = serialization.load_der_public_key(der)
            return pub.public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        return self._private_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )

    def sign_receipt(
        self,
        *,
        approval_id: str,
        action_hash: str,
        approver_sub: str,
        tenant_id: str,
    ) -> dict[str, Any]:
        jti = f"jti-{uuid.uuid4().hex[:16]}"
        now = datetime.now(UTC)
        claims = {
            "jti": jti,
            "iss": f"samestack-kms-{self.cloud_mode}",
            "sub": approver_sub,
            "tenant_id": tenant_id,
            "approval_id": approval_id,
            "action_hash": action_hash,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=1)).timestamp()),
        }
        payload_bytes = json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8")

        if self.cloud_mode == "gcp" and self.kms_key_resource:
            from google.cloud import kms_v1

            client = kms_v1.KeyManagementServiceClient()
            ver_name = self._resolve_gcp_key_version_name(client)
            digest = hashlib.sha256(payload_bytes).digest()
            resp = client.asymmetric_sign(request={"name": ver_name, "digest": {"sha256": digest}})
            sig = bytes(resp.signature)
        elif self.cloud_mode == "aws" and self.kms_key_resource:
            import boto3

            kms = boto3.client("kms", region_name=os.getenv("AWS_REGION", "ap-south-1"))
            digest = hashlib.sha256(payload_bytes).digest()
            sig = kms.sign(
                KeyId=self.kms_key_resource,
                Message=digest,
                MessageType="DIGEST",
                SigningAlgorithm="ECDSA_SHA_256",
            )["Signature"]
        else:
            sig = self._private_key.sign(payload_bytes, ec.ECDSA(hashes.SHA256()))

        return {
            "receipt_jti": jti,
            "claims": claims,
            "payload_b64": base64.urlsafe_b64encode(payload_bytes).decode("ascii"),
            "signature_b64": base64.urlsafe_b64encode(sig).decode("ascii"),
            "key_ref": self.kms_key_resource or f"local-ephemeral-p256-{self.cloud_mode}",
        }

    def verify_receipt(self, receipt: dict[str, Any]) -> bool:
        payload_bytes = base64.urlsafe_b64decode(receipt["payload_b64"].encode("ascii"))
        sig = base64.urlsafe_b64decode(receipt["signature_b64"].encode("ascii"))
        pub = serialization.load_pem_public_key(self.public_pem)
        if not isinstance(pub, ec.EllipticCurvePublicKey):
            return False
        try:
            pub.verify(sig, payload_bytes, ec.ECDSA(hashes.SHA256()))
            return True
        except Exception:
            return False
