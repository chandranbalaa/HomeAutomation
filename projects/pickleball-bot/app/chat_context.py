import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def is_admin(user_id):
    if user_id is None:
        return False

    configured = os.getenv("ADMIN_USER_IDS", "")
    admin_ids = {
        item.strip()
        for item in configured.split(",")
        if item.strip()
    }
    return str(user_id) in admin_ids


def resolve_group_id(update):
    chat = update.effective_chat
    user = update.effective_user

    if not chat:
        return None

    if chat.type in ("group", "supergroup"):
        return chat.id

    if chat.type == "private" and is_admin(
        user.id if user else None
    ):
        value = os.getenv("DEFAULT_GROUP_ID", "").strip()
        try:
            return int(value) if value else None
        except ValueError:
            return None

    return None
