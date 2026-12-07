
from io import BytesIO
from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from .models import Sale, SaleItem


def sales_report_pdf(start, end, shop_name='Shop'):
    sales = Sale.objects.filter(voided=False, created__date__range=(start, end)).select_related('customer').order_by('created')
    sums = sales.aggregate(total=Sum('total'), paid=Sum('paid'))
    profit = SaleItem.objects.filter(sale__in=sales).aggregate(x=Sum(ExpressionWrapper(
        (F('price') - F('cost')) * F('quantity'), output_field=DecimalField())))['x'] or 0
    total, paid = sums['total'] or 0, sums['paid'] or 0
    styles = getSampleStyleSheet()
    rows = [['#', 'Date', 'Customer', 'Total', 'Paid', 'Balance']]
    rows += [[s.id, timezone.localtime(s.created).strftime('%Y-%m-%d %H:%M'),
              s.customer.name if s.customer else 'Walk-in', f'{s.total:,.2f}', f'{s.paid:,.2f}', f'{s.balance:,.2f}']
             for s in sales]
    rows.append(['', '', 'TOTAL', f'{total:,.2f}', f'{paid:,.2f}', f'{total - paid:,.2f}'])
    table = Table(rows, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4f46e5')), ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.grey), ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'), ('ALIGN', (3, 0), (-1, -1), 'RIGHT')]))
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, title='Sales report').build([
        Paragraph(f'{shop_name} - Sales report', styles['Title']),
        Paragraph(f'{start} to {end} &nbsp;|&nbsp; {sales.count()} sales &nbsp;|&nbsp; Profit: {profit:,.2f} birr', styles['Normal']),
        Spacer(1, 12), table])
    return buf.getvalue()