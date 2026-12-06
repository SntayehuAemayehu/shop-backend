from django.contrib.auth.models import User
from rest_framework.test import APITestCase
from .models import Customer, Product


class ShopTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user('owner', password='Str0ng-pass!', is_staff=True)
        self.cashier = User.objects.create_user('cash', password='Str0ng-pass!')
        self.client.force_authenticate(self.owner)
        self.p = Product.objects.create(name='Sugar', sku='111', price=100, cost=80, stock=10)

    def sell(self, qty, **extra):
        return self.client.post('/api/sales/', {'items': [{'product': self.p.id, 'quantity': qty}], **extra}, format='json')

    def test_sale_reduces_stock(self):
        r = self.sell(3)
        self.assertEqual(r.status_code, 201)
        self.p.refresh_from_db()
        self.assertEqual(self.p.stock, 7)

    def test_cannot_oversell(self):
        self.assertEqual(self.sell(99).status_code, 400)
        self.p.refresh_from_db()
        self.assertEqual(self.p.stock, 10)

    def test_credit_flow(self):
        self.assertEqual(self.sell(2, paid=50).status_code, 400)
        c = Customer.objects.create(name='Abebe')
        r = self.sell(2, paid=50, customer=c.id)
        self.assertEqual(float(r.data['balance']), 150)
        r = self.client.post(f"/api/sales/{r.data['id']}/pay/", {'amount': 150}, format='json')
        self.assertEqual(float(r.data['balance']), 0)

    def test_owner_dashboard_and_pdf(self):
        self.sell(1)
        self.assertEqual(float(self.client.get('/api/dashboard/').data['today_total']), 100)
        r = self.client.get('/api/reports/sales-pdf/')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b'%PDF'))

    def test_cashier_limits(self):
        self.sell(1)
        self.client.force_authenticate(self.cashier)
        self.assertEqual(self.client.get('/api/dashboard/').status_code, 403)
        self.assertEqual(self.client.get('/api/reports/sales-pdf/').status_code, 403)
        self.assertEqual(self.client.get('/api/users/').status_code, 403)
        self.assertEqual(self.client.post('/api/products/', {'name': 'x', 'price': 1}).status_code, 403)
        self.assertNotIn('cost', self.client.get('/api/products/').data['results'][0])
        self.assertEqual(self.client.get('/api/sales/').data['count'], 0)  # not own sale
        self.assertEqual(self.sell(1).status_code, 201)

    def test_barcode_must_be_unique(self):
        r = self.client.post('/api/products/', {'name': 'Salt', 'sku': '111', 'price': 5}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_create_user_and_refresh_token(self):
        r = self.client.post('/api/users/', {'username': 'new', 'password': 'Str0ng-pass!'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.client.force_authenticate(None)
        r = self.client.post('/api/token/', {'username': 'new', 'password': 'Str0ng-pass!'}, format='json')
        self.assertFalse(r.data['is_staff'])
        r = self.client.post('/api/token/refresh/', {'refresh': r.data['refresh']}, format='json')
        self.assertIn('access', r.data)
