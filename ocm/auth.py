"""Password hashing and session tokens. Standard library only."""
import hashlib
import hmac
import secrets

ITERATIONS = 240_000
ROLE_RANK = {"viewer": 1, "member": 2, "admin": 3, "owner": 4}
# minimum role needed per action
ACTION_ROLE = {
    "read": "viewer", "save": "member", "edit": "member", "delete_memory": "admin",
    "manage_members": "admin", "manage_connections": "admin",
    "delete_engine": "owner", "export": "member", "import": "member",
}


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return f"pbkdf2${ITERATIONS}${salt}${digest.hex()}"


def verify_password(password, stored):
    try:
        _, iterations, salt, expected = stored.split("$", 3)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(),
                                      bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, AttributeError):
        return False


def new_session_token():
    return "ocms_" + secrets.token_urlsafe(32)


def token_hash(token):
    return hashlib.sha256((token or "").encode()).hexdigest()


def role_allows(role, action):
    needed = ACTION_ROLE.get(action, "owner")
    return ROLE_RANK.get(role, 0) >= ROLE_RANK[needed]


def valid_username(name):
    return bool(name) and 2 <= len(name) <= 64 and all(
        c.isalnum() or c in "._-@ " for c in name)
