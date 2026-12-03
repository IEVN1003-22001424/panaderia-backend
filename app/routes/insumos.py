
from flask import Blueprint, jsonify, current_app
from sqlalchemy.orm import joinedload

from app.models import Insumo


insumos_bp = Blueprint(
    "insumos",
    __name__,
    url_prefix="/api/insumos"
)


@insumos_bp.get("/")
def obtener_insumos():

    try:
        insumos = (
            Insumo.query
            .options(joinedload(Insumo.unidad_medida))
            .filter_by(activo=True)
            .order_by(Insumo.id)
            .all()
        )

        return jsonify({
            "status": "ok",
            "total": len(insumos),
            "insumos": [
                insumo.to_dict()
                for insumo in insumos
            ]
        }), 200

    except Exception:
        current_app.logger.exception(
            "Error al consultar insumos"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudieron obtener los insumos"
        }), 500


@insumos_bp.get("/<int:insumo_id>")
def obtener_insumo(insumo_id):

    insumo = Insumo.query.get_or_404(
        insumo_id,
        description="Insumo no encontrado"
    )

    if not insumo.activo:
        return jsonify({
            "status": "error",
            "message": "Insumo no disponible"
        }), 404

    return jsonify({
        "status": "ok",
        "insumo": insumo.to_dict()
    }), 200
