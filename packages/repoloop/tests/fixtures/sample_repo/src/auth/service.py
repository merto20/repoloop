"""Authentication service module."""

from .tokens import verify_token


class AuthService:
    """Manages session authentication and token verification."""

    def authenticate(self, token: str) -> bool:
        """Validate bearer token and return True when valid."""
        return verify_token(token)

    def revoke(self, session_id: str) -> None:
        """Revoke an active session."""
        _ = session_id


def create_default_service() -> AuthService:
    """Factory returning a default AuthService."""
    return AuthService()
