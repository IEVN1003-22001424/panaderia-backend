"""Consulta básica de costos estimados para Panadería El Faro."""
from decimal import Decimal, ROUND_HALF_UP
from flask import Blueprint, jsonify, current_app
from sqlalchemy import text
from app.extensions import db
from app.utils.permisos import requiere_roles

costos_precios_bp = Blueprint(
    "costos_precios", __name__, url_prefix="/api/costos-precios"
)

DOS = Decimal("0.01")

def redondear(valor):
    return float(Decimal(str(valor)).quantize(DOS, rounding=ROUND_HALF_UP))


@costos_precios_bp.get("/")
@requiere_roles("administrador")
def listar_costos_precios():
    try:
        productos = db.session.execute(text("""
            SELECT id, clave, nombre, precio, imagen_url, activo
            FROM productos
            ORDER BY nombre, id
        """)).mappings().all()

        # Solo se considera la receta activa más reciente por producto.
        recetas = db.session.execute(text("""
            SELECT r.id, r.producto_id, r.rendimiento
            FROM recetas r
            WHERE r.activa = 1
            ORDER BY r.producto_id, r.id DESC
        """)).mappings().all()
        recetas_por_producto = {}
        for r in recetas:
            recetas_por_producto.setdefault(r["producto_id"], r)

        detalles = db.session.execute(text("""
            SELECT rd.receta_id, rd.cantidad, i.costo_referencia
            FROM receta_detalle rd
            INNER JOIN insumos i ON i.id = rd.insumo_id
        """)).mappings().all()

        detalles_por_receta = {}
        for d in detalles:
            detalles_por_receta.setdefault(d["receta_id"], []).append(d)

        resultado = []
        for p in productos:
            receta = recetas_por_producto.get(p["id"])
            precio = Decimal(str(p["precio"] or 0))
            item = {
                "producto_id": p["id"],
                "clave": p["clave"],
                "nombre": p["nombre"],
                "imagen_url": p["imagen_url"],
                "activo": bool(p["activo"]),
                "precio_venta": redondear(precio),
                "receta_id": receta["id"] if receta else None,
                "rendimiento": float(receta["rendimiento"]) if receta else None,
                "costo_lote": None,
                "costo_unitario": None,
                "ganancia_unitaria": None,
                "margen_porcentaje": None,
                "estado_costo": "sin_receta" if not receta else "sin_costos"
            }

            if receta:
                lineas = detalles_por_receta.get(receta["id"], [])
                rendimiento = Decimal(str(receta["rendimiento"] or 0))
                # No inventamos costos para ingredientes sin referencia.
                completo = (
                    rendimiento > 0 and bool(lineas)
                    and all(
                        d["costo_referencia"] is not None
                        and Decimal(str(d["costo_referencia"])) > 0
                        for d in lineas
                    )
                )
                if completo:
                    costo_lote = sum(
                        Decimal(str(d["cantidad"])) *
                        Decimal(str(d["costo_referencia"]))
                        for d in lineas
                    )
                    costo_unitario = costo_lote / rendimiento
                    ganancia = precio - costo_unitario
                    item.update({
                        "costo_lote": redondear(costo_lote),
                        "costo_unitario": redondear(costo_unitario),
                        "ganancia_unitaria": redondear(ganancia),
                        "margen_porcentaje": (
                            redondear(ganancia * 100 / precio)
                            if precio > 0 else None
                        ),
                        "estado_costo": "calculado"
                    })
            resultado.append(item)

        return jsonify(status="ok", productos=resultado), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al calcular costos y precios")
        return jsonify(
            status="error",
            message="No fue posible consultar los costos."
        ), 500
