"""Dashboard escolar: mostrador cobrado y pedidos web completados (simulados)."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from flask import Blueprint, jsonify, request, current_app
from sqlalchemy import text
from app.extensions import db
from app.utils.permisos import requiere_roles


dashboard_admin_bp = Blueprint('dashboard_admin', __name__, url_prefix='/api/dashboard')


def a_moneda(numero):
    return float(Decimal(str(numero)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


@dashboard_admin_bp.get('/resumen')
@requiere_roles('administrador')
def resumen_dashboard():
    try:
        dias = int(request.args.get('dias', '7'))
        if dias not in (7, 30):
            return jsonify(status='error', message='Solo se permite 7 o 30 días.'), 400
    except (TypeError, ValueError):
        return jsonify(status='error', message='Periodo inválido.'), 400

    try:
        # Usar el día de MySQL, la misma referencia que utiliza la caja.
        hoy = db.session.execute(text('SELECT CURRENT_DATE()')).scalar_one()
        inicio = hoy - timedelta(days=dias - 1)
        fin = hoy + timedelta(days=1)

        # Web: pedido completado y simulación. Mostrador: venta confirmada
        # con al menos un pago aprobado. Cada venta aparece una sola vez.
        ventas = db.session.execute(text('''
            SELECT v.id, v.folio, v.canal, v.total,
                   DATE(v.fecha_confirmacion) AS dia
            FROM ventas v
            WHERE v.estado = 'confirmada'
              AND v.canal IN ('mostrador', 'web')
              AND v.fecha_confirmacion >= :inicio
              AND v.fecha_confirmacion < :fin
              AND (
                  v.canal = 'web'
                  OR EXISTS (
                      SELECT 1 FROM pagos p
                      WHERE p.venta_id = v.id AND p.estado = 'aprobado'
                  )
              )
            ORDER BY v.fecha_confirmacion ASC, v.id ASC
        '''), {'inicio': inicio, 'fin': fin}).mappings().all()

        ids_ventas = [v['id'] for v in ventas]
        detalles = []
        if ids_ventas:
            # Uso de parámetros enlazados, sin construir valores en SQL.
            from sqlalchemy import bindparam
            consulta = text('''
                SELECT vd.venta_id, vd.producto_id, p.nombre AS producto,
                       vd.cantidad, vd.subtotal
                FROM venta_detalle vd
                JOIN productos p ON p.id = vd.producto_id
                WHERE vd.venta_id IN :ids
            ''').bindparams(bindparam('ids', expanding=True))
            detalles = db.session.execute(consulta, {'ids': ids_ventas}).mappings().all()

        # El costo unitario se calcula con la receta activa más reciente,
        # tal como el módulo Costos y precios (no inventar costos ausentes).
        recetas = db.session.execute(text('''
            SELECT id, producto_id, rendimiento
            FROM recetas WHERE activa = 1
            ORDER BY producto_id, id DESC
        ''')).mappings().all()
        receta_producto = {}
        for r in recetas:
            receta_producto.setdefault(r['producto_id'], r)

        costos = db.session.execute(text('''
            SELECT rd.receta_id, rd.cantidad, i.costo_referencia
            FROM receta_detalle rd
            JOIN insumos i ON i.id = rd.insumo_id
        ''')).mappings().all()
        por_receta = defaultdict(list)
        for c in costos:
            por_receta[c['receta_id']].append(c)

        costo_unitario = {}
        for producto_id, receta in receta_producto.items():
            renglones = por_receta.get(receta['id'], [])
            rendimiento = Decimal(str(receta['rendimiento'] or 0))
            if rendimiento <= 0 or not renglones:
                continue
            if any(c['costo_referencia'] is None or
                   Decimal(str(c['costo_referencia'])) <= 0
                   for c in renglones):
                continue
            costo_lote = sum(
                Decimal(str(c['cantidad'])) * Decimal(str(c['costo_referencia']))
                for c in renglones
            )
            costo_unitario[producto_id] = costo_lote / rendimiento

        por_dia = {inicio + timedelta(days=i): {'mostrador': Decimal(0), 'web': Decimal(0)}
                   for i in range(dias)}
        por_canal = {'mostrador': Decimal(0), 'web': Decimal(0)}
        conteo = {'mostrador': 0, 'web': 0}
        venta_por_id = {}
        for venta in ventas:
            canal = venta['canal']
            valor = Decimal(str(venta['total']))
            conteo[canal] += 1
            por_canal[canal] += valor
            por_dia[venta['dia']][canal] += valor
            venta_por_id[venta['id']] = venta

        vendidos = defaultdict(lambda: {'nombre': '', 'piezas': Decimal(0), 'importe': Decimal(0)})
        costo_estimado = Decimal(0)
        ingresos_con_costo = Decimal(0)
        ingresos_sin_costo = Decimal(0)
        lineas_sin_costo = 0
        for det in detalles:
            producto_id = det['producto_id']
            cantidad = Decimal(str(det['cantidad']))
            importe = Decimal(str(det['subtotal']))
            vendidos[producto_id]['nombre'] = det['producto']
            vendidos[producto_id]['piezas'] += cantidad
            vendidos[producto_id]['importe'] += importe
            if producto_id in costo_unitario:
                costo_estimado += cantidad * costo_unitario[producto_id]
                ingresos_con_costo += importe
            else:
                ingresos_sin_costo += importe
                lineas_sin_costo += 1

        utilidad_parcial = ingresos_con_costo - costo_estimado
        productos_top = sorted(vendidos.values(), key=lambda x: (-x['piezas'], -x['importe']))[:5]
        chart = [
            {'fecha': dia.isoformat(), 'mostrador': a_moneda(data['mostrador']),
             'web': a_moneda(data['web'])}
            for dia, data in por_dia.items()
        ]

        # Pedidos web por atender: son pedidos simulados, NO ventas completadas.
        web_pendientes = db.session.execute(text('''
            SELECT COUNT(*) FROM ventas
            WHERE canal = 'web' AND estado = 'pendiente'
        ''')).scalar_one()

        # Foto actual del inventario; un umbral simple de 5 piezas.
        inventario_resumen = db.session.execute(text('''
            SELECT COUNT(*) AS activos,
                   COALESCE(SUM(CASE WHEN COALESCE(ip.existencia - ip.reservado, 0) <= 0 THEN 1 ELSE 0 END), 0) AS agotados,
                   COALESCE(SUM(CASE WHEN COALESCE(ip.existencia - ip.reservado, 0) > 0
                                          AND COALESCE(ip.existencia - ip.reservado, 0) <= 5
                                     THEN 1 ELSE 0 END), 0) AS bajos
            FROM productos p
            LEFT JOIN inventario_productos ip ON ip.producto_id = p.id
            WHERE p.activo = 1
        ''')).mappings().one()

        # Top 5 artículos con 5 o menos piezas, para orientar producción.
        reposicion = db.session.execute(text('''
            SELECT p.nombre, COALESCE(ip.existencia - ip.reservado, 0) AS disponible
            FROM productos p
            LEFT JOIN inventario_productos ip ON ip.producto_id = p.id
            WHERE p.activo = 1 AND COALESCE(ip.existencia - ip.reservado, 0) <= 5
            ORDER BY disponible ASC, p.nombre ASC LIMIT 5
        ''')).mappings().all()


        total_comercial = sum(por_canal.values())
        operaciones_totales = sum(conteo.values())
        ticket_promedio = total_comercial / operaciones_totales if operaciones_totales else Decimal(0)
        porcentaje_web = (por_canal['web'] / total_comercial * 100) if total_comercial else Decimal(0)
        mejor_fecha, mejor_total = max(
            ((dia, valores['mostrador'] + valores['web']) for dia, valores in por_dia.items()),
            key=lambda par: par[1]
        )

        return jsonify(status='ok', moneda='MXN', dias=dias,
            desde=inicio.isoformat(), hasta=hoy.isoformat(),
            ventas={
                'mostrador_cobrado': a_moneda(por_canal['mostrador']),
                'web_simulado_completado': a_moneda(por_canal['web']),
                'total_registrado': a_moneda(sum(por_canal.values())),
                'operaciones_mostrador': conteo['mostrador'],
                'pedidos_web_completados': conteo['web'],
                'ticket_promedio': a_moneda(ticket_promedio),
                'participacion_web_pct': a_moneda(porcentaje_web),
                'pedidos_web_pendientes': int(web_pendientes),
                'mejor_dia': mejor_fecha.isoformat(),
                'venta_mejor_dia': a_moneda(mejor_total)
            },
            rentabilidad={
                'utilidad_bruta_estimada_parcial': a_moneda(utilidad_parcial),
                'ingresos_con_costo': a_moneda(ingresos_con_costo),
                'ingresos_sin_costo': a_moneda(ingresos_sin_costo),
                'renglones_sin_costo': lineas_sin_costo,
                'completa': lineas_sin_costo == 0,
            },
            inventario={
                'productos_activos': int(inventario_resumen['activos']),
                'productos_agotados': int(inventario_resumen['agotados']),
                'productos_bajos': int(inventario_resumen['bajos']),
                'para_reponer': [
                    {'producto': x['nombre'], 'disponible': float(x['disponible'])}
                    for x in reposicion
                ]
            },
            serie=chart,
            mas_vendidos=[{'producto': p['nombre'], 'piezas': float(p['piezas']), 'importe': a_moneda(p['importe'])} for p in productos_top]
        ), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al generar dashboard')
        return jsonify(status='error', message='No se pudo consultar el dashboard.'), 500
