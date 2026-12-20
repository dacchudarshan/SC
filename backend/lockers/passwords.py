import bcrypt
from django.contrib.auth.hashers import check_password


def hash_password(password):
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=10)).decode("ascii")


def verify_password(password, encoded):
    if encoded.startswith(("$2a$", "$2b$", "$2y$")):
        try:
            return bcrypt.checkpw(password.encode("utf-8"), encoded.encode("ascii"))
        except (UnicodeEncodeError, ValueError):
            return False
    return check_password(password, encoded)
