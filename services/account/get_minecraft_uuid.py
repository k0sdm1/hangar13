from requests import get


API_MOJANG_URL = "https://api.mojang.com/users/profiles/minecraft/"


def _get_online_uuid(nickname: str) -> dict:
    result = get(API_MOJANG_URL + nickname).json()
    print(result)
    return result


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

    uuid_data = {"uuid": uuid_data["id"], "name": uuid_data["name"]}
    return {
        "errors": False,
        "message": f"Found the uuid of nickname={essay.minecraft_username}",
        "data": uuid_data,
    }
