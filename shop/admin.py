from django.contrib import admin
from .models import Product, Customer, Sale, SaleItem

admin.site.register([Product, Customer, Sale, SaleItem])
