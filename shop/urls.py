
from django.urls import path
from rest_framework.routers import DefaultRouter
from . import views

router = DefaultRouter()
router.register('products', views.ProductViewSet, basename='product')
router.register('customers', views.CustomerViewSet, basename='customer')
router.register('sales', views.SaleViewSet, basename='sale')
router.register('users', views.UserViewSet, basename='user')
router.register('expenses', views.ExpenseViewSet, basename='expense')
router.register('stock-history', views.StockHistoryViewSet, basename='stock-history')

urlpatterns = router.urls + [
    path('dashboard/', views.dashboard),
    path('reports/sales-pdf/', views.sales_pdf),
    path('reports/sales-csv/', views.sales_csv),
    path('me/', views.me),
    path('me/password/', views.change_password),
]