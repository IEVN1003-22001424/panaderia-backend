from flask import Blueprint, jsonify, current_app
from sqlalchemy import text
from app.extensions import db

# Endpoint publico: no devuelve costos de compra, movimientos ni datos de usuarios.
tienda_publica_bp = Blueprint('tienda_publica', __name__, url_prefix='/api/tienda')

@tienda_publica_bp.get('/productos')
def catalogo_publico():
    try:
        filas = db.session.execute(text('''
            SELECT p.id, p.clave, p.nombre, p.descripcion, p.precio,
                   p.unidad, p.imagen_url,
                   GREATEST(COALESCE(ip.existencia, 0) - COALESCE(ip.reservado, 0), 0) AS disponible
            FROM productos p
            LEFT JOIN inventario_productos ip ON ip.producto_id = p.id
            WHERE p.activo = 1
            ORDER BY p.nombre ASC, p.id ASC
        ''')).mappings().all()
        return jsonify({
            'status': 'ok',
            'productos': [{
                'id': row['id'],
                'clave': row['clave'],
                'nombre': row['nombre'],
                'descripcion': row['descripcion'] or '',
                'precio': float(row['precio']),
                'unidad': row['unidad'] or 'pieza',
                'imagen_url': row['imagen_url'],
                'disponible': float(row['disponible'])
            } for row in filas]
        }), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al listar productos de la tienda')
        return jsonify({'status': 'error', 'message': 'No se pudo cargar la tienda.'}), 500
