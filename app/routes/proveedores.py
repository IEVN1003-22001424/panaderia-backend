import re

from flask import Blueprint, jsonify, current_app, request
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.utils.permisos import requiere_roles


proveedores_bp = Blueprint(
    "proveedores",
    __name__,
    url_prefix="/api/proveedores"
)


# =========================================================
# VALIDACIÓN
# =========================================================

def validar_proveedor(datos):

    if not isinstance(datos, dict):
        return None, "Debes enviar un JSON válido."

    campos = {
        "nombre": 150,
        "contacto": 150,
        "telefono": 30,
        "correo": 150,
        "direccion": 2000
    }

    valores = {}

    for campo, longitud_maxima in campos.items():

        valor = datos.get(campo)

        if valor is None:
            valor = ""

        if not isinstance(valor, str):
            return None, f"El campo {campo} debe ser texto."

        valor = valor.strip()

        if len(valor) > longitud_maxima:
            return None, (
                f"El campo {campo} no puede superar "
                f"{longitud_maxima} caracteres."
            )

        valores[campo] = valor

    if not valores["nombre"]:
        return None, "El nombre del proveedor es obligatorio."

    correo = valores["correo"]

    if correo and not re.fullmatch(
        r"[^@\s]+@[^@\s]+\.[^@\s]+",
        correo
    ):
        return None, "El correo electrónico no tiene un formato válido."

    telefono = valores["telefono"]

    if telefono:

        if not re.fullmatch(r"[0-9+\-().\s]+", telefono):
            return None, "El teléfono contiene caracteres no permitidos."

        if sum(c.isdigit() for c in telefono) < 7:
            return None, "El teléfono debe contener al menos 7 dígitos."

    return {
        "nombre": valores["nombre"],
        "contacto": valores["contacto"] or None,
        "telefono": valores["telefono"] or None,
        "correo": valores["correo"] or None,
        "direccion": valores["direccion"] or None
    }, None


# =========================================================
# CONSULTAR PROVEEDORES
# =========================================================

@proveedores_bp.get("/")
@requiere_roles("administrador", "almacen")
def listar_proveedores():

    estado = request.args.get(
        "estado", default="todos", type=str
    ).strip().lower()

    busqueda = request.args.get(
        "buscar", default="", type=str
    ).strip()

    if estado not in ("todos", "activos", "inactivos"):

        return jsonify(
            status="error",
            message="Filtro de estado no válido."
        ), 400

    if len(busqueda) > 150:

        return jsonify(
            status="error",
            message="La búsqueda es demasiado larga."
        ), 400

    try:

        filas = db.session.execute(
            text("""
                SELECT
                    p.id,
                    p.nombre,
                    p.contacto,
                    p.telefono,
                    p.correo,
                    p.direccion,
                    p.activo,
                    p.fecha_registro

                FROM proveedores p

                WHERE (
                    :estado = 'todos'
                    OR (
                        :estado = 'activos'
                        AND p.activo = 1
                    )
                    OR (
                        :estado = 'inactivos'
                        AND p.activo = 0
                    )
                )

                AND (
                    :busqueda = ''
                    OR p.nombre LIKE :patron
                    OR COALESCE(p.contacto, '') LIKE :patron
                    OR COALESCE(p.correo, '') LIKE :patron
                )

                ORDER BY p.nombre ASC, p.id ASC
            """),
            {
                "estado": estado,
                "busqueda": busqueda,
                "patron": f"%{busqueda}%"
            }
        ).mappings().all()

        proveedores = []

        for fila in filas:

            proveedores.append({
                "id": fila["id"],
                "nombre": fila["nombre"],
                "contacto": fila["contacto"],
                "telefono": fila["telefono"],
                "correo": fila["correo"],
                "direccion": fila["direccion"],
                "activo": bool(fila["activo"]),

                "fecha_registro": (
                    fila["fecha_registro"].isoformat()
                    if fila["fecha_registro"]
                    else None
                )
            })

        total_activos = sum(
            1 for p in proveedores if p["activo"]
        )

        return jsonify(
            status="ok",
            total=len(proveedores),
            total_activos=total_activos,
            total_inactivos=len(proveedores) - total_activos,
            proveedores=proveedores
        ), 200

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar proveedores"
        )

        return jsonify(
            status="error",
            message="No se pudo consultar el catálogo de proveedores."
        ), 500


# =========================================================
# CREAR PROVEEDOR
# =========================================================

@proveedores_bp.post("/")
@requiere_roles("administrador", "almacen")
def registrar_proveedor():

    valores, error = validar_proveedor(
        request.get_json(silent=True)
    )

    if error:
        return jsonify(status="error", message=error), 400

    try:

        resultado = db.session.execute(
            text("""
                INSERT INTO proveedores (
                    nombre,
                    contacto,
                    telefono,
                    correo,
                    direccion,
                    activo
                )
                VALUES (
                    :nombre,
                    :contacto,
                    :telefono,
                    :correo,
                    :direccion,
                    1
                )
            """),
            valores
        )

        proveedor_id = resultado.lastrowid

        db.session.commit()

        return jsonify(
            status="ok",
            message="Proveedor registrado correctamente.",
            proveedor={
                "id": proveedor_id,
                **valores,
                "activo": True
            }
        ), 201

    except IntegrityError:

        db.session.rollback()

        return jsonify(
            status="error",
            message=(
                "No se pudo registrar el proveedor "
                "por una restricción de la base de datos."
            )
        ), 409

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Error al registrar proveedor"
        )

        return jsonify(
            status="error",
            message="No se pudo registrar el proveedor."
        ), 500


# =========================================================
# EDITAR PROVEEDOR
# =========================================================

@proveedores_bp.put("/<int:proveedor_id>")
@requiere_roles("administrador", "almacen")
def editar_proveedor(proveedor_id):

    valores, error = validar_proveedor(
        request.get_json(silent=True)
    )

    if error:
        return jsonify(status="error", message=error), 400

    try:

        proveedor = db.session.execute(
            text("""
                SELECT id, activo
                FROM proveedores
                WHERE id = :id
                FOR UPDATE
            """),
            {"id": proveedor_id}
        ).mappings().first()

        if proveedor is None:

            db.session.rollback()

            return jsonify(
                status="error",
                message="El proveedor no existe."
            ), 404

        db.session.execute(
            text("""
                UPDATE proveedores
                SET
                    nombre = :nombre,
                    contacto = :contacto,
                    telefono = :telefono,
                    correo = :correo,
                    direccion = :direccion
                WHERE id = :id
            """),
            {
                **valores,
                "id": proveedor_id
            }
        )

        activo = bool(proveedor["activo"])

        db.session.commit()

        return jsonify(
            status="ok",
            message="Proveedor actualizado correctamente.",
            proveedor={
                "id": proveedor_id,
                **valores,
                "activo": activo
            }
        ), 200

    except IntegrityError:

        db.session.rollback()

        return jsonify(
            status="error",
            message=(
                "No se pudo actualizar el proveedor "
                "por una restricción de la base de datos."
            )
        ), 409

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Error al actualizar proveedor"
        )

        return jsonify(
            status="error",
            message="No se pudo actualizar el proveedor."
        ), 500


# =========================================================
# CAMBIAR ESTADO DEL PROVEEDOR
# =========================================================

def cambiar_estado_proveedor(proveedor_id, activo):

    try:

        proveedor = db.session.execute(
            text("""
                SELECT id, nombre, activo
                FROM proveedores
                WHERE id = :id
                FOR UPDATE
            """),
            {"id": proveedor_id}
        ).mappings().first()

        if proveedor is None:

            db.session.rollback()

            return jsonify(
                status="error",
                message="El proveedor no existe."
            ), 404

        if bool(proveedor["activo"]) == activo:

            db.session.rollback()

            return jsonify(
                status="error",
                message=(
                    "El proveedor ya se encuentra activo."
                    if activo
                    else "El proveedor ya se encuentra inactivo."
                )
            ), 409

        db.session.execute(
            text("""
                UPDATE proveedores
                SET activo = :activo
                WHERE id = :id
            """),
            {
                "id": proveedor_id,
                "activo": int(activo)
            }
        )

        db.session.commit()

        return jsonify(
            status="ok",
            message=(
                "Proveedor reactivado correctamente."
                if activo
                else "Proveedor desactivado correctamente."
            ),
            proveedor={
                "id": proveedor_id,
                "nombre": proveedor["nombre"],
                "activo": activo
            }
        ), 200

    except IntegrityError:

        db.session.rollback()

        return jsonify(
            status="error",
            message="No se pudo cambiar el estado del proveedor."
        ), 409

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            "Error al cambiar estado del proveedor"
        )

        return jsonify(
            status="error",
            message="No se pudo cambiar el estado del proveedor."
        ), 500


# =========================================================
# ELIMINAR PROVEEDOR
# =========================================================

@proveedores_bp.delete("/<int:proveedor_id>")
@requiere_roles("administrador", "almacen")
def eliminar_proveedor(proveedor_id):

    return cambiar_estado_proveedor(proveedor_id, False)


# =========================================================
# REACTIVAR PROVEEDOR
# =========================================================

@proveedores_bp.patch("/<int:proveedor_id>/reactivar")
@requiere_roles("administrador", "almacen")
def reactivar_proveedor(proveedor_id):

    return cambiar_estado_proveedor(proveedor_id, True)