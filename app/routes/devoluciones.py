
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import (
    Blueprint, jsonify, request,
    current_app, g
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.utils.permisos import requiere_roles


devoluciones_bp = Blueprint(
    "devoluciones",
    __name__,
    url_prefix="/api/devoluciones"
)

MAX_DINERO = Decimal("999999999999.99")


@devoluciones_bp.post("/")
@requiere_roles("administrador", "cajero")
def solicitar_devolucion():

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Debes enviar un JSON válido."
        }), 400

    venta_id = datos.get("venta_id")
    motivo = datos.get("motivo")
    detalles = datos.get("detalles")

    if type(venta_id) is not int or venta_id <= 0:
        return jsonify({
            "status": "error",
            "message": "Selecciona una venta válida."
        }), 400

    if not isinstance(motivo, str):
        return jsonify({
            "status": "error",
            "message": "El motivo debe ser texto."
        }), 400

    motivo = motivo.strip()

    if not 10 <= len(motivo) <= 2000:
        return jsonify({
            "status": "error",
            "message": (
                "El motivo debe tener entre "
                "10 y 2000 caracteres."
            )
        }), 400

    if (
        not isinstance(detalles, list)
        or not 1 <= len(detalles) <= 100
    ):
        return jsonify({
            "status": "error",
            "message": (
                "La solicitud debe contener "
                "entre 1 y 100 renglones."
            )
        }), 400

    solicitados = {}

    for item in detalles:

        if not isinstance(item, dict):
            return jsonify({
                "status": "error",
                "message": "Renglón de devolución inválido."
            }), 400

        detalle_id = item.get("venta_detalle_id")
        cantidad = item.get("cantidad")
        destino = item.get("destino", "merma")

        if type(detalle_id) is not int or detalle_id <= 0:
            return jsonify({
                "status": "error",
                "message": "ID de renglón inválido."
            }), 400

        if (
            type(cantidad) is not int
            or not 1 <= cantidad <= 1000000
        ):
            return jsonify({
                "status": "error",
                "message": (
                    "La cantidad debe ser "
                    "un entero positivo."
                )
            }), 400

        if destino not in ("inventario", "merma"):
            return jsonify({
                "status": "error",
                "message": "Destino de devolución inválido."
            }), 400

        if detalle_id in solicitados:
            return jsonify({
                "status": "error",
                "message": (
                    "No repitas el mismo renglón "
                    "en una solicitud."
                )
            }), 400

        solicitados[detalle_id] = {
            "cantidad": Decimal(cantidad),
            "destino": destino
        }

    try:
        # Bloqueamos la venta para serializar
        # las solicitudes de devolución.
        venta = db.session.execute(
            text("""
                SELECT
                    id, folio, estado,
                    subtotal, descuento, total
                FROM ventas
                WHERE id = :venta_id
                FOR UPDATE
            """),
            {"venta_id": venta_id}
        ).mappings().first()

        if venta is None:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "La venta no existe."
            }), 404

        if venta["estado"] != "confirmada":
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "Solo se admiten devoluciones "
                    "de ventas confirmadas."
                )
            }), 409

        # Las ventas del POS inicial no incluyen
        # descuentos. Los casos con descuentos
        # requerirán prorrateo posterior.
        if Decimal(str(venta["descuento"])) != 0:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "Las devoluciones de ventas con "
                    "descuento aún no están habilitadas."
                )
            }), 409

        # Verificar que exista pago aprobado.
        pagado = db.session.execute(
            text("""
                SELECT COALESCE(SUM(monto), 0)
                FROM pagos
                WHERE venta_id = :venta_id
                  AND estado = 'aprobado'
            """),
            {"venta_id": venta_id}
        ).scalar_one()

        if Decimal(str(pagado)) < Decimal(
            str(venta["total"])
        ):
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "La venta no tiene un pago "
                    "aprobado por su importe total."
                )
            }), 409

        # Leer los renglones originales.
        filas = db.session.execute(
            text("""
                SELECT
                    vd.id,
                    vd.producto_id,
                    p.nombre AS producto,
                    vd.cantidad,
                    vd.precio_unitario,
                    vd.subtotal

                FROM venta_detalle vd

                INNER JOIN productos p
                    ON p.id = vd.producto_id

                WHERE vd.venta_id = :venta_id

                ORDER BY vd.id
            """),
            {"venta_id": venta_id}
        ).mappings().all()

        lineas = {
            fila["id"]: fila
            for fila in filas
        }

        for detalle_id in solicitados:
            if detalle_id not in lineas:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "Un producto no pertenece "
                        "a la venta seleccionada."
                    )
                }), 400

        # Las solicitudes pendientes también
        # se consideran para evitar que se pidan
        # devoluciones por más de lo vendido.
        anteriores = db.session.execute(
            text("""
                SELECT
                    dd.venta_detalle_id,
                    COALESCE(
                        SUM(dd.cantidad), 0
                    ) AS cantidad_comprometida

                FROM devolucion_detalle dd

                INNER JOIN devoluciones d
                    ON d.id = dd.devolucion_id

                WHERE d.venta_id = :venta_id
                  AND d.estado IN (
                      'pendiente', 'aprobada'
                  )

                GROUP BY dd.venta_detalle_id
            """),
            {"venta_id": venta_id}
        ).mappings().all()

        comprometidas = {
            fila["venta_detalle_id"]:
                Decimal(
                    str(fila["cantidad_comprometida"])
                )
            for fila in anteriores
        }

        elementos = []
        monto_total = Decimal("0.00")

        for detalle_id, item in solicitados.items():

            linea = lineas[detalle_id]

            vendida = Decimal(
                str(linea["cantidad"])
            )

            comprometida = comprometidas.get(
                detalle_id,
                Decimal("0")
            )

            disponible = vendida - comprometida

            if item["cantidad"] > disponible:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "La cantidad solicitada de "
                        f"{linea['producto']} supera "
                        "la cantidad disponible "
                        "para devolución."
                    )
                }), 409

            # Usamos el precio original,
            # nunca el precio actual.
            precio = Decimal(
                str(linea["precio_unitario"])
            )

            importe = (
                item["cantidad"] * precio
            ).quantize(
                Decimal("0.01"),
                rounding=ROUND_HALF_UP
            )

            monto_total += importe

            if monto_total > MAX_DINERO:
                db.session.rollback()
                return jsonify({
                    "status": "error",
                    "message": (
                        "El monto excede "
                        "el máximo permitido."
                    )
                }), 400

            elementos.append({
                "venta_detalle_id": detalle_id,
                "producto": linea["producto"],
                "cantidad": item["cantidad"],
                "destino": item["destino"],
                "monto": importe
            })

        # Registrar solicitud pendiente.
        resultado = db.session.execute(
            text("""
                INSERT INTO devoluciones (
                    venta_id,
                    usuario_id,
                    motivo,
                    estado,
                    monto_total
                )
                VALUES (
                    :venta_id,
                    :usuario_id,
                    :motivo,
                    'pendiente',
                    :monto
                )
            """),
            {
                "venta_id": venta_id,
                "usuario_id": g.usuario_actual.id,
                "motivo": motivo,
                "monto": str(monto_total)
            }
        )

        devolucion_id = resultado.lastrowid

        for elemento in elementos:

            db.session.execute(
                text("""
                    INSERT INTO devolucion_detalle (
                        devolucion_id,
                        venta_detalle_id,
                        cantidad,
                        monto,
                        destino
                    )
                    VALUES (
                        :devolucion_id,
                        :detalle_id,
                        :cantidad,
                        :monto,
                        :destino
                    )
                """),
                {
                    "devolucion_id": devolucion_id,
                    "detalle_id":
                        elemento["venta_detalle_id"],
                    "cantidad": str(
                        elemento["cantidad"]
                    ),
                    "monto": str(
                        elemento["monto"]
                    ),
                    "destino": elemento["destino"]
                }
            )

        # No cambiar inventario, venta o pagos.
        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": (
                "Solicitud de devolución "
                "registrada correctamente."
            ),
            "devolucion": {
                "id": devolucion_id,
                "venta_id": venta_id,
                "folio": venta["folio"],
                "estado": "pendiente",
                "usuario_id": g.usuario_actual.id,
                "motivo": motivo,
                "monto_total": float(monto_total),
                "moneda": "MXN",
                "detalles": [
                    {
                        "venta_detalle_id":
                            e["venta_detalle_id"],
                        "producto": e["producto"],
                        "cantidad": float(
                            e["cantidad"]
                        ),
                        "destino": e["destino"],
                        "monto": float(e["monto"])
                    }
                    for e in elementos
                ]
            }
        }), 201

    except IntegrityError:
        db.session.rollback()

        current_app.logger.exception(
            "Error de integridad en devolución"
        )

        return jsonify({
            "status": "error",
            "message": (
                "La solicitud incumple una "
                "restricción de MySQL."
            )
        }), 409

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al solicitar devolución"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo registrar "
                "la solicitud de devolución."
            )
        }), 500

@devoluciones_bp.post('/<int:devolucion_id>/aprobar')
@requiere_roles('administrador')
def aprobar_devolucion(devolucion_id):
    try:
        referencia = db.session.execute(
            text('SELECT venta_id FROM devoluciones WHERE id = :id'),
            {'id': devolucion_id}
        ).mappings().first()
        if referencia is None:
            db.session.rollback()
            return jsonify({'status': 'error', 'message': 'La devolución no existe.'}), 404

        venta_id = referencia['venta_id']
        venta = db.session.execute(text('''
            SELECT id, estado FROM ventas WHERE id = :id FOR UPDATE
        '''), {'id': venta_id}).mappings().first()

        devolucion = db.session.execute(text('''
            SELECT id, venta_id, estado, monto_total
            FROM devoluciones WHERE id = :id FOR UPDATE
        '''), {'id': devolucion_id}).mappings().first()

        if devolucion is None or devolucion['venta_id'] != venta_id:
            db.session.rollback()
            return jsonify({'status': 'error', 'message': 'La devolución cambió. Vuelve a consultar.'}), 409
        if devolucion['estado'] != 'pendiente':
            db.session.rollback()
            return jsonify({'status': 'error', 'message': 'Solo se pueden aprobar solicitudes pendientes.'}), 409
        if venta is None or venta['estado'] != 'confirmada':
            db.session.rollback()
            return jsonify({'status': 'error', 'message': 'La venta no admite esta aprobación.'}), 409

        monto = Decimal(str(devolucion['monto_total']))
        if not monto.is_finite() or monto < 0:
            db.session.rollback()
            return jsonify({'status': 'error', 'message': 'El monto de devolución es inválido.'}), 409

        lineas = db.session.execute(text('''
            SELECT dd.id, dd.venta_detalle_id, dd.cantidad, dd.destino,
                   vd.producto_id, vd.cantidad AS cantidad_vendida,
                   p.nombre AS producto
            FROM devolucion_detalle dd
            INNER JOIN venta_detalle vd ON vd.id = dd.venta_detalle_id
            INNER JOIN productos p ON p.id = vd.producto_id
            WHERE dd.devolucion_id = :devolucion_id AND vd.venta_id = :venta_id
            ORDER BY dd.id
        '''), {'devolucion_id': devolucion_id, 'venta_id': venta_id}).mappings().all()

        total_lineas = db.session.execute(text('''
            SELECT COUNT(*) FROM devolucion_detalle WHERE devolucion_id = :id
        '''), {'id': devolucion_id}).scalar_one()
        if not lineas or len(lineas) != total_lineas:
            db.session.rollback()
            return jsonify({'status': 'error', 'message': 'La devolución tiene renglones inválidos.'}), 409

        cantidades_a_reingresar = {}
        for linea in lineas:
            cantidad = Decimal(str(linea['cantidad']))
            cantidad_vendida = Decimal(str(linea['cantidad_vendida']))
            if not cantidad.is_finite() or cantidad <= 0 or cantidad > cantidad_vendida:
                db.session.rollback()
                return jsonify({'status': 'error', 'message': 'Cantidad de devolución inválida.'}), 409
            if linea['destino'] not in ('inventario', 'merma'):
                db.session.rollback()
                return jsonify({'status': 'error', 'message': 'Destino inválido.'}), 409
            if linea['destino'] == 'inventario':
                pid = linea['producto_id']
                cantidades_a_reingresar[pid] = cantidades_a_reingresar.get(pid, Decimal('0')) + cantidad

        inventarios = {}
        for producto_id in sorted(cantidades_a_reingresar):
            fila = db.session.execute(text('''
                SELECT id, existencia FROM inventario_productos
                WHERE producto_id = :id FOR UPDATE
            '''), {'id': producto_id}).mappings().first()
            if fila is None:
                db.session.rollback()
                return jsonify({'status': 'error', 'message': f'No existe inventario para producto {producto_id}.'}), 409
            anterior = Decimal(str(fila['existencia']))
            if anterior + cantidades_a_reingresar[producto_id] > Decimal('99999999999.999'):
                db.session.rollback()
                return jsonify({'status': 'error', 'message': 'La devolución excede la capacidad del inventario.'}), 409
            inventarios[producto_id] = {'id': fila['id'], 'existencia': anterior}

        movimientos = []
        for linea in lineas:
            if linea['destino'] != 'inventario':
                continue
            pid = linea['producto_id']
            cantidad = Decimal(str(linea['cantidad']))
            anterior = inventarios[pid]['existencia']
            nuevo = anterior + cantidad
            db.session.execute(text('''
                UPDATE inventario_productos
                SET existencia = :nuevo, ultima_actualizacion = NOW()
                WHERE id = :id
            '''), {'nuevo': str(nuevo), 'id': inventarios[pid]['id']})
            mov = db.session.execute(text('''
                INSERT INTO movimientos_inventario (
                    tipo_articulo, producto_id, tipo_movimiento, motivo,
                    cantidad, saldo_anterior, saldo_nuevo, usuario_id,
                    referencia_tipo, referencia_id, observaciones
                ) VALUES (
                    'producto', :producto_id, 'entrada', 'Devolución aprobada',
                    :cantidad, :anterior, :nuevo, :usuario_id,
                    'devolucion', :devolucion_id, 'Producto apto para reventa'
                )
            '''), {
                'producto_id': pid, 'cantidad': str(cantidad),
                'anterior': str(anterior), 'nuevo': str(nuevo),
                'usuario_id': g.usuario_actual.id,
                'devolucion_id': devolucion_id
            })
            movimientos.append(mov.lastrowid)
            inventarios[pid]['existencia'] = nuevo

        db.session.execute(text('''
            UPDATE devoluciones
            SET estado = 'aprobada', fecha_resolucion = NOW()
            WHERE id = :id
        '''), {'id': devolucion_id})

        resolucion = db.session.execute(text('''
            INSERT INTO devolucion_resoluciones (
                devolucion_id, usuario_id, decision, observaciones
            ) VALUES (:devolucion_id, :usuario_id, 'aprobada', NULL)
        '''), {
            'devolucion_id': devolucion_id,
            'usuario_id': g.usuario_actual.id
        })

        reembolso_id = None
        if monto > 0:
            reembolso = db.session.execute(text('''
                INSERT INTO reembolsos (
                    devolucion_id, estado, monto
                ) VALUES (:devolucion_id, 'pendiente', :monto)
            '''), {'devolucion_id': devolucion_id, 'monto': str(monto)})
            reembolso_id = reembolso.lastrowid

        db.session.commit()
        return jsonify({
            'status': 'ok', 'message': 'Devolución aprobada correctamente.',
            'devolucion': {
                'id': devolucion_id, 'venta_id': venta_id,
                'estado': 'aprobada', 'monto_total': float(monto),
                'resuelto_por': g.usuario_actual.id,
                'resolucion_id': resolucion.lastrowid,
                'reembolso_id': reembolso_id,
                'estado_reembolso': 'pendiente' if reembolso_id else None,
                'reembolso_realizado': False,
                'movimientos_ids': movimientos
            }
        }), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al aprobar devolución con auditoría')
        return jsonify({'status': 'error', 'message': 'No se pudo aprobar la devolución.'}), 500


@devoluciones_bp.post('/<int:devolucion_id>/rechazar')
@requiere_roles('administrador')
def rechazar_devolucion(devolucion_id):
    try:
        referencia = db.session.execute(
            text('SELECT venta_id FROM devoluciones WHERE id = :id'),
            {'id': devolucion_id}
        ).mappings().first()
        if referencia is None:
            db.session.rollback()
            return jsonify({'status': 'error', 'message': 'La devolución no existe.'}), 404

        venta_id = referencia['venta_id']
        db.session.execute(text('''
            SELECT id FROM ventas WHERE id = :venta_id FOR UPDATE
        '''), {'venta_id': venta_id}).first()

        devolucion = db.session.execute(text('''
            SELECT id, venta_id, estado
            FROM devoluciones WHERE id = :id FOR UPDATE
        '''), {'id': devolucion_id}).mappings().first()

        if devolucion is None or devolucion['venta_id'] != venta_id:
            db.session.rollback()
            return jsonify({'status': 'error', 'message': 'La devolución cambió. Vuelve a consultar.'}), 409
        if devolucion['estado'] != 'pendiente':
            db.session.rollback()
            return jsonify({'status': 'error', 'message': 'Solo se pueden rechazar devoluciones pendientes.'}), 409

        db.session.execute(text('''
            UPDATE devoluciones
            SET estado = 'rechazada', fecha_resolucion = NOW()
            WHERE id = :id
        '''), {'id': devolucion_id})

        resolucion = db.session.execute(text('''
            INSERT INTO devolucion_resoluciones (
                devolucion_id, usuario_id, decision, observaciones
            ) VALUES (:devolucion_id, :usuario_id, 'rechazada', NULL)
        '''), {
            'devolucion_id': devolucion_id,
            'usuario_id': g.usuario_actual.id
        })

        db.session.commit()
        return jsonify({
            'status': 'ok', 'message': 'Devolución rechazada correctamente.',
            'devolucion': {
                'id': devolucion_id, 'venta_id': venta_id,
                'estado': 'rechazada', 'resuelto_por': g.usuario_actual.id,
                'resolucion_id': resolucion.lastrowid
            }
        }), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al rechazar devolución con auditoría')
        return jsonify({'status': 'error', 'message': 'No se pudo rechazar la devolución.'}), 500


@devoluciones_bp.get("/")
@requiere_roles("administrador", "cajero")
def listar_devoluciones():

    estado = request.args.get(
        "estado", default="", type=str
    ).strip().lower()

    if estado not in (
        "", "pendiente", "aprobada", "rechazada"
    ):
        return jsonify({
            "status": "error",
            "message": "Estado de devolución inválido."
        }), 400

    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "10"))

        venta_raw = request.args.get(
            "venta_id", ""
        ).strip()

        venta_id = (
            int(venta_raw) if venta_raw else None
        )

        if (
            pagina < 1
            or not 1 <= limite <= 100
            or (
                venta_id is not None
                and venta_id <= 0
            )
        ):
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Parámetros de consulta inválidos."
        }), 400

    condiciones = """
        (:estado = '' OR d.estado = :estado)
        AND (
            :venta_id IS NULL
            OR d.venta_id = :venta_id
        )
    """

    parametros = {
        "estado": estado,
        "venta_id": venta_id,
        "limite": limite,
        "offset": (pagina - 1) * limite
    }

    try:
        total = db.session.execute(
            text(f"""
                SELECT COUNT(*)
                FROM devoluciones d
                WHERE {condiciones}
            """),
            parametros
        ).scalar_one()

        filas = db.session.execute(
            text(f"""
                SELECT
                    d.id,
                    d.venta_id,
                    v.folio,
                    v.canal,
                    d.usuario_id,
                    u.nombre AS solicitante,
                    u.apellidos AS solicitante_apellidos,
                    d.motivo,
                    d.estado,
                    d.monto_total,
                    d.fecha_solicitud,
                    d.fecha_resolucion,

                    (
                        SELECT COUNT(*)
                        FROM devolucion_detalle dd
                        WHERE dd.devolucion_id = d.id
                    ) AS total_renglones

                FROM devoluciones d

                INNER JOIN ventas v
                    ON v.id = d.venta_id

                LEFT JOIN usuarios u
                    ON u.id = d.usuario_id

                WHERE {condiciones}

                ORDER BY
                    d.fecha_solicitud DESC,
                    d.id DESC

                LIMIT :limite
                OFFSET :offset
            """),
            parametros
        ).mappings().all()

        devoluciones = []

        for fila in filas:
            devoluciones.append({
                "id": fila["id"],
                "venta_id": fila["venta_id"],
                "folio": fila["folio"],
                "canal": fila["canal"],
                "usuario_id": fila["usuario_id"],
                "solicitante": fila["solicitante"],
                "solicitante_apellidos": (
                    fila["solicitante_apellidos"]
                ),
                "motivo": fila["motivo"],
                "estado": fila["estado"],
                "monto_total": float(
                    fila["monto_total"]
                ),
                "fecha_solicitud": (
                    fila["fecha_solicitud"].isoformat()
                    if fila["fecha_solicitud"]
                    else None
                ),
                "fecha_resolucion": (
                    fila["fecha_resolucion"].isoformat()
                    if fila["fecha_resolucion"]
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
            "devoluciones": devoluciones
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar devoluciones"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el historial de devoluciones."
            )
        }), 500


@devoluciones_bp.get("/<int:devolucion_id>")
@requiere_roles("administrador", "cajero")
def obtener_detalle_devolucion(devolucion_id):

    if devolucion_id <= 0:
        return jsonify({
            "status": "error",
            "message": "ID de devolución inválido."
        }), 400

    try:
        devolucion = db.session.execute(
            text("""
                SELECT
                    d.id,
                    d.venta_id,
                    d.usuario_id,
                    d.motivo,
                    d.estado,
                    d.monto_total,
                    d.fecha_solicitud,
                    d.fecha_resolucion,

                    v.folio,
                    v.canal,
                    v.estado AS estado_venta,
                    v.total AS total_venta,

                    u.nombre AS solicitante,
                    u.apellidos AS solicitante_apellidos

                FROM devoluciones d

                INNER JOIN ventas v
                    ON v.id = d.venta_id

                LEFT JOIN usuarios u
                    ON u.id = d.usuario_id

                WHERE d.id = :devolucion_id
            """),
            {"devolucion_id": devolucion_id}
        ).mappings().first()

        if devolucion is None:
            return jsonify({
                "status": "error",
                "message": "La devolución no existe."
            }), 404

        filas = db.session.execute(
            text("""
                SELECT
                    dd.id,
                    dd.venta_detalle_id,
                    dd.cantidad,
                    dd.monto,
                    dd.destino,

                    vd.producto_id,
                    vd.cantidad AS cantidad_vendida,
                    vd.precio_unitario,

                    p.clave,
                    p.nombre AS producto,
                    p.unidad

                FROM devolucion_detalle dd

                INNER JOIN venta_detalle vd
                    ON vd.id = dd.venta_detalle_id

                INNER JOIN productos p
                    ON p.id = vd.producto_id

                WHERE dd.devolucion_id = :devolucion_id
                  AND vd.venta_id = :venta_id

                ORDER BY dd.id ASC
            """),
            {
                "devolucion_id": devolucion_id,
                "venta_id": devolucion["venta_id"]
            }
        ).mappings().all()

        detalles = []

        for fila in filas:
            detalles.append({
                "id": fila["id"],
                "venta_detalle_id": (
                    fila["venta_detalle_id"]
                ),
                "producto_id": fila["producto_id"],
                "clave": fila["clave"],
                "producto": fila["producto"],
                "unidad": fila["unidad"],
                "cantidad_vendida": float(
                    fila["cantidad_vendida"]
                ),
                "cantidad": float(fila["cantidad"]),
                "precio_unitario": float(
                    fila["precio_unitario"]
                ),
                "monto": float(fila["monto"]),
                "destino": fila["destino"]
            })

        return jsonify({
            "status": "ok",
            "devolucion": {
                "id": devolucion["id"],
                "venta_id": devolucion["venta_id"],
                "folio": devolucion["folio"],
                "canal": devolucion["canal"],
                "estado_venta": (
                    devolucion["estado_venta"]
                ),
                "total_venta": float(
                    devolucion["total_venta"]
                ),
                "usuario_id": devolucion["usuario_id"],
                "solicitante": (
                    devolucion["solicitante"]
                ),
                "solicitante_apellidos": (
                    devolucion["solicitante_apellidos"]
                ),
                "motivo": devolucion["motivo"],
                "estado": devolucion["estado"],
                "monto_total": float(
                    devolucion["monto_total"]
                ),
                "fecha_solicitud": (
                    devolucion["fecha_solicitud"].isoformat()
                    if devolucion["fecha_solicitud"]
                    else None
                ),
                "fecha_resolucion": (
                    devolucion["fecha_resolucion"].isoformat()
                    if devolucion["fecha_resolucion"]
                    else None
                ),
                "moneda": "MXN",
                "total_renglones": len(detalles),
                "detalles": detalles,
                "reembolso_verificado": False
            }
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar detalle de devolución"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el detalle de la devolución."
            )
        }), 500
