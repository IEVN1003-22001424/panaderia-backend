
from decimal import Decimal, InvalidOperation

from flask import (
    Blueprint, jsonify, request,
    current_app, g
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.utils.permisos import requiere_roles


recepciones_bp = Blueprint(
    "recepciones",
    __name__,
    url_prefix="/api/recepciones"
)

MAX_DECIMAL = Decimal("9999999999.9999")


def decimal_recepcion(valor, permite_cero=False):
    if (
        isinstance(valor, bool)
        or not isinstance(valor, (str, int, float))
    ):
        raise ValueError("Cantidad o costo inválido.")

    try:
        numero = Decimal(str(valor))
    except (InvalidOperation, ValueError):
        raise ValueError("Cantidad o costo no numérico.")

    if not numero.is_finite():
        raise ValueError("No se admiten valores infinitos.")

    if numero < 0 or (
        numero == 0 and not permite_cero
    ):
        raise ValueError(
            "La cantidad debe ser positiva."
        )

    if numero > MAX_DECIMAL:
        raise ValueError(
            "El valor supera el máximo permitido."
        )

    if numero != numero.quantize(Decimal("0.0001")):
        raise ValueError(
            "Se admiten hasta cuatro decimales."
        )

    return numero


@recepciones_bp.post("/compras/<int:compra_id>")
@requiere_roles("administrador", "almacen")
def recibir_compra(compra_id):

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Debes enviar un JSON válido."
        }), 400

    detalles = datos.get("detalles")
    observaciones = datos.get("observaciones", "")

    if (
        not isinstance(detalles, list)
        or not 1 <= len(detalles) <= 100
    ):
        return jsonify({
            "status": "error",
            "message": (
                "Debes incluir entre 1 y "
                "100 renglones de recepción."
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
            "message": "Observaciones inválidas."
        }), 400

    observaciones = observaciones.strip()

    recibidos = {}
    try:
        for detalle in detalles:

            if not isinstance(detalle, dict):
                raise ValueError(
                    "Cada renglón debe ser un objeto."
                )

            detalle_id = detalle.get("compra_detalle_id")

            if (
                type(detalle_id) is not int
                or detalle_id <= 0
            ):
                raise ValueError(
                    "ID de renglón inválido."
                )

            if detalle_id in recibidos:
                raise ValueError(
                    "No repitas un renglón "
                    "en la misma recepción."
                )

            cantidad = decimal_recepcion(
                detalle.get("cantidad_recibida")
            )

            costo = decimal_recepcion(
                detalle.get("costo_unitario_real"),
                permite_cero=True
            )

            recibidos[detalle_id] = {
                "cantidad": cantidad,
                "costo": costo
            }

    except ValueError as error:
        return jsonify({
            "status": "error",
            "message": str(error)
        }), 400

    try:
        # Bloquear la orden impide que dos
        # recepciones modifiquen al mismo tiempo
        # las cantidades pendientes.
        compra = db.session.execute(
            text("""
                SELECT id, estado
                FROM compras
                WHERE id = :compra_id
                FOR UPDATE
            """),
            {"compra_id": compra_id}
        ).mappings().first()

        if compra is None:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "La orden no existe."
            }), 404

        if compra["estado"] not in (
            "pendiente", "parcial"
        ):
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "La orden debe estar pendiente "
                    "o parcialmente recibida."
                )
            }), 409

        # Leer todos los renglones de la orden.
        lineas = db.session.execute(
            text("""
                SELECT
                    cd.id,
                    cd.insumo_id,
                    cd.cantidad_solicitada,
                    i.nombre,
                    i.activo
                FROM compra_detalle cd
                INNER JOIN insumos i
                    ON i.id = cd.insumo_id
                WHERE cd.compra_id = :compra_id
                ORDER BY cd.id
                FOR UPDATE
            """),
            {"compra_id": compra_id}
        ).mappings().all()

        lineas_por_id = {
            fila["id"]: fila
            for fila in lineas
        }

        if not lineas:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "La orden no tiene ingredientes."
            }), 409

        for detalle_id in recibidos:
            if detalle_id not in lineas_por_id:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "Uno de los renglones no "
                        "pertenece a esta orden."
                    )
                }), 400

        # Solo cuentan recepciones confirmadas.
        acumulados = db.session.execute(
            text("""
                SELECT
                    rd.compra_detalle_id,
                    COALESCE(
                        SUM(rd.cantidad_recibida), 0
                    ) AS recibido
                FROM recepcion_detalle rd
                INNER JOIN recepciones_compra rc
                    ON rc.id = rd.recepcion_id
                WHERE rc.compra_id = :compra_id
                  AND rc.estado = 'confirmada'
                GROUP BY rd.compra_detalle_id
            """),
            {"compra_id": compra_id}
        ).mappings().all()

        recibido_anterior = {
            fila["compra_detalle_id"]:
                Decimal(str(fila["recibido"]))
            for fila in acumulados
        }

        nuevo_acumulado = {}

        for linea in lineas:
            detalle_id = linea["id"]

            solicitado = Decimal(
                str(linea["cantidad_solicitada"])
            )

            anterior = recibido_anterior.get(
                detalle_id,
                Decimal("0")
            )

            adicional = recibidos.get(
                detalle_id, {}
            ).get("cantidad", Decimal("0"))

            total = anterior + adicional

            if total > solicitado:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "La recepción del ingrediente "
                        f"{linea['nombre']} supera "
                        "la cantidad pendiente."
                    )
                }), 409

            if (
                adicional > 0
                and not linea["activo"]
            ):
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        f"El ingrediente {linea['nombre']} "
                        "está inactivo."
                    )
                }), 409

            nuevo_acumulado[detalle_id] = total

        # Bloquear existencias en orden estable.
        insumo_ids = sorted({
            lineas_por_id[detalle_id]["insumo_id"]
            for detalle_id in recibidos
        })

        inventarios = {}

        for insumo_id in insumo_ids:

            inv = db.session.execute(
                text("""
                    SELECT
                        id, insumo_id, existencia
                    FROM inventario_insumos
                    WHERE insumo_id = :insumo_id
                    FOR UPDATE
                """),
                {"insumo_id": insumo_id}
            ).mappings().first()

            if inv is None:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "Falta el registro de inventario "
                        f"del insumo {insumo_id}."
                    )
                }), 409

            inventarios[insumo_id] = inv

        # Verificar capacidad antes de escribir.
        entradas_por_insumo = {}

        for detalle_id, item in recibidos.items():
            insumo_id = lineas_por_id[
                detalle_id
            ]["insumo_id"]

            entradas_por_insumo[insumo_id] = (
                entradas_por_insumo.get(
                    insumo_id, Decimal("0")
                )
                + item["cantidad"]
            )

        for insumo_id, cantidad in entradas_por_insumo.items():
            anterior = Decimal(
                str(inventarios[insumo_id]["existencia"])
            )

            if anterior + cantidad > MAX_DECIMAL:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "La entrada excede la capacidad "
                        "del inventario."
                    )
                }), 409

        # Crear la recepción ya confirmada.
        resultado = db.session.execute(
            text("""
                INSERT INTO recepciones_compra (
                    compra_id,
                    usuario_id,
                    estado,
                    observaciones
                )
                VALUES (
                    :compra_id,
                    :usuario_id,
                    'confirmada',
                    :observaciones
                )
            """),
            {
                "compra_id": compra_id,
                "usuario_id": g.usuario_actual.id,
                "observaciones": observaciones or None
            }
        )

        recepcion_id = resultado.lastrowid
        movimientos = []

        # Registrar cada renglón recibido.
        for detalle_id in sorted(recibidos):

            item = recibidos[detalle_id]
            linea = lineas_por_id[detalle_id]
            insumo_id = linea["insumo_id"]

            db.session.execute(
                text("""
                    INSERT INTO recepcion_detalle (
                        recepcion_id,
                        compra_detalle_id,
                        cantidad_recibida,
                        costo_unitario_real
                    )
                    VALUES (
                        :recepcion_id,
                        :detalle_id,
                        :cantidad,
                        :costo
                    )
                """),
                {
                    "recepcion_id": recepcion_id,
                    "detalle_id": detalle_id,
                    "cantidad": str(item["cantidad"]),
                    "costo": str(item["costo"])
                }
            )

            # El saldo se calcula desde la última
            # modificación realizada en la transacción.
            saldo_anterior = Decimal(str(
                inventarios[insumo_id]["existencia"]
            ))

            saldo_nuevo = (
                saldo_anterior + item["cantidad"]
            )

            db.session.execute(
                text("""
                    UPDATE inventario_insumos
                    SET
                        existencia = :saldo,
                        ultima_actualizacion = NOW()
                    WHERE id = :inventario_id
                """),
                {
                    "saldo": str(saldo_nuevo),
                    "inventario_id":
                        inventarios[insumo_id]["id"]
                }
            )

            movimiento = db.session.execute(
                text("""
                    INSERT INTO movimientos_inventario (
                        tipo_articulo,
                        insumo_id,
                        tipo_movimiento,
                        motivo,
                        cantidad,
                        saldo_anterior,
                        saldo_nuevo,
                        usuario_id,
                        referencia_tipo,
                        referencia_id,
                        observaciones
                    )
                    VALUES (
                        'insumo',
                        :insumo_id,
                        'entrada',
                        'Recepción de compra',
                        :cantidad,
                        :anterior,
                        :nuevo,
                        :usuario_id,
                        'recepcion_compra',
                        :recepcion_id,
                        :observaciones
                    )
                """),
                {
                    "insumo_id": insumo_id,
                    "cantidad": str(item["cantidad"]),
                    "anterior": str(saldo_anterior),
                    "nuevo": str(saldo_nuevo),
                    "usuario_id": g.usuario_actual.id,
                    "recepcion_id": recepcion_id,
                    "observaciones": observaciones or None
                }
            )

            movimientos.append(movimiento.lastrowid)

            # Mantener actualizado el saldo local
            # para el siguiente renglón.
            inventarios[insumo_id] = {
                **dict(inventarios[insumo_id]),
                "existencia": saldo_nuevo
            }

        # Determinar si toda la orden fue recibida.
        completa = all(
            nuevo_acumulado[linea["id"]]
            == Decimal(str(linea["cantidad_solicitada"]))
            for linea in lineas
        )

        estado_nuevo = (
            "recibida" if completa else "parcial"
        )

        db.session.execute(
            text("""
                UPDATE compras
                SET estado = :estado
                WHERE id = :compra_id
            """),
            {
                "estado": estado_nuevo,
                "compra_id": compra_id
            }
        )

        # Todo se confirma en una sola transacción.
        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": "Recepción confirmada correctamente.",
            "recepcion": {
                "id": recepcion_id,
                "compra_id": compra_id,
                "estado": "confirmada",
                "estado_compra": estado_nuevo,
                "usuario_id": g.usuario_actual.id,
                "total_renglones": len(recibidos),
                "movimientos_ids": movimientos
            }
        }), 201

    except IntegrityError:
        db.session.rollback()
        current_app.logger.exception(
            "Error de integridad en recepción"
        )
        return jsonify({
            "status": "error",
            "message": (
                "La recepción incumple una "
                "restricción de MySQL."
            )
        }), 409

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Error al recibir compra"
        )
        return jsonify({
            "status": "error",
            "message": "No se pudo confirmar la recepción."
        }), 500


@recepciones_bp.get("/")
@requiere_roles("administrador", "almacen")
def listar_recepciones():

    estado = request.args.get(
        "estado", default="", type=str
    ).strip().lower()

    if estado not in (
        "", "borrador", "confirmada", "cancelada"
    ):
        return jsonify({
            "status": "error",
            "message": "Estado de recepción no válido."
        }), 400

    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "10"))

        compra_raw = request.args.get(
            "compra_id", ""
        ).strip()

        compra_id = (
            int(compra_raw) if compra_raw else None
        )

        if (
            pagina < 1
            or limite < 1
            or limite > 100
            or (
                compra_id is not None
                and compra_id <= 0
            )
        ):
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": (
                "Los parámetros de consulta "
                "no son válidos."
            )
        }), 400

    parametros = {
        "estado": estado,
        "compra_id": compra_id,
        "limite": limite,
        "offset": (pagina - 1) * limite
    }

    condiciones = """
        (:estado = '' OR rc.estado = :estado)
        AND (
            :compra_id IS NULL
            OR rc.compra_id = :compra_id
        )
    """

    try:
        total = db.session.execute(
            text(f"""
                SELECT COUNT(*)
                FROM recepciones_compra rc
                WHERE {condiciones}
            """),
            parametros
        ).scalar_one()

        filas = db.session.execute(
            text(f"""
                SELECT
                    rc.id,
                    rc.compra_id,
                    rc.usuario_id,
                    rc.fecha_recepcion,
                    rc.estado,
                    rc.observaciones,

                    p.nombre AS proveedor,
                    c.estado AS estado_compra,

                    u.nombre AS responsable,
                    u.apellidos AS responsable_apellidos,

                    (
                        SELECT COUNT(*)
                        FROM recepcion_detalle rd
                        WHERE rd.recepcion_id = rc.id
                    ) AS total_renglones

                FROM recepciones_compra rc

                INNER JOIN compras c
                    ON c.id = rc.compra_id

                INNER JOIN proveedores p
                    ON p.id = c.proveedor_id

                LEFT JOIN usuarios u
                    ON u.id = rc.usuario_id

                WHERE {condiciones}

                ORDER BY
                    rc.fecha_recepcion DESC,
                    rc.id DESC

                LIMIT :limite OFFSET :offset
            """),
            parametros
        ).mappings().all()

        recepciones = []

        for fila in filas:
            recepciones.append({
                "id": fila["id"],
                "compra_id": fila["compra_id"],
                "proveedor": fila["proveedor"],
                "estado_compra": fila["estado_compra"],
                "usuario_id": fila["usuario_id"],
                "responsable": fila["responsable"],
                "responsable_apellidos": (
                    fila["responsable_apellidos"]
                ),
                "fecha_recepcion": (
                    fila["fecha_recepcion"].isoformat()
                    if fila["fecha_recepcion"]
                    else None
                ),
                "estado": fila["estado"],
                "observaciones": fila["observaciones"],
                "total_renglones": int(
                    fila["total_renglones"]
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
            "recepciones": recepciones
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar historial de recepciones"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el historial de recepciones."
            )
        }), 500


@recepciones_bp.get("/<int:recepcion_id>")
@requiere_roles("administrador", "almacen")
def obtener_detalle_recepcion(recepcion_id):

    if recepcion_id <= 0:
        return jsonify({
            "status": "error",
            "message": "ID de recepción no válido."
        }), 400

    try:
        recepcion = db.session.execute(
            text("""
                SELECT
                    rc.id,
                    rc.compra_id,
                    rc.usuario_id,
                    rc.fecha_recepcion,
                    rc.estado,
                    rc.observaciones,

                    c.estado AS estado_compra,
                    c.proveedor_id,

                    p.nombre AS proveedor,
                    p.contacto AS proveedor_contacto,
                    p.telefono AS proveedor_telefono,

                    u.nombre AS responsable,
                    u.apellidos AS responsable_apellidos

                FROM recepciones_compra rc

                INNER JOIN compras c
                    ON c.id = rc.compra_id

                INNER JOIN proveedores p
                    ON p.id = c.proveedor_id

                LEFT JOIN usuarios u
                    ON u.id = rc.usuario_id

                WHERE rc.id = :recepcion_id
            """),
            {"recepcion_id": recepcion_id}
        ).mappings().first()

        if recepcion is None:
            return jsonify({
                "status": "error",
                "message": "La recepción no existe."
            }), 404

        filas = db.session.execute(
            text("""
                SELECT
                    rd.id,
                    rd.compra_detalle_id,

                    cd.insumo_id,
                    i.nombre AS insumo,
                    um.abreviatura AS unidad,

                    cd.cantidad_solicitada,
                    cd.precio_unitario
                        AS precio_unitario_estimado,

                    rd.cantidad_recibida,
                    rd.costo_unitario_real

                FROM recepcion_detalle rd

                INNER JOIN compra_detalle cd
                    ON cd.id = rd.compra_detalle_id

                INNER JOIN insumos i
                    ON i.id = cd.insumo_id

                INNER JOIN unidades_medida um
                    ON um.id = i.unidad_id

                WHERE rd.recepcion_id = :recepcion_id

                ORDER BY rd.id ASC
            """),
            {"recepcion_id": recepcion_id}
        ).mappings().all()

        from decimal import Decimal, ROUND_HALF_UP

        detalles = []
        total_real = Decimal("0.00")

        for fila in filas:

            cantidad = Decimal(
                str(fila["cantidad_recibida"])
            )

            costo = Decimal(
                str(fila["costo_unitario_real"])
            )

            subtotal = (
                cantidad * costo
            ).quantize(
                Decimal("0.01"),
                rounding=ROUND_HALF_UP
            )

            total_real += subtotal

            detalles.append({
                "id": fila["id"],
                "compra_detalle_id": (
                    fila["compra_detalle_id"]
                ),
                "insumo_id": fila["insumo_id"],
                "insumo": fila["insumo"],
                "unidad": fila["unidad"],
                "cantidad_solicitada": float(
                    fila["cantidad_solicitada"]
                ),
                "precio_unitario_estimado": float(
                    fila["precio_unitario_estimado"]
                ),
                "cantidad_recibida": float(cantidad),
                "costo_unitario_real": float(costo),
                "subtotal_real": float(subtotal)
            })

        return jsonify({
            "status": "ok",
            "recepcion": {
                "id": recepcion["id"],
                "compra_id": recepcion["compra_id"],
                "proveedor_id": (
                    recepcion["proveedor_id"]
                ),
                "proveedor": recepcion["proveedor"],
                "proveedor_contacto": (
                    recepcion["proveedor_contacto"]
                ),
                "proveedor_telefono": (
                    recepcion["proveedor_telefono"]
                ),
                "usuario_id": recepcion["usuario_id"],
                "responsable": (
                    recepcion["responsable"]
                ),
                "responsable_apellidos": (
                    recepcion["responsable_apellidos"]
                ),
                "fecha_recepcion": (
                    recepcion["fecha_recepcion"].isoformat()
                    if recepcion["fecha_recepcion"]
                    else None
                ),
                "estado": recepcion["estado"],
                "estado_compra": (
                    recepcion["estado_compra"]
                ),
                "observaciones": (
                    recepcion["observaciones"]
                ),
                "total_renglones": len(detalles),
                "total_real": float(total_real),
                "moneda": "MXN",
                "detalles": detalles
            }
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar detalle de recepción"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el detalle de la recepción."
            )
        }), 500

