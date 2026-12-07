
from decimal import Decimal
from django.db import transaction
from django.contrib.auth import password_validation
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from .models import Customer, Expense, Product, Sale, SaleItem, StockMovement, log_stock

Money = dict(max_digits=14, decimal_places=2)


class ProductSerializer(serializers.ModelSerializer):
    is_low = serializers.BooleanField(read_only=True)

    class Meta:
        model = Product
        fields = '__all__'

    def validate_sku(self, v):
        v = v.strip()
        clash = Product.objects.filter(sku=v).exclude(pk=self.instance.pk if self.instance else None)
        if v and clash.exists():
            raise serializers.ValidationError('This code is already used by another product.')
        return v

    def to_representation(self, inst):
        d = super().to_representation(inst)
        r = self.context.get('request')
        if not (r and r.user.is_staff):
            d.pop('cost', None)  # cashiers must not see buying cost
        return d


class CustomerSerializer(serializers.ModelSerializer):
    debt = serializers.DecimalField(read_only=True, **Money)

    class Meta:
        model = Customer
        fields = ['id', 'name', 'phone', 'debt']


class SaleItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source='product.name', read_only=True)

    class Meta:
        model = SaleItem
        fields = ['id', 'product', 'product_name', 'quantity', 'price']
        read_only_fields = ['price']


class SaleSerializer(serializers.ModelSerializer):
    items = SaleItemSerializer(many=True)
    customer_name = serializers.CharField(source='customer.name', read_only=True, default='Walk-in')
    cashier_name = serializers.CharField(source='cashier.username', read_only=True)
    balance = serializers.DecimalField(read_only=True, **Money)
    paid = serializers.DecimalField(required=False, min_value=0, **Money)

    class Meta:
        model = Sale
        fields = ['id', 'customer', 'customer_name', 'cashier_name', 'total', 'paid',
                  'balance', 'created', 'voided', 'items']
        read_only_fields = ['total', 'created', 'voided']

    def validate_items(self, items):
        if not items:
            raise serializers.ValidationError('Add at least one item.')
        return items

    def create(self, data):
        items, paid = data.pop('items'), data.pop('paid', None)
        with transaction.atomic():
            sale = Sale.objects.create(cashier=self.context['request'].user, **data)
            total = Decimal('0')
            for it in items:
                p = Product.objects.select_for_update().get(pk=it['product'].pk)
                q = it['quantity']
                if q > p.stock:
                    raise serializers.ValidationError(f'Only {p.stock} of {p.name} left.')
                p.stock -= q
                p.save(update_fields=['stock'])
                log_stock(p, -q, 'sale', self.context['request'].user)
                SaleItem.objects.create(sale=sale, product=p, quantity=q, price=p.price, cost=p.cost)
                total += p.price * q
            sale.total = total
            sale.paid = total if paid is None else min(paid, total)
            if sale.paid < total and not sale.customer:
                raise serializers.ValidationError('Choose a customer for credit sales.')
            sale.save()
        return sale


class UserSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False)

    class Meta:
        model = User
        fields = ['id', 'username', 'password', 'is_staff', 'is_active']

    def validate_password(self, v):
        try:
            password_validation.validate_password(v)
        except DjangoValidationError as e:
            raise serializers.ValidationError(list(e.messages))
        return v

    def validate(self, data):
        if not self.instance and not data.get('password'):
            raise serializers.ValidationError({'password': 'Password is required.'})
        return data

    def create(self, data):
        return User.objects.create_user(**data)

    def update(self, inst, data):
        pw = data.pop('password', None)
        if inst == self.context['request'].user:  # owner cannot lock themselves out
            data.pop('is_staff', None)
            data.pop('is_active', None)
        for k, v in data.items():
            setattr(inst, k, v)
        if pw:
            inst.set_password(pw)
        inst.save()
        return inst


class ExpenseSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source='created_by.username', read_only=True, default='')

    class Meta:
        model = Expense
        fields = ['id', 'title', 'category', 'amount', 'date', 'created_by_name']


class StockMovementSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source='product.name', read_only=True)
    user_name = serializers.CharField(source='user.username', read_only=True, default='')

    class Meta:
        model = StockMovement
        fields = ['id', 'product', 'product_name', 'change', 'reason', 'user_name', 'created']