import hashlib, secrets, os, logging
from fastapi import Header,  Depends, HTTPException, status
from dotenv import load_dotenv
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError

logger = logging.getLogger(__name__)

env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
load_dotenv(env_path)

def parse_api_key_dict(env_var_name, fallback_var_name) -> dict[str, str]:
    raw = os.getenv(env_var_name) or os.getenv(fallback_var_name) or ""
    keys_dict: dict[str, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            label, secret_val = item.split(":", 1)
            keys_dict[label.strip()] = secret_val.strip()
        else:
            keys_dict[f"key_{len(keys_dict) + 1}"] = item

    return keys_dict

ADMIN_API_KEYS = parse_api_key_dict("ADMIN_API_KEYS", "ADMIN_API_KEY")
RASP_API_KEYS = parse_api_key_dict("RASP_API_KEYS", "RASP_API_KEY")

if not ADMIN_API_KEYS or not RASP_API_KEYS:
    logger.critical("BRAK KLUCZY API w zmiennych srodowiskowych!")
    raise RuntimeError("BRAK KLUCZY API w zmiennych srodowiskowych!")

PIN_PEPPER = os.getenv("PIN_PEPPER")
if not PIN_PEPPER:
    logger.critical("Brak zmiennej PIN_PEPPER w zmiennych srodowiskowych!")
    raise RuntimeError("Brak zmiennej PIN_PEPPER w zmiennych srodowiskowych!")

ph = PasswordHasher()
DUMMY_HASH = ph.hash("dummy_password_for_timing_protection")

def find_matching_label(provided_key, valid_keys: dict[str, str]) -> str | None:
    if not provided_key:
        return None
    provided_bytes = provided_key.encode("utf-8")
    matched_label = None

    for label, secret_val in valid_keys.items():
        if secrets.compare_digest(provided_bytes, secret_val.encode("utf-8")):
            matched_label = label

    return matched_label


def verify_admin_api_key(x_api_key: str = Header(None, alias="x-api-key")) -> str:
    owner = find_matching_label(x_api_key, ADMIN_API_KEYS)
    if not owner:
        reason = "brak naglowka x-api-key" if not x_api_key else "nieprawidlowy klucz API"
        logger.warning(f"Odrzucono probe dostepu do zasobow ADMIN ({reason})")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ERROR: Brak uprawnien administratora"
        )
    logger.info(f"Autoryzacja ADMINA poprawna (owner={owner})")
    return x_api_key

def verify_rasp_api_key(x_api_key: str = Header(None, alias="x-api-key")) -> str:
    owner = find_matching_label(x_api_key, RASP_API_KEYS)
    if not owner:
        reason = "brak naglowka x-api-key" if not x_api_key else "nieprawidlowy klucz API"
        logger.warning(f"Odrzucono probe dostepu urzadzenia IoT ({reason})")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ERROR: Brak autoryzacji urzadzenia IoT (nieprawidlowy API KEY)"
        )
    logger.info(f"Autoryzacja MASZYNY poprawna (owner={owner})")
    return owner

def verify_rasp_machine_access(machine_id: str, owner: str = Depends(verify_rasp_api_key)) -> str:
    if owner.upper() != machine_id.upper():
        logger.warning(
            f"Odrzucono probe dostepu: klucz owner={owner} probowal uzyc zasobu machine_id={machine_id}"
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ERROR: Klucz API nie ma uprawnien do tej maszyny"
        )
    return owner


def hash_password(password: str) -> str:
    return ph.hash(password)

def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return ph.verify(hashed_password, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def hash_secret(secret_data) -> str:
    salted = f"{PIN_PEPPER}:{secret_data}".encode("utf-8")
    return hashlib.sha256(salted).hexdigest()

def generate_pin_code() -> tuple[str, str]:
    pin = "".join(str(secrets.randbelow(10)) for _ in range(6))
    return pin, hash_secret(pin)

def generate_session_token() -> tuple[str, str]:
    token = secrets.token_hex(32)
    return token, hash_secret(token)

