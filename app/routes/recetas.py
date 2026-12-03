
from flask import Blueprint, jsonify, current_app
from sqlalchemy import text

from app.extensions import db


recetas_bp = Blueprint(
    "recetas",
    __name__,
    url_prefix="/api/recetas"
)


@recetas_bp.get("/")
def obtener_recetas():
    try:
        resultado = db.session.execute(
            text("""
                SELECT
                    r.id,
                    r.producto_id,
                    p.clave,
                    p.nombre AS producto,
                    p.unidad,
                    r.version,
                    r.rendimiento,
                    r.gastos_indirectos,
                    r.observaciones
                FROM recetas r
                INNER JOIN productos p
                    ON p.id = r.producto_id
                WHERE r.activa = TRUE
                  AND p.activo = TRUE
                ORDER BY p.clave, r.version DESC
            """)
        ).mappings().all()

        recetas = []

        for fila in resultado:
            recetas.append({
                "id": fila["id"],
                "producto_id": fila["producto_id"],
                "clave": fila["clave"],
                "producto": fila["producto"],
                "unidad": fila["unidad"],
                "version": fila["version"],
                "rendimiento": float(fila["rendimiento"]),
                "gastos_indirectos": float(
                    fila["gastos_indirectos"]
                ),
                "observaciones": fila["observaciones"]
            })

        return jsonify({
            "status": "ok",
            "total": len(recetas),
            "recetas": recetas
        }), 200

    except Exception:
        current_app.logger.exception(
            "Error al consultar recetas"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudieron obtener las recetas"
        }), 500


@recetas_bp.get("/<int:receta_id>")
def obtener_detalle_receta(receta_id):
    try:
        receta = db.session.execute(
            text("""
                SELECT
                    r.id,
                    p.nombre AS producto,
                    p.clave,
                    p.unidad,
                    r.version,
                    r.rendimiento,
                    r.gastos_indirectos
                FROM recetas r
                INNER JOIN productos p
                    ON p.id = r.producto_id
                WHERE r.id = :receta_id
                  AND r.activa = TRUE
                  AND p.activo = TRUE
            """),
            {"receta_id": receta_id}
        ).mappings().first()

        if receta is None:
            return jsonify({
                "status": "error",
                "message": "Receta no encontrada"
            }), 404

        resultado = db.session.execute(
            text("""
                SELECT
                    i.id AS insumo_id,
                    i.nombre AS ingrediente,
                    rd.cantidad,
                    u.abreviatura AS unidad,
                    i.costo_referencia
                FROM receta_detalle rd
                INNER JOIN insumos i
                    ON i.id = rd.insumo_id
                INNER JOIN unidades_medida u
                    ON u.id = i.unidad_id
                WHERE rd.receta_id = :receta_id
                ORDER BY i.nombre
            """),
            {"receta_id": receta_id}
        ).mappings().all()

        ingredientes = []

        for fila in resultado:
            cantidad = fila["cantidad"]
            costo = fila["costo_referencia"]

            ingredientes.append({
                "insumo_id": fila["insumo_id"],
                "ingrediente": fila["ingrediente"],
                "cantidad": float(cantidad),
                "unidad": fila["unidad"],
                "costo_unitario": float(costo),
                "costo_total": round(
                    float(cantidad * costo), 2
                )
            })

        return jsonify({
            "status": "ok",
            "receta": {
                "id": receta["id"],
                "producto": receta["producto"],
                "clave": receta["clave"],
                "unidad": receta["unidad"],
                "version": receta["version"],
                "rendimiento": float(receta["rendimiento"]),
                "gastos_indirectos": float(
                    receta["gastos_indirectos"]
                ),
                "ingredientes": ingredientes
            }
        }), 200

    except Exception:
        current_app.logger.exception(
            "Error al consultar el detalle de la receta"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar la receta"
        }), 500
