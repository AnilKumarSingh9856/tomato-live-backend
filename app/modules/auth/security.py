"""Password hashing and JWT security operations."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from pwdlib import PasswordHash

from app.core.config import AuthSettings


class SecurityService:
    """Manage password hashing and access token operations."""

    def __init__(self, settings: AuthSettings) -> None:
        self.settings = settings
        self._secret_key = settings.secret_key.get_secret_value()
        self._password_hash = PasswordHash.recommended()

    def hash_password(self, password: str) -> str:
        """Hash a plaintext password using Argon2id."""
        return self._password_hash.hash(password)

    def verify_password(
        self,
        password: str,
        password_hash: str,
    ) -> bool:
        """Verify a plaintext password against its stored hash."""
        return self._password_hash.verify(password, password_hash)

    def create_access_token(self, user_id: UUID) -> str:
        """Generate a signed access token for a user."""
        now = datetime.now(UTC)

        expires_at = now + timedelta(
            minutes=self.settings.access_token_expire_minutes,
        )

        payload = {
            "sub": str(user_id),
            "iss": self.settings.issuer,
            "aud": self.settings.audience,
            "iat": now,
            "nbf": now,
            "exp": expires_at,
            "jti": str(uuid4()),
            "token_type": "access",
        }

        return jwt.encode(
            payload,
            self._secret_key,
            algorithm=self.settings.algorithm,
        )

    def decode_access_token(self, token: str) -> UUID:
        """Validate an access token and return its user identifier."""
        payload = jwt.decode(
            token,
            self._secret_key,
            algorithms=[self.settings.algorithm],
            issuer=self.settings.issuer,
            audience=self.settings.audience,
            options={
                "require": [
                    "sub",
                    "iss",
                    "aud",
                    "iat",
                    "nbf",
                    "exp",
                    "jti",
                    "token_type",
                ],
            },
        )

        if payload["token_type"] != "access":
            raise jwt.InvalidTokenError("Invalid token type")

        try:
            return UUID(payload["sub"])
        except (ValueError, TypeError, AttributeError) as exc:
            raise jwt.InvalidTokenError("Invalid token subject") from exc
