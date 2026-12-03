
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, jsonify, request, current_app, g
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.utils.permisos import requiere_roles


compras_bp = Blueprint(
    "compras",
    __name__,
    url_prefix="/api/compras"
)


def validar_decimal(valor, permitir_cero=False):
    """
    Valida cantidades y precios DECIMAL(14,4).
    """
    if isinstance(valor, bool) or not isinstance(
        valor, (str, int, float)
    ):
        raise ValueError("Número no válido")

    try:
        numero = Decimal(str(valor))
    except (InvalidOperation, ValueError):
        raise ValueError("Número no válido")

    if not numero.is_finite():
        raise ValueError("Número no finito")

    if numero < 0 or (
        not permitir_cero and numero == 0
    ):
        raise ValueError("Número fuera de rango")

    if numero > Decimal("9999999999.9999"):
        raise ValueError("Número demasiado grande")

    if numero != numero.quantize(
        Decimal("0.0001")
    ):
        raise ValueError("Máximo 4 decimales")

    return numero


@compras_bp.post("/")
@requiere_roles("administrador", "almacen")
def crear_orden_compra():

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Debes enviar un JSON válido."
        }), 400

    proveedor_id = datos.get("proveedor_id")
    detalles = datos.get("detalles")
    observaciones = datos.get("observaciones", "")

    if (
        type(proveedor_id) is not int
        or proveedor_id <= 0
    ):
        return jsonify({
            "status": "error",
            "message": "Selecciona un proveedor válido."
        }), 400

    if (
        not isinstance(detalles, list)
        or len(detalles) == 0
        or len(detalles) > 100
    ):
        return jsonify({
            "status": "error",
            "message": (
                "La orden debe contener entre "
                "1 y 100 ingredientes."
            )
        }), 400

    if observaciones is None:
        observaciones = ""

    if (
        not isinstance(observaciones, str)
        or len(observaciones.strip()) > 2000
    ):
        return jsonify({
            "status": "error",
            "message": "Observaciones no válidas."
        }), 400

    observaciones = observaciones.strip()

    # Validar todo antes de escribir en MySQL.
    elementos = []
    ids_vistos = set()

    try:
        for detalle in detalles:

            if not isinstance(detalle, dict):
                raise ValueError(
                    "Cada detalle debe ser un objeto."
                )

            insumo_id = detalle.get("insumo_id")

            if (
                type(insumo_id) is not int
                or insumo_id <= 0
            ):
                raise ValueError(
                    "Identificador de insumo no válido."
                )

            if insumo_id in ids_vistos:
                raise ValueError(
                    "No repitas ingredientes en la orden."
                )

            ids_vistos.add(insumo_id)

            cantidad = validar_decimal(
                detalle.get("cantidad_solicitada")
            )

            precio = validar_decimal(
                detalle.get("precio_unitario"),
                permitir_cero=True
            )

            subtotal = (
                cantidad * precio
            ).quantize(
                Decimal("0.01"),
                rounding=ROUND_HALF_UP
            )

            elementos.append({
                "insumo_id": insumo_id,
                "cantidad": cantidad,
                "precio": precio,
                "subtotal": subtotal
            })

    except ValueError as error:
        return jsonify({
            "status": "error",
            "message": str(error)
        }), 400

    total_estimado = sum(
        (
            elemento["subtotal"]
            for elemento in elementos
        ),
        Decimal("0.00")
    )

    # La columna compras.total_estimado
    # es DECIMAL(14,2).
    if total_estimado > Decimal("999999999999.99"):
        return jsonify({
            "status": "error",
            "message": (
                "El total excede el límite permitido."
            )
        }), 400

    try:
        # Verificar proveedor activo.
        proveedor = db.session.execute(
            text("""
                SELECT id, nombre, activo
                FROM proveedores
                WHERE id = :proveedor_id
                FOR UPDATE
            """),
            {"proveedor_id": proveedor_id}
        ).mappings().first()

        if proveedor is None:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "El proveedor no existe."
            }), 404

        if not proveedor["activo"]:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "El proveedor está inactivo."
            }), 409

        # Validar que todos los ingredientes
        # existan y se encuentren activos.
        for elemento in elementos:

            insumo = db.session.execute(
                text("""
                    SELECT id, nombre, activo
                    FROM insumos
                    WHERE id = :insumo_id
                    FOR UPDATE
                """),
                {
                    "insumo_id": elemento["insumo_id"]
                }
            ).mappings().first()

            if insumo is None or not insumo["activo"]:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "El ingrediente con ID "
                        f"{elemento['insumo_id']} "
                        "no existe o está inactivo."
                    )
                }), 409

            elemento["nombre"] = insumo["nombre"]

        # Registrar encabezado de la orden.
        resultado = db.session.execute(
            text("""
                INSERT INTO compras (
                    proveedor_id,
                    usuario_id,
                    estado,
                    total_estimado,
                    observaciones
                )
                VALUES (
                    :proveedor_id,
                    :usuario_id,
                    'borrador',
                    :total_estimado,
                    :observaciones
                )
            """),
            {
                "proveedor_id": proveedor_id,
                "usuario_id": g.usuario_actual.id,
                "total_estimado": str(total_estimado),
                "observaciones": (
                    observaciones or None
                )
            }
        )

        compra_id = resultado.lastrowid

        # Registrar ingredientes solicitados.
        for elemento in elementos:

            db.session.execute(
                text("""
                    INSERT INTO compra_detalle (
                        compra_id,
                        insumo_id,
                        cantidad_solicitada,
                        precio_unitario
                    )
                    VALUES (
                        :compra_id,
                        :insumo_id,
                        :cantidad,
                        :precio
                    )
                """),
                {
                    "compra_id": compra_id,
                    "insumo_id": elemento["insumo_id"],
                    "cantidad": str(elemento["cantidad"]),
                    "precio": str(elemento["precio"])
                }
            )

        # Encabezado y detalles se guardan juntos.
        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": (
                "Orden de compra creada correctamente."
            ),
            "compra": {
                "id": compra_id,
                "proveedor_id": proveedor_id,
                "proveedor": proveedor["nombre"],
                "usuario_id": g.usuario_actual.id,
                "estado": "borrador",
                "total_estimado": float(total_estimado),
                "moneda": "MXN",
                "total_ingredientes": len(elementos),
                "observaciones": observaciones,
                "detalles": [
                    {
                        "insumo_id": e["insumo_id"],
                        "insumo": e["nombre"],
                        "cantidad_solicitada": float(
                            e["cantidad"]
                        ),
                        "precio_unitario": float(
                            e["precio"]
                        ),
                        "subtotal_estimado": float(
                            e["subtotal"]
                        )
                    }
                    for e in elementos
                ]
            }
        }), 201

    except IntegrityError:
        db.session.rollback()

        current_app.logger.exception(
            "Restricción al crear orden de compra"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo guardar la orden "
                "por una restricción de MySQL."
            )
        }), 409

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al crear orden de compra"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo crear la orden de compra."
            )
        }), 500


@compras_bp.get("/")
@requiere_roles("administrador", "almacen")
def listar_ordenes_compra():

    estado = request.args.get(
        "estado", default="", type=str
    ).strip().lower()

    if len(estado) > 30:
        return jsonify({
            "status": "error",
            "message": "El filtro de estado es demasiado largo."
        }), 400

    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "10"))

        if pagina < 1 or limite < 1 or limite > 100:
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Página o límite no válido."
        }), 400

    desplazamiento = (pagina - 1) * limite

    parametros = {
        "estado": estado,
        "limite": limite,
        "desplazamiento": desplazamiento
    }

    try:
        total = db.session.execute(
            text("""
                SELECT COUNT(*)
                FROM compras c
                WHERE (
                    :estado = ''
                    OR c.estado = :estado
                )
            """),
            parametros
        ).scalar_one()

        filas = db.session.execute(
            text("""
                SELECT
                    c.id,
                    c.proveedor_id,
                    p.nombre AS proveedor,
                    c.usuario_id,
                    u.nombre AS responsable,
                    c.fecha_orden,
                    c.estado,
                    c.total_estimado,
                    c.observaciones,
                    c.fecha_registro,

                    (
                        SELECT COUNT(*)
                        FROM compra_detalle cd
                        WHERE cd.compra_id = c.id
                    ) AS total_ingredientes

                FROM compras c

                INNER JOIN proveedores p
                    ON p.id = c.proveedor_id

                LEFT JOIN usuarios u
                    ON u.id = c.usuario_id

                WHERE (
                    :estado = ''
                    OR c.estado = :estado
                )

                ORDER BY
                    c.fecha_orden DESC,
                    c.id DESC

                LIMIT :limite
                OFFSET :desplazamiento
            """),
            parametros
        ).mappings().all()

        ordenes = []

        for fila in filas:
            ordenes.append({
                "id": fila["id"],
                "proveedor_id": fila["proveedor_id"],
                "proveedor": fila["proveedor"],
                "usuario_id": fila["usuario_id"],
                "responsable": fila["responsable"],
                "fecha_orden": (
                    fila["fecha_orden"].isoformat()
                    if fila["fecha_orden"]
                    else None
                ),
                "estado": fila["estado"],
                "total_estimado": float(
                    fila["total_estimado"]
                ),
                "observaciones": fila["observaciones"],
                "fecha_registro": (
                    fila["fecha_registro"].isoformat()
                    if fila["fecha_registro"]
                    else None
                ),
                "total_ingredientes": int(
                    fila["total_ingredientes"]
                )
            })

        return jsonify({
            "status": "ok",
            "total": total,
            "pagina": pagina,
            "limite": limite,
            "total_paginas": (
                total + limite - 1
            ) // limite,
            "ordenes": ordenes
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar historial de compras"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar el historial."
        }), 500


@compras_bp.get("/<int:compra_id>")
@requiere_roles("administrador", "almacen")
def obtener_detalle_compra(compra_id):

    if compra_id <= 0:
        return jsonify({
            "status": "error",
            "message": "Identificador de compra no válido."
        }), 400

    try:
        compra = db.session.execute(
            text("""
                SELECT
                    c.id,
                    c.proveedor_id,
                    p.nombre AS proveedor,
                    p.contacto AS proveedor_contacto,
                    p.telefono AS proveedor_telefono,
                    p.correo AS proveedor_correo,

                    c.usuario_id,
                    u.nombre AS responsable,

                    c.fecha_orden,
                    c.fecha_registro,
                    c.estado,
                    c.total_estimado,
                    c.observaciones

                FROM compras c

                INNER JOIN proveedores p
                    ON p.id = c.proveedor_id

                LEFT JOIN usuarios u
                    ON u.id = c.usuario_id

                WHERE c.id = :compra_id
            """),
            {"compra_id": compra_id}
        ).mappings().first()

        if compra is None:
            return jsonify({
                "status": "error",
                "message": "La orden de compra no existe."
            }), 404

        filas = db.session.execute(
            text("""
                SELECT
                    cd.id,
                    cd.insumo_id,
                    i.nombre AS insumo,
                    um.abreviatura AS unidad,
                    cd.cantidad_solicitada,
                    cd.precio_unitario

                FROM compra_detalle cd

                INNER JOIN insumos i
                    ON i.id = cd.insumo_id

                INNER JOIN unidades_medida um
                    ON um.id = i.unidad_id

                WHERE cd.compra_id = :compra_id

                ORDER BY cd.id ASC
            """),
            {"compra_id": compra_id}
        ).mappings().all()

        detalles = []

        for fila in filas:

            cantidad = float(
                fila["cantidad_solicitada"]
            )

            precio = float(
                fila["precio_unitario"]
            )

            detalles.append({
                "id": fila["id"],
                "insumo_id": fila["insumo_id"],
                "insumo": fila["insumo"],
                "unidad": fila["unidad"],
                "cantidad_solicitada": cantidad,
                "precio_unitario": precio,
                "subtotal_estimado": round(
                    cantidad * precio, 2
                )
            })

        return jsonify({
            "status": "ok",
            "compra": {
                "id": compra["id"],
                "proveedor_id": compra["proveedor_id"],
                "proveedor": compra["proveedor"],
                "proveedor_contacto": (
                    compra["proveedor_contacto"]
                ),
                "proveedor_telefono": (
                    compra["proveedor_telefono"]
                ),
                "proveedor_correo": (
                    compra["proveedor_correo"]
                ),
                "usuario_id": compra["usuario_id"],
                "responsable": compra["responsable"],
                "fecha_orden": (
                    compra["fecha_orden"].isoformat()
                    if compra["fecha_orden"]
                    else None
                ),
                "fecha_registro": (
                    compra["fecha_registro"].isoformat()
                    if compra["fecha_registro"]
                    else None
                ),
                "estado": compra["estado"],
                "total_estimado": float(
                    compra["total_estimado"]
                ),
                "moneda": "MXN",
                "observaciones": compra["observaciones"],
                "total_ingredientes": len(detalles),
                "detalles": detalles
            }
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar detalle de compra"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el detalle de la orden."
            )
        }), 500


@compras_bp.post("/<int:compra_id>/enviar")
@requiere_roles("administrador", "almacen")
def enviar_orden_compra(compra_id):

    if compra_id <= 0:
        return jsonify({
            "status": "error",
            "message": "ID de compra inválido."
        }), 400

    try:
        compra = db.session.execute(
            text("""
                SELECT id, estado
                FROM compras
                WHERE id = :id
                FOR UPDATE
            """),
            {"id": compra_id}
        ).mappings().first()

        if compra is None:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "La orden no existe."
            }), 404

        if compra["estado"] != "borrador":
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "Solo se pueden enviar "
                    "órdenes en borrador."
                )
            }), 409

        total = db.session.execute(
            text("""
                SELECT COUNT(*)
                FROM compra_detalle
                WHERE compra_id = :id
            """),
            {"id": compra_id}
        ).scalar_one()

        if total == 0:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "No puedes enviar una orden "
                    "sin ingredientes."
                )
            }), 409

        db.session.execute(
            text("""
                UPDATE compras
                SET estado = 'pendiente'
                WHERE id = :id
            """),
            {"id": compra_id}
        )

        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": "Orden enviada correctamente.",
            "compra_id": compra_id,
            "estado": "pendiente"
        }), 200

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Error al enviar orden de compra"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo enviar la orden."
        }), 500

@compras_bp.get("/<int:compra_id>/pendientes")
@requiere_roles("administrador", "almacen")
def obtener_pendientes_compra(compra_id):
    if compra_id <= 0:
        return jsonify({"status": "error", "message": "ID de compra inválido."}), 400

    try:
        compra = db.session.execute(text("""
            SELECT c.id, c.estado, p.nombre AS proveedor
            FROM compras c
            INNER JOIN proveedores p ON p.id = c.proveedor_id
            WHERE c.id = :compra_id
        """), {"compra_id": compra_id}).mappings().first()

        if compra is None:
            return jsonify({"status": "error", "message": "La orden no existe."}), 404

        filas = db.session.execute(text("""
            SELECT
                cd.id AS compra_detalle_id,
                cd.insumo_id,
                i.nombre AS insumo,
                um.abreviatura AS unidad,
                cd.cantidad_solicitada,
                cd.precio_unitario,
                COALESCE(SUM(CASE WHEN rc.estado = 'confirmada'
                    THEN rd.cantidad_recibida ELSE 0 END), 0) AS cantidad_recibida
            FROM compra_detalle cd
            INNER JOIN insumos i ON i.id = cd.insumo_id
            INNER JOIN unidades_medida um ON um.id = i.unidad_id
            LEFT JOIN recepcion_detalle rd ON rd.compra_detalle_id = cd.id
            LEFT JOIN recepciones_compra rc ON rc.id = rd.recepcion_id
            WHERE cd.compra_id = :compra_id
            GROUP BY cd.id, cd.insumo_id, i.nombre, um.abreviatura,
                     cd.cantidad_solicitada, cd.precio_unitario
            ORDER BY cd.id
        """), {"compra_id": compra_id}).mappings().all()

        lineas = []
        for fila in filas:
            solicitado = Decimal(str(fila["cantidad_solicitada"]))
            recibido = Decimal(str(fila["cantidad_recibida"]))
            lineas.append({
                "compra_detalle_id": fila["compra_detalle_id"],
                "insumo_id": fila["insumo_id"],
                "insumo": fila["insumo"],
                "unidad": fila["unidad"],
                "cantidad_solicitada": float(solicitado),
                "cantidad_recibida": float(recibido),
                "cantidad_pendiente": float(max(Decimal("0"), solicitado - recibido)),
                "precio_unitario": float(fila["precio_unitario"]),
            })

        return jsonify({
            "status": "ok",
            "compra": {
                "id": compra["id"],
                "estado": compra["estado"],
                "proveedor": compra["proveedor"],
                "lineas": lineas,
            }
        }), 200

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Error al consultar pendientes de compra")
        return jsonify({
            "status": "error", "message": "No se pudieron consultar los pendientes."
        }), 500
