from datetime import date, timedelta
from decimal import Decimal
from django.contrib.auth.models import User
from django.db.models import DecimalField, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Coalesce, TruncDate
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import mixins, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView
from .models import Customer, Product, Sale, SaleItem
from .permissions import IsStaff, IsStaffOrReadOnly
from .reports import sales_report_pdf
from .serializers import CustomerSerializer, ProductSerializer, SaleSerializer, UserSerializer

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

    @action(detail=False)
    def low_stock(self, request):
        items = [p for p in self.queryset.filter(is_active=True) if p.is_low]
        return Response(ProductSerializer(items, many=True, context={'request': request}).data)


class CustomerViewSet(viewsets.ModelViewSet):
    serializer_class = CustomerSerializer
    search_fields = ['name', 'phone']
    http_method_names = NO_DELETE

    def get_queryset(self):
        zero = Value(Decimal('0'), output_field=DecimalField())
        return Customer.objects.annotate(debt=Coalesce(Sum(F('sale__total') - F('sale__paid')), zero))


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
        try:
            amount = Decimal(str(request.data.get('amount')))
        except Exception:
            return Response({'amount': 'Enter a valid number.'}, status=400)
        if amount <= 0:
            return Response({'amount': 'Must be greater than 0.'}, status=400)
        sale.paid = min(sale.total, sale.paid + amount)
        sale.save(update_fields=['paid'])
        return Response(SaleSerializer(sale).data)


@api_view(['GET'])
@permission_classes([IsStaff])
def dashboard(request):
    today = timezone.localdate()
    sales = Sale.objects.all()
    todays = sales.filter(created__date=today)
    rows = (sales.filter(created__date__gte=today - timedelta(days=6))
            .annotate(d=TruncDate('created')).values('d').annotate(t=Sum('total')))
    by_day = {str(r['d']): r['t'] for r in rows}
    days = [str(today - timedelta(days=i)) for i in range(6, -1, -1)]
    profit = ExpressionWrapper((F('price') - F('cost')) * F('quantity'), output_field=DecimalField())
    return Response({
        'today_total': todays.aggregate(x=Sum('total'))['x'] or 0,
        'today_count': todays.count(),
        'today_profit': SaleItem.objects.filter(sale__created__date=today).aggregate(x=Sum(profit))['x'] or 0,
        'credit_owed': sales.aggregate(x=Sum(F('total') - F('paid')))['x'] or 0,
        'low_stock_count': sum(1 for p in Product.objects.filter(is_active=True) if p.is_low),
        'week': [{'date': d, 'total': by_day.get(d, 0)} for d in days],
        'top_products': list(SaleItem.objects.filter(sale__created__date__gte=today - timedelta(days=30))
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
