
from decimal import Decimal, InvalidOperation

from flask import (
    Blueprint, jsonify, request,
    current_app, g
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.utils.permisos import requiere_roles


ventas_bp = Blueprint(
    "ventas",
    __name__,
    url_prefix="/api/ventas"
)

MAX_DINERO = Decimal("999999999999.99")
MAX_EXISTENCIA = Decimal("99999999999.999")


def validar_dinero(valor):
    if (
        isinstance(valor, bool)
        or not isinstance(valor, (str, int, float))
    ):
        raise ValueError("Monto de efectivo inválido.")

    try:
        monto = Decimal(str(valor))
    except (InvalidOperation, ValueError):
        raise ValueError("Monto de efectivo no numérico.")

    if (
        not monto.is_finite()
        or monto < 0
        or monto > MAX_DINERO
        or monto != monto.quantize(Decimal("0.01"))
    ):
        raise ValueError(
            "El efectivo debe ser positivo o cero, "
            "y tener máximo dos decimales."
        )

    return monto


@ventas_bp.post("/mostrador")
@requiere_roles("administrador", "cajero")
def registrar_venta_mostrador():

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Debes enviar un JSON válido."
        }), 400

    articulos = datos.get("productos")
    observaciones = datos.get("observaciones", "")

    if (
        not isinstance(articulos, list)
        or not 1 <= len(articulos) <= 100
    ):
        return jsonify({
            "status": "error",
            "message": (
                "La venta debe contener entre "
                "1 y 100 productos."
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

    try:
        efectivo_recibido = validar_dinero(
            datos.get("efectivo_recibido")
        )

        cantidades = {}

        for articulo in articulos:

            if not isinstance(articulo, dict):
                raise ValueError(
                    "Cada producto debe ser un objeto."
                )

            producto_id = articulo.get("producto_id")
            cantidad = articulo.get("cantidad")

            if (
                type(producto_id) is not int
                or producto_id <= 0
            ):
                raise ValueError(
                    "Identificador de producto inválido."
                )

            if (
                type(cantidad) is not int
                or not 1 <= cantidad <= 1000000
            ):
                raise ValueError(
                    "La cantidad debe ser un entero "
                    "positivo de hasta un millón."
                )

            if producto_id in cantidades:
                raise ValueError(
                    "No repitas productos en la venta."
                )

            cantidades[producto_id] = cantidad

    except ValueError as error:
        return jsonify({
            "status": "error",
            "message": str(error)
        }), 400

    try:
        # Bloquear existencias de productos
        # en orden estable para evitar conflictos.
        productos = []
        subtotal_venta = Decimal("0.00")

        for producto_id in sorted(cantidades):

            fila = db.session.execute(
                text("""
                    SELECT
                        p.id,
                        p.clave,
                        p.nombre,
                        p.precio,
                        p.activo,
                        ip.id AS inventario_id,
                        ip.existencia,
                        ip.reservado

                    FROM productos p

                    INNER JOIN inventario_productos ip
                        ON ip.producto_id = p.id

                    WHERE p.id = :producto_id

                    FOR UPDATE
                """),
                {"producto_id": producto_id}
            ).mappings().first()

            if fila is None:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        f"El producto {producto_id} "
                        "no existe o no tiene inventario."
                    )
                }), 404

            if not fila["activo"]:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        f"El producto {fila['nombre']} "
                        "está inactivo."
                    )
                }), 409

            cantidad = Decimal(
                cantidades[producto_id]
            )

            existencia = Decimal(
                str(fila["existencia"])
            )

            reservado = Decimal(
                str(fila["reservado"])
            )

            disponible = existencia - reservado

            if disponible < cantidad:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        f"Existencia insuficiente de "
                        f"{fila['nombre']}. "
                        f"Disponible: {disponible}."
                    )
                }), 409

            precio = Decimal(str(fila["precio"]))

            if (
                not precio.is_finite()
                or precio < 0
                or precio > Decimal("9999999999.99")
            ):
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "El precio del producto "
                        "no es válido."
                    )
                }), 409

            subtotal = cantidad * precio

            if subtotal > MAX_DINERO:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "El subtotal excede "
                        "el máximo permitido."
                    )
                }), 400

            subtotal_venta += subtotal

            if subtotal_venta > MAX_DINERO:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "El total excede "
                        "el máximo permitido."
                    )
                }), 400

            productos.append({
                "id": producto_id,
                "nombre": fila["nombre"],
                "clave": fila["clave"],
                "inventario_id": fila["inventario_id"],
                "cantidad": cantidad,
                "precio": precio,
                "subtotal": subtotal,
                "existencia": existencia,
                "nuevo_saldo": existencia - cantidad
            })

        # Por ahora no aplicamos descuentos.
        descuento = Decimal("0.00")
        total = subtotal_venta - descuento

        if efectivo_recibido < total:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "El efectivo recibido es "
                    "insuficiente para pagar la venta."
                )
            }), 400

        cambio = efectivo_recibido - total

        # 1. Registrar la venta confirmada.
        resultado = db.session.execute(
            text("""
                INSERT INTO ventas (
                    cajero_id,
                    canal,
                    estado,
                    subtotal,
                    descuento,
                    total,
                    observaciones,
                    fecha_confirmacion
                )
                VALUES (
                    :cajero_id,
                    'mostrador',
                    'confirmada',
                    :subtotal,
                    :descuento,
                    :total,
                    :observaciones,
                    NOW()
                )
            """),
            {
                "cajero_id": g.usuario_actual.id,
                "subtotal": str(subtotal_venta),
                "descuento": str(descuento),
                "total": str(total),
                "observaciones": observaciones or None
            }
        )

        venta_id = resultado.lastrowid
        folio = f"ELF-POS-{venta_id:012d}"

        db.session.execute(
            text("""
                UPDATE ventas
                SET folio = :folio
                WHERE id = :venta_id
            """),
            {
                "folio": folio,
                "venta_id": venta_id
            }
        )

        movimientos_ids = []

        # 2. Registrar cada producto vendido.
        for producto in productos:

            db.session.execute(
                text("""
                    INSERT INTO venta_detalle (
                        venta_id,
                        producto_id,
                        cantidad,
                        precio_unitario,
                        subtotal
                    )
                    VALUES (
                        :venta_id,
                        :producto_id,
                        :cantidad,
                        :precio,
                        :subtotal
                    )
                """),
                {
                    "venta_id": venta_id,
                    "producto_id": producto["id"],
                    "cantidad": str(producto["cantidad"]),
                    "precio": str(producto["precio"]),
                    "subtotal": str(producto["subtotal"])
                }
            )

            # 3. Descontar inventario.
            db.session.execute(
                text("""
                    UPDATE inventario_productos
                    SET
                        existencia = :nuevo_saldo,
                        ultima_actualizacion = NOW()
                    WHERE id = :inventario_id
                """),
                {
                    "nuevo_saldo": str(
                        producto["nuevo_saldo"]
                    ),
                    "inventario_id":
                        producto["inventario_id"]
                }
            )

            # 4. Registrar movimiento auditable.
            movimiento = db.session.execute(
                text("""
                    INSERT INTO movimientos_inventario (
                        tipo_articulo,
                        producto_id,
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
                        'producto',
                        :producto_id,
                        'salida',
                        'Venta de mostrador',
                        :cantidad,
                        :anterior,
                        :nuevo,
                        :usuario_id,
                        'venta',
                        :venta_id,
                        :observaciones
                    )
                """),
                {
                    "producto_id": producto["id"],
                    "cantidad": str(producto["cantidad"]),
                    "anterior": str(producto["existencia"]),
                    "nuevo": str(producto["nuevo_saldo"]),
                    "usuario_id": g.usuario_actual.id,
                    "venta_id": venta_id,
                    "observaciones": observaciones or None
                }
            )

            movimientos_ids.append(
                movimiento.lastrowid
            )

        # 5. Registrar pago en efectivo.
        # El monto del pago es el importe
        # de la venta, no el efectivo entregado.
        db.session.execute(
            text("""
                INSERT INTO pagos (
                    venta_id,
                    metodo,
                    estado,
                    monto
                )
                VALUES (
                    :venta_id,
                    'efectivo',
                    'aprobado',
                    :monto
                )
            """),
            {
                "venta_id": venta_id,
                "monto": str(total)
            }
        )

        # 6. Confirmar todos los cambios juntos.
        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": "Venta registrada correctamente.",
            "venta": {
                "id": venta_id,
                "folio": folio,
                "canal": "mostrador",
                "estado": "confirmada",
                "cajero_id": g.usuario_actual.id,
                "subtotal": float(subtotal_venta),
                "descuento": float(descuento),
                "total": float(total),
                "metodo_pago": "efectivo",
                "efectivo_recibido": float(
                    efectivo_recibido
                ),
                "cambio": float(cambio),
                "movimientos_ids": movimientos_ids,
                "productos": [
                    {
                        "producto_id": p["id"],
                        "nombre": p["nombre"],
                        "cantidad": int(p["cantidad"]),
                        "precio_unitario": float(p["precio"]),
                        "subtotal": float(p["subtotal"])
                    }
                    for p in productos
                ]
            }
        }), 201

    except IntegrityError:
        db.session.rollback()

        current_app.logger.exception(
            "Restricción al registrar venta"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo registrar la venta "
                "por una restricción de MySQL."
            )
        }), 409

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al registrar venta de mostrador"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo registrar la venta."
        }), 500


@ventas_bp.get("/")
@requiere_roles("administrador", "cajero")
def listar_ventas():

    estado = request.args.get(
        "estado", default="", type=str
    ).strip().lower()

    canal = request.args.get(
        "canal", default="", type=str
    ).strip().lower()

    folio = request.args.get(
        "folio", default="", type=str
    ).strip()

    if canal not in ("", "web", "mostrador", "reparto"):
        return jsonify({
            "status": "error",
            "message": "Canal de venta no válido."
        }), 400

    # Utilizamos los estados del catálogo
    # de ventas, sin suponer estados adicionales.
    estados_validos = (
        "", "pendiente", "confirmada",
        "cancelada", "devuelta"
    )

    if estado not in estados_validos:
        return jsonify({
            "status": "error",
            "message": "Estado de venta no válido."
        }), 400

    if len(folio) > 50:
        return jsonify({
            "status": "error",
            "message": "El folio es demasiado largo."
        }), 400

    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "10"))

        if pagina < 1 or not 1 <= limite <= 100:
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Página o límite inválido."
        }), 400

    parametros = {
        "estado": estado,
        "canal": canal,
        "folio": folio,
        "limite": limite,
        "offset": (pagina - 1) * limite
    }

    filtros = """
        (:estado = '' OR v.estado = :estado)
        AND (:canal = '' OR v.canal = :canal)
        AND (:folio = '' OR v.folio = :folio)
    """

    try:
        total = db.session.execute(
            text(f"""
                SELECT COUNT(*)
                FROM ventas v
                WHERE {filtros}
            """),
            parametros
        ).scalar_one()

        filas = db.session.execute(
            text(f"""
                SELECT
                    v.id,
                    v.folio,
                    v.cliente_id,
                    v.cajero_id,
                    u.nombre AS cajero,
                    u.apellidos AS cajero_apellidos,
                    v.canal,
                    v.estado,
                    v.subtotal,
                    v.descuento,
                    v.total,
                    v.observaciones,
                    v.fecha_venta,
                    v.fecha_confirmacion,

                    (
                        SELECT COUNT(*)
                        FROM venta_detalle vd
                        WHERE vd.venta_id = v.id
                    ) AS total_renglones

                FROM ventas v

                LEFT JOIN usuarios u
                    ON u.id = v.cajero_id

                WHERE {filtros}

                ORDER BY v.fecha_venta DESC, v.id DESC

                LIMIT :limite OFFSET :offset
            """),
            parametros
        ).mappings().all()

        ventas = []

        for fila in filas:
            ventas.append({
                "id": fila["id"],
                "folio": fila["folio"],
                "cliente_id": fila["cliente_id"],
                "cajero_id": fila["cajero_id"],
                "cajero": fila["cajero"],
                "cajero_apellidos": (
                    fila["cajero_apellidos"]
                ),
                "canal": fila["canal"],
                "estado": fila["estado"],
                "subtotal": float(fila["subtotal"]),
                "descuento": float(fila["descuento"]),
                "total": float(fila["total"]),
                "observaciones": fila["observaciones"],
                "fecha_venta": (
                    fila["fecha_venta"].isoformat()
                    if fila["fecha_venta"]
                    else None
                ),
                "fecha_confirmacion": (
                    fila["fecha_confirmacion"].isoformat()
                    if fila["fecha_confirmacion"]
                    else None
                ),
                "total_renglones": int(
                    fila["total_renglones"]
                )
            })

        return jsonify({
            "status": "ok",
            "total": int(total),
            "pagina": pagina,
            "limite": limite,
            "total_paginas": (
                total + limite - 1
            ) // limite,
            "ventas": ventas
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar historial de ventas"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar el historial."
        }), 500


@ventas_bp.get("/<int:venta_id>")
@requiere_roles("administrador", "cajero")
def obtener_detalle_venta(venta_id):

    if venta_id <= 0:
        return jsonify({
            "status": "error",
            "message": "ID de venta inválido."
        }), 400

    try:
        venta = db.session.execute(
            text("""
                SELECT
                    v.id,
                    v.folio,
                    v.cliente_id,
                    v.cajero_id,
                    u.nombre AS cajero,
                    u.apellidos AS cajero_apellidos,
                    v.canal,
                    v.estado,
                    v.subtotal,
                    v.descuento,
                    v.total,
                    v.observaciones,
                    v.fecha_venta,
                    v.fecha_confirmacion

                FROM ventas v

                LEFT JOIN usuarios u
                    ON u.id = v.cajero_id

                WHERE v.id = :venta_id
            """),
            {"venta_id": venta_id}
        ).mappings().first()

        if venta is None:
            return jsonify({
                "status": "error",
                "message": "La venta no existe."
            }), 404

        filas = db.session.execute(
            text("""
                SELECT
                    vd.id,
                    vd.producto_id,
                    p.clave,
                    p.nombre AS producto,
                    p.unidad,
                    vd.cantidad,
                    vd.precio_unitario,
                    vd.subtotal

                FROM venta_detalle vd

                INNER JOIN productos p
                    ON p.id = vd.producto_id

                WHERE vd.venta_id = :venta_id

                ORDER BY vd.id ASC
            """),
            {"venta_id": venta_id}
        ).mappings().all()

        detalles = []

        for fila in filas:
            detalles.append({
                "id": fila["id"],
                "producto_id": fila["producto_id"],
                "clave": fila["clave"],
                "producto": fila["producto"],
                "unidad": fila["unidad"],
                "cantidad": float(fila["cantidad"]),
                "precio_unitario": float(
                    fila["precio_unitario"]
                ),
                "subtotal": float(fila["subtotal"])
            })

        pagos_filas = db.session.execute(
            text("""
                SELECT
                    id,
                    metodo,
                    estado,
                    monto,
                    referencia,
                    fecha_pago

                FROM pagos

                WHERE venta_id = :venta_id

                ORDER BY fecha_pago ASC, id ASC
            """),
            {"venta_id": venta_id}
        ).mappings().all()

        pagos = []

        for fila in pagos_filas:
            pagos.append({
                "id": fila["id"],
                "metodo": fila["metodo"],
                "estado": fila["estado"],
                "monto": float(fila["monto"]),
                "referencia": fila["referencia"],
                "fecha_pago": (
                    fila["fecha_pago"].isoformat()
                    if fila["fecha_pago"]
                    else None
                )
            })

        total_aprobado = sum(
            (
                Decimal(str(pago["monto"]))
                for pago in pagos
                if pago["estado"] == "aprobado"
            ),
            Decimal("0.00")
        )

        return jsonify({
            "status": "ok",
            "venta": {
                "id": venta["id"],
                "folio": venta["folio"],
                "cliente_id": venta["cliente_id"],
                "cajero_id": venta["cajero_id"],
                "cajero": venta["cajero"],
                "cajero_apellidos": (
                    venta["cajero_apellidos"]
                ),
                "canal": venta["canal"],
                "estado": venta["estado"],
                "subtotal": float(venta["subtotal"]),
                "descuento": float(venta["descuento"]),
                "total": float(venta["total"]),
                "observaciones": venta["observaciones"],
                "fecha_venta": (
                    venta["fecha_venta"].isoformat()
                    if venta["fecha_venta"]
                    else None
                ),
                "fecha_confirmacion": (
                    venta["fecha_confirmacion"].isoformat()
                    if venta["fecha_confirmacion"]
                    else None
                ),
                "moneda": "MXN",
                "total_renglones": len(detalles),
                "total_pagos_aprobados": float(
                    total_aprobado
                ),
                "detalles": detalles,
                "pagos": pagos
            }
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar detalle de venta"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el detalle de la venta."
            )
        }), 500
