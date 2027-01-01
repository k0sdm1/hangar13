import re

from requests import get
from requests.exceptions import RequestException


API_MOJANG_URL = "https://api.mojang.com/users/profiles/minecraft/"
MOJANG_TIMEOUT = 10
# Same rule the essay form enforces: 3-16 letters, digits or underscore.
NICKNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")


def _get_online_uuid(nickname: str) -> dict:
    result = get(API_MOJANG_URL + nickname).json()
    print(result)
    return result


def _convert_plain_uuid_into_dash_separated(uuid: str):
    """
    From the plain non separated uuid conversts the string
    into separated with style 8-4-4-4-12.
    """
    return f"{uuid[:8]}-{uuid[8:12]}-{uuid[12:16]}-{uuid[16:20]}-{uuid[20:]}"


def get_online_uuid(pk):
    from apps.community.models import Essay

    essay = Essay.objects.filter(
        user_id=pk,
        status=Essay.Status.APPROVED,
    ).first()

    if not essay:
        return {
            "errors": True,
            "message": f"There's no approved essays for user with id={pk}",
        }
    uuid_data = _get_online_uuid(essay.minecraft_username)
    print(uuid_data)
    if "errorMessage" in uuid_data:
        return {
            "errors": True,
            "message": uuid_data["errorMessage"],
        }

    uuid_data = {
        "uuid": _convert_plain_uuid_into_dash_separated(uuid_data["id"]),
        "name": uuid_data["name"],
    }
    return {
        "errors": False,
        "message": f"Found the uuid of nickname={essay.minecraft_username}",
        "data": uuid_data,
    }


def check_minecraft_nickname(nickname: str) -> dict:
    """Checks whether a nickname exists in the official Mojang profile
    service. Unlike get_online_uuid, no approved essay is required: a
    warden verifies the candidate's nickname before judging the essay.
    A name Mojang does not know is a valid answer (found=False), not
    an error — only malformed input or a failing upstream is an error."""
    nickname = nickname.strip()
    if not NICKNAME_RE.match(nickname):
        return {
            "errors": True,
            "message": (
                "A Minecraft nickname is 3-16 characters long and may "
                "contain only letters, digits and underscore."
            ),
        }
    try:
        response = get(API_MOJANG_URL + nickname, timeout=MOJANG_TIMEOUT)
    except RequestException:
        return {
            "errors": True,
            "message": "Could not reach the Mojang service.",
        }
    if response.status_code == 404:
        return {
            "errors": False,
            "message": f"Nickname {nickname} was not found in Mojang profiles.",
            "data": {"found": False, "name": nickname},
        }
    if response.status_code != 200:
        return {
            "errors": True,
            "message": f"Mojang service responded with status {response.status_code}.",
        }
    try:
        profile = response.json()
    except ValueError:
        return {
            "errors": True,
            "message": "Mojang service returned an unexpected response.",
        }
    return {
        "errors": False,
        "message": f"Found the nickname {profile.get('name')}.",
        "data": {
            "found": True,
            "name": profile.get("name"),
            "uuid": profile.get("id"),
        },
    }
