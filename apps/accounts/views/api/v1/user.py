from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.models import ONLINE_WINDOW, CustomUser


class UserViewSet(viewsets.ViewSet):
    @action(detail=False, methods=["POST"])
    def is_username_available(self, request):
        """
        Returns True if username is available.
        """
        data = request.data
        if "username" not in data:
            return Response(
                {"errors": True, "message": "No username in the payload"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            username = str(data["username"])
            return Response(
                {
                    "errors": False,
                    "message": "",
                    "data": {
                        "result": not CustomUser.objects.filter(
                            username=username,
                        ).exists()
                    },
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {
                    "errors": True,
                    "message": f"Во время выполнения запроса произошла ошибка: {str(e)}",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @action(detail=False, methods=["POST"])
    def is_display_name_available(self, request):
        """
        Returns True if display name is available.
        """
        data = request.data
        if "display_name" not in data:
            return Response(
                {"errors": True, "message": "No display name in the payload"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            display_name = str(data["display_name"])
            return Response(
                {
                    "errors": False,
                    "message": "",
                    "data": {
                        "result": not CustomUser.objects.filter(
                            display_name__iexact=display_name,
                        ).exists()
                    },
                },
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {
                    "errors": True,
                    "message": f"Во время выполнения запроса произошла ошибка: {str(e)}",
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @action(detail=True, methods=["GET"], url_path="get-group")
    def get_user_group(self, request, pk: int):
        """
        Gets the most "special" group of user, like Commoner, Subscriber, etc.
        """
        from apps.accounts.models import CustomUser

        try:
            user = CustomUser.objects.get(pk=pk)
        except CustomUser.DoesNotExist:
            return Response(
                {"errors": True, "message": f"User with id={pk} does not exist."}
            )
        special_group = user.groups.all().order_by("-metadata__priority").first()
        print(special_group)
        return Response(
            {
                "errors": False,
                "message": "Obtained",
                "data": {"group": special_group.name},
            }
        )

    @action(detail=False, methods=["GET"], url_path="online")
    def online(self, request):
        """Usernames of everyone active within the presence window, so the
        roster and user pages can refresh the ONLINE indicators by polling."""
        since = timezone.now() - ONLINE_WINDOW
        online = list(
            CustomUser.objects.filter(last_seen__gte=since).values_list(
                "username", flat=True
            )
        )
        return Response(
            {
                "errors": False,
                "message": "Obtained",
                "data": {"online": online},
            }
        )

    @action(detail=False, methods=["GET"], url_path=r"get-minecraft-uuid/(?P<pk>\w+)")
    def get_online_uuid(self, requst, pk):
        from services.account.get_minecraft_uuid import get_online_uuid

        result = get_online_uuid(pk)
        return Response(result, 400 if result["errors"] else 200)

    @action(
        detail=False,
        methods=["GET"],
        url_path=r"check-minecraft-nickname/(?P<nickname>\w+)",
    )
    def check_minecraft_nickname(self, request, nickname):
        """Checks a nickname against the official Mojang profile service
        and reports whether it was found. Used by the essay review page
        so a warden can verify the candidate's MC nickname is legit."""
        from services.account.get_minecraft_uuid import check_minecraft_nickname

        result = check_minecraft_nickname(nickname)
        return Response(result, 400 if result["errors"] else 200)
