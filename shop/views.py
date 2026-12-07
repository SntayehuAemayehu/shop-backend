
import csv
from datetime import date, timedelta
from decimal import Decimal
from django.contrib.auth import password_validation
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncDate
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import mixins, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView
from .models import Customer, Expense, Product, Sale, SaleItem, StockMovement, log_stock
from .permissions import IsStaff, IsStaffOrReadOnly
from .reports import sales_report_pdf
from .serializers import (CustomerSerializer, ExpenseSerializer, ProductSerializer, SaleSerializer,
                          StockMovementSerializer, UserSerializer)

NO_DELETE = ['get', 'post', 'put', 'patch', 'head', 'options']


class LoginSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)
        data.update(username=self.user.username, is_staff=self.user.is_staff)
        return data


class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer


class ProductViewSet(viewsets.ModelViewSet):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer
    permission_classes = [IsStaffOrReadOnly]
    filterset_fields = ['category', 'is_active']
    search_fields = ['name', 'sku', 'category']
    http_method_names = NO_DELETE

    def perform_create(self, serializer):
        p = serializer.save()
        log_stock(p, p.stock, 'initial', self.request.user)

    def perform_update(self, serializer):
        old = serializer.instance.stock
        p = serializer.save()
        log_stock(p, p.stock - old, 'edit', self.request.user)

    @action(detail=False)
    def low_stock(self, request):
        items = [p for p in self.queryset.filter(is_active=True) if p.is_low]
        return Response(ProductSerializer(items, many=True, context={'request': request}).data)

    @action(detail=True, methods=['post'])
    def restock(self, request, pk=None):
        try:
            qty = int(request.data.get('quantity'))
        except (TypeError, ValueError):
            return Response({'quantity': 'Enter a whole number.'}, status=400)
        if qty <= 0:
            return Response({'quantity': 'Must be greater than 0.'}, status=400)
        with transaction.atomic():
            p = Product.objects.select_for_update().get(pk=pk)
            p.stock += qty
            p.save(update_fields=['stock'])
            log_stock(p, qty, 'restock', request.user)
        return Response(ProductSerializer(p, context={'request': request}).data)


class CustomerViewSet(viewsets.ModelViewSet):
    serializer_class = CustomerSerializer
    search_fields = ['name', 'phone']
    http_method_names = NO_DELETE

    def get_queryset(self):
        zero = Value(Decimal('0'), output_field=DecimalField())
        return Customer.objects.annotate(debt=Coalesce(Sum(F('sale__total') - F('sale__paid'), filter=Q(sale__voided=False)), zero))


class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.order_by('username')
    serializer_class = UserSerializer
    permission_classes = [IsStaff]
    http_method_names = NO_DELETE


class SaleViewSet(mixins.CreateModelMixin, mixins.ListModelMixin,
                  mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = SaleSerializer
    filterset_fields = ['customer']

    def get_queryset(self):
        qs = Sale.objects.select_related('customer', 'cashier').prefetch_related('items__product')
        u = self.request.user
        if self.action in ('list', 'retrieve') and not u.is_staff:
            qs = qs.filter(cashier=u)  # cashiers only see their own sales
        day = self.request.query_params.get('date')
        return qs.filter(created__date=day) if day else qs

    @action(detail=True, methods=['post'])
    def pay(self, request, pk=None):
        sale = self.get_object()
        if sale.voided:
            return Response({'detail': 'This sale was cancelled.'}, status=400)
        try:
            amount = Decimal(str(request.data.get('amount')))
        except Exception:
            return Response({'amount': 'Enter a valid number.'}, status=400)
        if amount <= 0:
            return Response({'amount': 'Must be greater than 0.'}, status=400)
        sale.paid = min(sale.total, sale.paid + amount)
        sale.save(update_fields=['paid'])
        return Response(SaleSerializer(sale).data)

    @action(detail=True, methods=['post'], permission_classes=[IsStaff])
    def void(self, request, pk=None):
        with transaction.atomic():
            sale = Sale.objects.select_for_update().get(pk=pk)
            if sale.voided:
                return Response({'detail': 'Already cancelled.'}, status=400)
            for it in sale.items.select_related('product'):
                Product.objects.filter(pk=it.product_id).update(stock=F('stock') + it.quantity)
                log_stock(it.product, it.quantity, 'void', request.user)
            sale.voided = True
            sale.save(update_fields=['voided'])
        return Response(SaleSerializer(sale).data)


@api_view(['GET'])
@permission_classes([IsStaff])
def dashboard(request):
    today = timezone.localdate()
    sales = Sale.objects.filter(voided=False)
    todays = sales.filter(created__date=today)
    rows = (sales.filter(created__date__gte=today - timedelta(days=6))
            .annotate(d=TruncDate('created')).values('d').annotate(t=Sum('total')))
    by_day = {str(r['d']): r['t'] for r in rows}
    days = [str(today - timedelta(days=i)) for i in range(6, -1, -1)]
    profit = ExpressionWrapper((F('price') - F('cost')) * F('quantity'), output_field=DecimalField())
    spent = Expense.objects.filter(date=today).aggregate(x=Sum('amount'))['x'] or 0
    return Response({
        'today_expenses': spent,
        'today_total': todays.aggregate(x=Sum('total'))['x'] or 0,
        'today_count': todays.count(),
        'today_profit': SaleItem.objects.filter(sale__voided=False, sale__created__date=today).aggregate(x=Sum(profit))['x'] or 0,
        'credit_owed': sales.aggregate(x=Sum(F('total') - F('paid')))['x'] or 0,
        'low_stock_count': sum(1 for p in Product.objects.filter(is_active=True) if p.is_low),
        'week': [{'date': d, 'total': by_day.get(d, 0)} for d in days],
        'top_products': list(SaleItem.objects.filter(sale__voided=False, sale__created__date__gte=today - timedelta(days=30))
                             .values('product__name').annotate(qty=Sum('quantity')).order_by('-qty')[:5]),
    })


@api_view(['GET'])
@permission_classes([IsStaff])
def sales_pdf(request):
    today = timezone.localdate()
    try:
        start = date.fromisoformat(request.query_params.get('from', str(today)))
        end = date.fromisoformat(request.query_params.get('to', str(today)))
    except ValueError:
        return Response({'detail': 'Invalid date.'}, status=400)
    resp = HttpResponse(sales_report_pdf(start, end), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="sales-{start}-to-{end}.pdf"'
    return resp


@api_view(['GET'])
def me(request):
    return Response({'username': request.user.username, 'is_staff': request.user.is_staff})


@api_view(['POST'])
def change_password(request):
    old = request.data.get('old_password', '')
    new = request.data.get('new_password', '')
    if not request.user.check_password(old):
        return Response({'old_password': 'Current password is wrong.'}, status=400)
    try:
        password_validation.validate_password(new, request.user)
    except DjangoValidationError as e:
        return Response({'new_password': list(e.messages)}, status=400)
    request.user.set_password(new)
    request.user.save()
    return Response({'detail': 'Password changed.'})


def _date(v):
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        return None


class ExpenseViewSet(viewsets.ModelViewSet):
    serializer_class = ExpenseSerializer
    permission_classes = [IsStaff]
    search_fields = ['title', 'category']

    def get_queryset(self):
        qs = Expense.objects.select_related('created_by')
        lo, hi = _date(self.request.query_params.get('from')), _date(self.request.query_params.get('to'))
        if lo:
            qs = qs.filter(date__gte=lo)
        if hi:
            qs = qs.filter(date__lte=hi)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class StockHistoryViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = StockMovement.objects.select_related('product', 'user')
    serializer_class = StockMovementSerializer
    permission_classes = [IsStaff]
    search_fields = ['product__name']
    filterset_fields = ['product', 'reason']


def _safe(v):
    v = str(v)
    return "'" + v if v and v[0] in '=+-@' else v  # stops Excel formula injection


@api_view(['GET'])
@permission_classes([IsStaff])
def sales_csv(request):
    today = timezone.localdate()
    start = _date(request.query_params.get('from')) or today
    end = _date(request.query_params.get('to')) or today
    sales = (Sale.objects.filter(created__date__range=(start, end)).select_related('customer', 'cashier')
             .prefetch_related('items__product').order_by('created'))
    resp = HttpResponse(content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="sales-{start}-to-{end}.csv"'
    resp.write('\ufeff')  # lets Excel read Amharic correctly
    w = csv.writer(resp)
    w.writerow(['ID', 'Date', 'Customer', 'Cashier', 'Items', 'Total', 'Paid', 'Balance', 'Status'])
    for s in sales:
        w.writerow([s.id, timezone.localtime(s.created).strftime('%Y-%m-%d %H:%M'),
                    _safe(s.customer.name if s.customer else 'Walk-in'), _safe(s.cashier.username),
                    _safe('; '.join(f'{i.product.name} x{i.quantity}' for i in s.items.all())),
                    s.total, s.paid, s.balance, 'CANCELLED' if s.voided else 'OK'])
    return resp