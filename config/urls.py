from django.contrib import admin
from django.urls import path, include
from rest_framework_simplejwt.views import TokenRefreshView
from shop.views import LoginView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/token/', LoginView.as_view()),
    path('api/token/refresh/', TokenRefreshView.as_view()),
    path('api/', include('shop.urls')),
]
