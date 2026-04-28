from django.shortcuts import render
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import MerchantQuerySerializer, PayoutCreateSerializer
from .services import (
    InvalidBankAccount,
    MerchantNotFound,
    create_payout_request,
    dashboard_payload,
    get_merchant,
    list_merchants,
    parse_idempotency_key,
)


class HomeView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        return render(request, "index.html")


class MerchantListView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        return Response({"merchants": list_merchants()})


class DashboardView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        serializer = MerchantQuerySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        merchant = get_merchant(serializer.validated_data["merchant_id"])
        return Response(dashboard_payload(merchant))


class PayoutListCreateView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        serializer = MerchantQuerySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        merchant = get_merchant(serializer.validated_data["merchant_id"])
        return Response({"payouts": dashboard_payload(merchant)["payouts"]})

    def post(self, request):
        raw_key = request.headers.get("Idempotency-Key")
        merchant_id = request.headers.get("X-Merchant-Id")
        if not raw_key:
            return Response({"detail": "Idempotency-Key header is required."}, status=status.HTTP_400_BAD_REQUEST)
        if not merchant_id:
            return Response({"detail": "X-Merchant-Id header is required."}, status=status.HTTP_400_BAD_REQUEST)

        serializer = PayoutCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            result = create_payout_request(
                merchant_id=int(merchant_id),
                amount_paise=serializer.validated_data["amount_paise"],
                bank_account_id=serializer.validated_data["bank_account_id"],
                idempotency_key=parse_idempotency_key(raw_key),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except MerchantNotFound as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except InvalidBankAccount as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(result.payload, status=result.status_code)
