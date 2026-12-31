"""Token validation helpers."""


def verify_token(token: str) -> bool:
    """Verify non-empty JWT-like token."""
    return token.startswith("tok_") and len(token) > 8
