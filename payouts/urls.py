from django.urls import path

from .views import DashboardView, HomeView, MerchantListView, PayoutListCreateView

urlpatterns = [
    path("", HomeView.as_view(), name="home"),
    path("api/v1/merchants", MerchantListView.as_view(), name="merchant-list"),
    path("api/v1/dashboard", DashboardView.as_view(), name="dashboard"),
    path("api/v1/payouts", PayoutListCreateView.as_view(), name="payout-list-create"),
]
