from django.urls import path
from rest_framework.routers import DefaultRouter
from . import views

router = DefaultRouter()
router.register('products', views.ProductViewSet, basename='product')
router.register('customers', views.CustomerViewSet, basename='customer')
router.register('sales', views.SaleViewSet, basename='sale')
router.register('users', views.UserViewSet, basename='user')

urlpatterns = router.urls + [
    path('dashboard/', views.dashboard),
    path('reports/sales-pdf/', views.sales_pdf),
    path('me/', views.me),
]
