
from flask import Blueprint, jsonify
from sqlalchemy.orm import joinedload

from app.models import Producto


productos_bp = Blueprint(
    "productos",
    __name__,
    url_prefix="/api/productos"
)


# Obtener todos los productos activos
@productos_bp.get("/")
def obtener_productos():

    try:
        productos = (
            Producto.query
            .options(joinedload(Producto.categoria))
            .filter_by(activo=True)
            .order_by(Producto.id)
            .all()
        )

        return jsonify({
            "status": "ok",
            "total": len(productos),
            "productos": [
                producto.to_dict()
                for producto in productos
            ]
        }), 200

    except Exception:
        productos_bp.logger.exception(
            "Error al consultar productos"
        ) if hasattr(productos_bp, "logger") else None

        return jsonify({
            "status": "error",
            "message": "No se pudieron obtener los productos"
        }), 500


# Obtener un producto por ID
@productos_bp.get("/<int:producto_id>")
def obtener_producto(producto_id):

    producto = Producto.query.get_or_404(
        producto_id,
        description="Producto no encontrado"
    )

    if not producto.activo:
        return jsonify({
            "status": "error",
            "message": "Producto no disponible"
        }), 404

    return jsonify({
        "status": "ok",
        "producto": producto.to_dict()
    }), 200
