from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.community.models import TradingBayFluidItem, TradingBaySolidItem


def get_goods():
    """The trading bay pricelist, populated from the database: solid
    items (TradingBaySolidItem) and fluids (TradingBayFluidItem) exactly
    as the hangar admins stored them. Each model renders its own payload
    via to_dict()."""
    print(TradingBaySolidItem.objects.order_by("pk"))
    return {
        "timestamp": int(timezone.now().timestamp() * 1000),
        "vat": 22,
        "items": [
            item.to_dict() for item in TradingBaySolidItem.objects.order_by("pk")
        ],
        "fluids": [
            fluid.to_dict() for fluid in TradingBayFluidItem.objects.order_by("pk")
        ],
    }


class CommunityViewSet(viewsets.ViewSet):
    @action(detail=False, methods=["GET"])
    def get_pricelist(self, request):
        """
        Returns prices json.
        All available items for the trading bay.
        """
        return Response(
            {
                "errors": False,
                "message": "Got prices",
                "data": {
                    "goods": get_goods(),
                },
            },
            status=status.HTTP_200_OK,
        )
