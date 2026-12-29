import json
import os


PATH_TO_WHITELIST = os.getenv("PATH_TO_WHITELIST")


def try_to_add_to_whitelist(user_id):
    from services.account.get_minecraft_uuid import get_online_uuid

    uuid = get_online_uuid(user_id)
    if uuid["errors"]:
        raise ValueError(f"User id={user_id} is not online!")
    data: list
    with open(PATH_TO_WHITELIST, "r", encoding="utf-8") as file:
        data = json.load(file)

    if uuid["data"] not in data:
        data.append(uuid["data"])
    else:
        print("Error: nickname already in whitelist.", uuid["data"])

    with open(PATH_TO_WHITELIST, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False)
