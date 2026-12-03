from flask import Blueprint, jsonify, current_app
from sqlalchemy import text

from app.extensions import db
from app.utils.permisos import requiere_roles

pedidos_web_admin_bp = Blueprint(
    'pedidos_web_admin', __name__, url_prefix='/api/pedidos-web-admin'
)


@pedidos_web_admin_bp.post('/<int:venta_id>/completar')
@requiere_roles('administrador', 'cajero')
def completar_pedido_web(venta_id):
    """Marca el pedido web como entregado sin cobrar ni descontar inventario otra vez."""
    try:
        venta = db.session.execute(text("""
            SELECT v.id, v.folio, v.canal, v.estado
            FROM ventas v
            INNER JOIN pedidos_web_clientes pc ON pc.venta_id = v.id
            WHERE v.id = :id
            FOR UPDATE
        """), {'id': venta_id}).mappings().first()

        if venta is None or venta['canal'] != 'web':
            db.session.rollback()
            return jsonify(status='error', message='No existe un pedido web con ese ID.'), 404

        if venta['estado'] != 'pendiente':
            db.session.rollback()
            return jsonify(status='error', message='El pedido ya fue completado o no está pendiente.'), 409

        db.session.execute(text("""
            UPDATE ventas SET estado = 'confirmada', fecha_confirmacion = NOW()
            WHERE id = :id AND estado = 'pendiente'
        """), {'id': venta_id})
        db.session.commit()
        return jsonify(
            status='ok', message='Pedido web completado (entrega de demostración).',
            pedido={'id': venta_id, 'folio': venta['folio'],
                    'estado': 'confirmada', 'pago_simulado': True}
        ), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al completar pedido web')
        return jsonify(status='error', message='No se pudo completar el pedido web.'), 500


@pedidos_web_admin_bp.get('/resumen-ventas')
@requiere_roles('administrador')
def resumen_ventas_web():
    """Pedidos web de demostración completados en la fecha indicada.

    No representa dinero recibido ni altera cortes históricos.
    """
    from datetime import date, datetime, time, timedelta
    from flask import request

    fecha_texto = request.args.get('fecha', '').strip()
    try:
        fecha = date.fromisoformat(fecha_texto)
        if fecha.isoformat() != fecha_texto:
            raise ValueError()
    except (ValueError, TypeError):
        return jsonify(status='error', message='Fecha inválida. Usa AAAA-MM-DD.'), 400

    inicio = datetime.combine(fecha, time.min)
    fin = inicio + timedelta(days=1)
    try:
        fila = db.session.execute(text("""
            SELECT COUNT(*) AS cantidad, COALESCE(SUM(v.total), 0) AS total
            FROM ventas v
            INNER JOIN pedidos_web_clientes pc ON pc.venta_id = v.id
            WHERE v.canal = 'web'
              AND v.estado = 'confirmada'
              AND v.fecha_confirmacion >= :inicio
              AND v.fecha_confirmacion < :fin
        """), {'inicio': inicio, 'fin': fin}).mappings().one()

        return jsonify(
            status='ok', fecha=fecha.isoformat(), moneda='MXN',
            pedidos_web_completados=int(fila['cantidad']),
            ventas_web_simuladas=float(fila['total'])
        ), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al consultar ventas web simuladas')
        return jsonify(status='error', message='No se pudo consultar las ventas web.'), 500
