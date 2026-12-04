"""Unit tests for passwords, JWT tokens, and the rate limiter."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import fakeredis
import jwt
import pytest

from app.core.config import Settings
from app.security.passwords import hash_password, verify_password
from app.security.rate_limit import RateLimiter
from app.security.tokens import InvalidTokenError, create_access_token, decode_access_token


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, jwt_secret_key="s" * 48, bcrypt_rounds=4)  # type: ignore[call-arg]


class TestPasswords:
    def test_roundtrip_and_wrong_password(self) -> None:
        hashed = hash_password("correct horse battery", rounds=4)
        assert hashed.startswith("$2")
        assert verify_password("correct horse battery", hashed)
        assert not verify_password("wrong", hashed)

    def test_long_passwords_are_not_truncated(self) -> None:
        base = "x" * 80
        hashed = hash_password(base + "A", rounds=4)
        assert not verify_password(base + "B", hashed)  # differs only after byte 72

    def test_garbage_hash_is_rejected_not_crashing(self) -> None:
        assert not verify_password("x", "not-a-bcrypt-hash")


class TestTokens:
    def test_roundtrip(self, settings: Settings) -> None:
        uid = uuid.uuid4()
        token, expires_in = create_access_token(uid, "alice", settings)
        claims = decode_access_token(token, settings)
        assert claims.user_id == uid and claims.username == "alice"
        assert expires_in == settings.jwt_access_token_expire_minutes * 60

    def test_expired(self, settings: Settings) -> None:
        past = datetime.now(UTC) - timedelta(days=1)
        token, _ = create_access_token(uuid.uuid4(), "a", settings, now=past)
        with pytest.raises(InvalidTokenError, match="ExpiredSignature"):
            decode_access_token(token, settings)

    def test_wrong_secret_audience_issuer(self, settings: Settings) -> None:
        token, _ = create_access_token(uuid.uuid4(), "a", settings)
        for override in (
            {"jwt_secret_key": "t" * 48},
            {"jwt_audience": "other"},
            {"jwt_issuer": "evil"},
        ):
            other = Settings(_env_file=None, **{"jwt_secret_key": "s" * 48, **override})  # type: ignore[call-arg, arg-type]
            with pytest.raises(InvalidTokenError):
                decode_access_token(token, other)

    def test_alg_none_rejected(self, settings: Settings) -> None:
        forged = jwt.encode(
            {
                "sub": str(uuid.uuid4()),
                "iss": settings.jwt_issuer,
                "aud": settings.jwt_audience,
                "iat": 0,
                "exp": 9999999999,
                "type": "access",
            },
            key="",
            algorithm="none",
        )
        with pytest.raises(InvalidTokenError):
            decode_access_token(forged, settings)


class TestRateLimiter:
    def test_fixed_window(self) -> None:
        now = [1000.0]
        limiter = RateLimiter(fakeredis.FakeRedis(), window_seconds=60, clock=lambda: now[0])
        results = [limiter.hit("uploads", "u1", limit=3) for _ in range(4)]
        assert [r.allowed for r in results] == [True, True, True, False]
        assert results[-1].retry_after_seconds == 20  # 1000 % 60 = 40 -> 20s left
        assert limiter.hit("uploads", "u2", limit=3).allowed  # separate identity
        now[0] = 1021.0  # next window
        assert limiter.hit("uploads", "u1", limit=3).allowed


class TestProductionSafety:
    def test_production_refuses_placeholder_secrets(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
        monkeypatch.delenv("AUTH_BOOTSTRAP_ADMIN_PASSWORD", raising=False)
        with pytest.raises(ValueError, match="insecure configuration"):
            Settings(_env_file=None, app_env="production")  # type: ignore[call-arg]

    def test_production_accepts_real_secrets(self) -> None:
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            app_env="production",
            jwt_secret_key="k" * 40,
            auth_bootstrap_admin_password="a-strong-admin-password",
        )
        assert settings.insecure_defaults() == []
