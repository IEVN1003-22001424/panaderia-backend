"""Reportes escolares de ventas: mostrador cobrado y web simulado completado."""
from datetime import date, timedelta
from decimal import Decimal
from collections import defaultdict
from flask import Blueprint, jsonify, request, current_app
from sqlalchemy import text
from app.extensions import db
from app.utils.permisos import requiere_roles

reportes_admin_bp = Blueprint('reportes_admin', __name__, url_prefix='/api/reportes')


def moneda(valor):
    return float(Decimal(str(valor)).quantize(Decimal('0.01')))


@reportes_admin_bp.get('/ventas')
@requiere_roles('administrador')
def reporte_ventas():
    desde_txt = request.args.get('desde', '')
    hasta_txt = request.args.get('hasta', '')
    try:
        if not desde_txt and not hasta_txt:
            hoy = db.session.execute(text('SELECT CURRENT_DATE()')).scalar_one()
            desde, hasta = hoy - timedelta(days=29), hoy
        else:
            if not desde_txt or not hasta_txt:
                raise ValueError()
            desde, hasta = date.fromisoformat(desde_txt), date.fromisoformat(hasta_txt)
            if desde.isoformat() != desde_txt or hasta.isoformat() != hasta_txt:
                raise ValueError()
        if hasta < desde or (hasta - desde).days > 365:
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        return jsonify(status='error', message='Usa fechas AAAA-MM-DD y un periodo máximo de 366 días.'), 400

    try:
        # La misma regla que el Dashboard: venta de mostrador confirmada
        # con cobro aprobado; web completada, con pago de demostración.
        ventas = db.session.execute(text('''
            SELECT v.id, v.folio, v.canal, v.total,
                   DATE(v.fecha_confirmacion) AS dia
            FROM ventas v
            WHERE v.estado = 'confirmada'
              AND v.canal IN ('mostrador', 'web')
              AND v.fecha_confirmacion >= :desde
              AND v.fecha_confirmacion < :fin
              AND (
                v.canal = 'web'
                OR EXISTS (
                  SELECT 1 FROM pagos pa
                  WHERE pa.venta_id = v.id AND pa.estado = 'aprobado'
                )
              )
            ORDER BY v.fecha_confirmacion, v.id
        '''), {'desde': desde, 'fin': hasta + timedelta(days=1)}).mappings().all()

        ventas_ids = [v['id'] for v in ventas]
        detalles = []
        if ventas_ids:
            from sqlalchemy import bindparam
            sql = text('''
                SELECT vd.venta_id, vd.producto_id, p.nombre AS producto,
                       vd.cantidad, vd.subtotal
                FROM venta_detalle vd
                JOIN productos p ON p.id = vd.producto_id
                WHERE vd.venta_id IN :ids
            ''').bindparams(bindparam('ids', expanding=True))
            detalles = db.session.execute(sql, {'ids': ventas_ids}).mappings().all()

        serie = {desde + timedelta(days=i): {'mostrador': Decimal(0), 'web': Decimal(0),
                                              'operaciones': 0}
                 for i in range((hasta - desde).days + 1)}
        totales = {'mostrador': Decimal(0), 'web': Decimal(0)}
        operaciones = {'mostrador': 0, 'web': 0}
        for venta in ventas:
            canal = venta['canal']
            importe = Decimal(str(venta['total']))
            totales[canal] += importe
            operaciones[canal] += 1
            serie[venta['dia']][canal] += importe
            serie[venta['dia']]['operaciones'] += 1

        productos = defaultdict(lambda: {'piezas': Decimal(0), 'importe': Decimal(0), 'nombre': ''})
        for detalle in detalles:
            p = productos[detalle['producto_id']]
            p['nombre'] = detalle['producto']
            p['piezas'] += Decimal(str(detalle['cantidad']))
            p['importe'] += Decimal(str(detalle['subtotal']))
        top = sorted(productos.values(), key=lambda x: (-x['piezas'], -x['importe'], x['nombre']))[:10]

        return jsonify(
            status='ok', moneda='MXN', desde=desde.isoformat(), hasta=hasta.isoformat(),
            resumen={
                'mostrador_cobrado': moneda(totales['mostrador']),
                'web_simulado': moneda(totales['web']),
                'total_comercial': moneda(totales['mostrador'] + totales['web']),
                'ventas_mostrador': operaciones['mostrador'],
                'pedidos_web_completados': operaciones['web'],
            },
            diario=[{'fecha': dia.isoformat(),
                     'mostrador': moneda(d['mostrador']), 'web': moneda(d['web']),
                     'total': moneda(d['mostrador'] + d['web']), 'operaciones': d['operaciones']}
                    for dia, d in serie.items()],
            productos=[{'producto': p['nombre'], 'piezas': float(p['piezas']),
                        'importe': moneda(p['importe'])} for p in top],
            aviso='La web utiliza pagos simulados. Los totales no representan todo el efectivo recibido.'
        ), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error en reportes de ventas')
        return jsonify(status='error', message='No fue posible generar el reporte.'), 500
