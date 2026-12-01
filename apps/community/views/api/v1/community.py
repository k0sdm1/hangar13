from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response


def get_goods():
    return {
        "timestamp": 1690000000000,
        "vat": 22,
        "items": [
            {
                "modId": "gregtech",
                "itemName": "gt.metaitem.01",
                "metadata": 11316,
                "buyPrice": 10,
                "sellPrice": 0
            },
            {
                "modId": "minecraft",
                "itemName": "egg",
                "metadata": 0,
                "buyPrice": 0,
                "sellPrice": 50
            },
            # {
            #     "modId": "minecraft",
            #     "itemName": "wheat",
            #     "metadata": 0,
            #     "buyPrice": 0,
            #     "sellPrice": 25,
            # },
            # {
            #     "modId": "minecraft",
            #     "itemName": "log",
            #     "metadata": 1,
            #     "buyPrice": 0,
            #     "sellPrice": 30,
            # },
            # {
            #     "modId": "gregtech",
            #     "itemName": "gt.metaitem.01",
            #     "metadata": 11317,
            #     "buyPrice": 11317,
            #     "sellPrice": 64.00
            # },
            # {
            #     "modId": "gregtech",
            #     "itemName": "gt.metaitem.01",
            #     "metadata": 11318,
            #     "buyPrice": 11318,
            #     "sellPrice": 64.00
            # },
            # {
            #     "modId": "gregtech",
            #     "itemName": "gt.metaitem.01",
            #     "metadata": 11319,
            #     "buyPrice": 11,
            #     "sellPrice": 64.00
            # },
            # {
            #     "modId": "gregtech",
            #     "itemName": "gt.metaitem.01",
            #     "metadata": 11320,
            #     "buyPrice": 11320,
            #     "sellPrice": 64.00
            # },
            # {
            #     "modId": "gregtech",
            #     "itemName": "gt.metaitem.01",
            #     "metadata": 11321,
            #     "buyPrice": 11321,
            #     "sellPrice": 64.00
            # },
            # # {
            # #     "modId": "gregtech",
            # #     "itemName": "gt.metaitem.01",
            # #     "metadata": 11332,
            # #     "buyPrice": 11332,
            # #     "sellPrice": 64.00
            # },
            # {
            #     "modId": "gregtech",
            #     "itemName": "gt.metaitem.01",
            #     "metadata": 11323,
            #     "buyPrice": 11323,
            #     "sellPrice": 64.00
            # }
        ],
        "fluids": [
            {
                "fluidName": "molten.epoxid",
                "buyPrice": 2.00,
                "sellPrice": 0.50
            }
        ]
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
                }
            }, status=status.HTTP_200_OK
        )
