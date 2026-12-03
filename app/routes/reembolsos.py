
from decimal import Decimal

from flask import (
    Blueprint,
    jsonify,
    request,
    current_app,
    g
)
from sqlalchemy import text

from app.extensions import db
from datetime import date, datetime, time, timedelta
from app.utils.permisos import requiere_roles


reembolsos_bp = Blueprint(
    "reembolsos",
    __name__,
    url_prefix="/api/reembolsos"
)


@reembolsos_bp.post("/<int:reembolso_id>/entregar")
@requiere_roles("administrador")
def confirmar_entrega_reembolso(reembolso_id):

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Debes enviar un JSON válido."
        }), 400

    # Esta operación registra una entrega
    # que el administrador afirma haber realizado.
    if datos.get("confirmar_entrega") is not True:
        return jsonify({
            "status": "error",
            "message": (
                "Debes confirmar expresamente "
                "que el reembolso fue entregado."
            )
        }), 400

    metodo = datos.get("metodo")

    # Primera etapa: solo reembolsos
    # realizados en efectivo.
    if metodo != "efectivo":
        return jsonify({
            "status": "error",
            "message": (
                "Por ahora solo se admite "
                "el método efectivo."
            )
        }), 400

    referencia = datos.get("referencia")
    observaciones = datos.get("observaciones", "")

    if referencia is None:
        referencia = ""

    if (
        not isinstance(referencia, str)
        or len(referencia.strip()) > 150
    ):
        return jsonify({
            "status": "error",
            "message": "Referencia inválida."
        }), 400

    referencia = referencia.strip()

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
        # Bloquear el reembolso para impedir
        # dos confirmaciones simultáneas.
        reembolso = db.session.execute(
            text("""
                SELECT
                    id,
                    devolucion_id,
                    estado,
                    monto,
                    metodo,
                    fecha_entrega

                FROM reembolsos

                WHERE id = :reembolso_id

                FOR UPDATE
            """),
            {
                "reembolso_id": reembolso_id
            }
        ).mappings().first()

        if reembolso is None:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "El reembolso no existe."
            }), 404

        if reembolso["estado"] != "pendiente":
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "Solo se pueden confirmar "
                    "reembolsos pendientes."
                )
            }), 409

        if reembolso["fecha_entrega"] is not None:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "Este reembolso ya tiene "
                    "una fecha de entrega."
                )
            }), 409

        # Confirmar que la devolución siga
        # aprobada y que los importes coincidan.
        devolucion = db.session.execute(
            text("""
                SELECT
                    id,
                    venta_id,
                    estado,
                    monto_total

                FROM devoluciones

                WHERE id = :devolucion_id

                FOR UPDATE
            """),
            {
                "devolucion_id":
                    reembolso["devolucion_id"]
            }
        ).mappings().first()

        if (
            devolucion is None
            or devolucion["estado"] != "aprobada"
        ):
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "La devolución no está aprobada."
                )
            }), 409

        monto = Decimal(
            str(reembolso["monto"])
        )

        monto_devolucion = Decimal(
            str(devolucion["monto_total"])
        )

        if (
            not monto.is_finite()
            or monto <= 0
            or monto != monto_devolucion
        ):
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "El importe del reembolso "
                    "no coincide con la devolución."
                )
            }), 409

        resultado = db.session.execute(
            text("""
                UPDATE reembolsos

                SET
                    estado = 'entregado',
                    metodo = :metodo,
                    usuario_id = :usuario_id,
                    referencia = :referencia,
                    observaciones = :observaciones,
                    fecha_entrega = NOW()

                WHERE id = :reembolso_id
                  AND estado = 'pendiente'
                  AND fecha_entrega IS NULL
            """),
            {
                "metodo": metodo,
                "usuario_id": g.usuario_actual.id,
                "referencia": referencia or None,
                "observaciones":
                    observaciones or None,
                "reembolso_id": reembolso_id
            }
        )

        if resultado.rowcount != 1:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "No fue posible confirmar "
                    "el reembolso pendiente."
                )
            }), 409

        # La venta y el pago originales
        # permanecen intactos.
        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": (
                "Entrega del reembolso "
                "registrada correctamente."
            ),
            "reembolso": {
                "id": reembolso_id,
                "devolucion_id":
                    devolucion["id"],
                "venta_id":
                    devolucion["venta_id"],
                "estado": "entregado",
                "metodo": metodo,
                "monto": float(monto),
                "moneda": "MXN",
                "usuario_id":
                    g.usuario_actual.id,
                "referencia":
                    referencia or None
            }
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al confirmar entrega de reembolso"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo registrar "
                "la entrega del reembolso."
            )
        }), 500


@reembolsos_bp.get("/")
@requiere_roles("administrador")
def listar_reembolsos():

    estado = request.args.get(
        "estado", default="", type=str
    ).strip().lower()

    if estado not in (
        "", "pendiente", "entregado", "cancelado"
    ):
        return jsonify({
            "status": "error",
            "message": "Estado de reembolso no válido."
        }), 400

    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "10"))

        devolucion_raw = request.args.get(
            "devolucion_id", ""
        ).strip()

        devolucion_id = (
            int(devolucion_raw)
            if devolucion_raw else None
        )

        if (
            pagina < 1
            or not 1 <= limite <= 100
            or (
                devolucion_id is not None
                and devolucion_id <= 0
            )
        ):
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Parámetros de consulta inválidos."
        }), 400

    condiciones = """
        (:estado = '' OR r.estado = :estado)
        AND (
            :devolucion_id IS NULL
            OR r.devolucion_id = :devolucion_id
        )
    """

    parametros = {
        "estado": estado,
        "devolucion_id": devolucion_id,
        "limite": limite,
        "offset": (pagina - 1) * limite
    }

    try:
        total = db.session.execute(
            text(f"""
                SELECT COUNT(*)
                FROM reembolsos r
                WHERE {condiciones}
            """),
            parametros
        ).scalar_one()

        filas = db.session.execute(
            text(f"""
                SELECT
                    r.id,
                    r.devolucion_id,
                    d.venta_id,
                    v.folio,
                    d.estado AS estado_devolucion,

                    r.usuario_id,
                    u.nombre AS responsable,
                    u.apellidos AS responsable_apellidos,

                    r.metodo,
                    r.estado,
                    r.monto,
                    r.referencia,
                    r.observaciones,
                    r.fecha_registro,
                    r.fecha_entrega

                FROM reembolsos r

                INNER JOIN devoluciones d
                    ON d.id = r.devolucion_id

                INNER JOIN ventas v
                    ON v.id = d.venta_id

                LEFT JOIN usuarios u
                    ON u.id = r.usuario_id

                WHERE {condiciones}

                ORDER BY
                    r.fecha_registro DESC,
                    r.id DESC

                LIMIT :limite
                OFFSET :offset
            """),
            parametros
        ).mappings().all()

        reembolsos = []

        for fila in filas:
            reembolsos.append({
                "id": fila["id"],
                "devolucion_id": fila["devolucion_id"],
                "venta_id": fila["venta_id"],
                "folio": fila["folio"],
                "estado_devolucion": (
                    fila["estado_devolucion"]
                ),
                "usuario_id": fila["usuario_id"],
                "responsable": fila["responsable"],
                "responsable_apellidos": (
                    fila["responsable_apellidos"]
                ),
                "metodo": fila["metodo"],
                "estado": fila["estado"],
                "monto": float(fila["monto"]),
                "referencia": fila["referencia"],
                "observaciones": fila["observaciones"],
                "fecha_registro": (
                    fila["fecha_registro"].isoformat()
                    if fila["fecha_registro"]
                    else None
                ),
                "fecha_entrega": (
                    fila["fecha_entrega"].isoformat()
                    if fila["fecha_entrega"]
                    else None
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
            "reembolsos": reembolsos
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar historial de reembolsos"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el historial de reembolsos."
            )
        }), 500


@reembolsos_bp.get("/<int:reembolso_id>")
@requiere_roles("administrador")
def obtener_detalle_reembolso(reembolso_id):

    if reembolso_id <= 0:
        return jsonify({
            "status": "error",
            "message": "ID de reembolso inválido."
        }), 400

    try:
        fila = db.session.execute(
            text("""
                SELECT
                    r.id,
                    r.devolucion_id,
                    r.usuario_id,
                    r.metodo,
                    r.estado,
                    r.monto,
                    r.referencia,
                    r.observaciones,
                    r.fecha_registro,
                    r.fecha_entrega,

                    d.venta_id,
                    d.estado AS estado_devolucion,
                    d.motivo AS motivo_devolucion,
                    d.monto_total AS monto_devolucion,
                    d.fecha_solicitud,

                    v.folio,
                    v.canal,
                    v.total AS total_venta,

                    u.nombre AS responsable,
                    u.apellidos AS responsable_apellidos

                FROM reembolsos r

                INNER JOIN devoluciones d
                    ON d.id = r.devolucion_id

                INNER JOIN ventas v
                    ON v.id = d.venta_id

                LEFT JOIN usuarios u
                    ON u.id = r.usuario_id

                WHERE r.id = :reembolso_id
            """),
            {"reembolso_id": reembolso_id}
        ).mappings().first()

        if fila is None:
            return jsonify({
                "status": "error",
                "message": "El reembolso no existe."
            }), 404

        return jsonify({
            "status": "ok",
            "reembolso": {
                "id": fila["id"],
                "devolucion_id": fila["devolucion_id"],
                "venta_id": fila["venta_id"],
                "folio": fila["folio"],
                "canal": fila["canal"],
                "total_venta": float(
                    fila["total_venta"]
                ),
                "estado_devolucion": (
                    fila["estado_devolucion"]
                ),
                "motivo_devolucion": (
                    fila["motivo_devolucion"]
                ),
                "monto_devolucion": float(
                    fila["monto_devolucion"]
                ),
                "fecha_solicitud": (
                    fila["fecha_solicitud"].isoformat()
                    if fila["fecha_solicitud"]
                    else None
                ),
                "usuario_id": fila["usuario_id"],
                "responsable": fila["responsable"],
                "responsable_apellidos": (
                    fila["responsable_apellidos"]
                ),
                "metodo": fila["metodo"],
                "estado": fila["estado"],
                "monto": float(fila["monto"]),
                "moneda": "MXN",
                "referencia": fila["referencia"],
                "observaciones": fila["observaciones"],
                "fecha_registro": (
                    fila["fecha_registro"].isoformat()
                    if fila["fecha_registro"]
                    else None
                ),
                "fecha_entrega": (
                    fila["fecha_entrega"].isoformat()
                    if fila["fecha_entrega"]
                    else None
                )
            }
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar detalle de reembolso"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el detalle del reembolso."
            )
        }), 500


@reembolsos_bp.get("/resumen-caja")
@requiere_roles("administrador")
def obtener_resumen_caja():

    fecha_texto = request.args.get(
        "fecha", default="", type=str
    ).strip()

    try:
        if fecha_texto:
            fecha = date.fromisoformat(fecha_texto)

            if fecha.isoformat() != fecha_texto:
                raise ValueError()
        else:
            fecha = date.today()

    except ValueError:
        return jsonify({
            "status": "error",
            "message": (
                "La fecha debe tener el formato "
                "AAAA-MM-DD."
            )
        }), 400

    inicio = datetime.combine(fecha, time.min)
    fin = datetime.combine(
        fecha + timedelta(days=1),
        time.min
    )

    parametros = {
        "inicio": inicio,
        "fin": fin
    }

    try:
        # Ingresos por pagos realmente aprobados.
        # Se agrupan por método de pago.
        ventas = db.session.execute(
            text("""
                SELECT
                    COALESCE(SUM(
                        CASE
                            WHEN p.metodo = 'efectivo'
                            THEN p.monto
                            ELSE 0
                        END
                    ), 0) AS efectivo,

                    COALESCE(SUM(
                        CASE
                            WHEN p.metodo = 'tarjeta'
                            THEN p.monto
                            ELSE 0
                        END
                    ), 0) AS tarjeta,

                    COALESCE(SUM(
                        CASE
                            WHEN p.metodo = 'transferencia'
                            THEN p.monto
                            ELSE 0
                        END
                    ), 0) AS transferencia,

                    COUNT(*) AS total_pagos

                FROM pagos p

                INNER JOIN ventas v
                    ON v.id = p.venta_id

                WHERE p.estado = 'aprobado'
                  AND v.estado = 'confirmada'
                  AND p.fecha_pago >= :inicio
                  AND p.fecha_pago < :fin
            """),
            parametros
        ).mappings().one()

        # Egresos: únicamente dinero entregado
        # mediante reembolsos en efectivo.
        reembolsos = db.session.execute(
            text("""
                SELECT
                    COALESCE(
                        SUM(r.monto), 0
                    ) AS total_efectivo,

                    COUNT(*) AS total_operaciones

                FROM reembolsos r

                INNER JOIN devoluciones d
                    ON d.id = r.devolucion_id

                WHERE r.estado = 'entregado'
                  AND r.metodo = 'efectivo'
                  AND d.estado = 'aprobada'
                  AND r.fecha_entrega >= :inicio
                  AND r.fecha_entrega < :fin
            """),
            parametros
        ).mappings().one()

        from decimal import Decimal

        def decimal(valor):
            return Decimal(str(valor or 0))

        ventas_efectivo = decimal(
            ventas["efectivo"]
        )

        ventas_tarjeta = decimal(
            ventas["tarjeta"]
        )

        ventas_transferencia = decimal(
            ventas["transferencia"]
        )

        reembolsos_efectivo = decimal(
            reembolsos["total_efectivo"]
        )

        total_ingresos = (
            ventas_efectivo
            + ventas_tarjeta
            + ventas_transferencia
        )

        neto_efectivo = (
            ventas_efectivo
            - reembolsos_efectivo
        )

        return jsonify({
            "status": "ok",
            "fecha": fecha.isoformat(),
            "moneda": "MXN",

            "ingresos": {
                "efectivo": float(ventas_efectivo),
                "tarjeta": float(ventas_tarjeta),
                "transferencia": float(
                    ventas_transferencia
                ),
                "total": float(total_ingresos),
                "numero_pagos": int(
                    ventas["total_pagos"]
                )
            },

            "egresos": {
                "reembolsos_efectivo": float(
                    reembolsos_efectivo
                ),
                "numero_reembolsos": int(
                    reembolsos["total_operaciones"]
                )
            },

            "resultado": {
                "movimiento_neto_efectivo": float(
                    neto_efectivo
                )
            }
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al calcular resumen de caja"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo calcular "
                "el resumen de caja."
            )
        }), 500
