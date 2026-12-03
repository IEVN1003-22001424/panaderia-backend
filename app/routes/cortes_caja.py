
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, jsonify, request, current_app, g
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.utils.permisos import requiere_roles


cortes_caja_bp = Blueprint(
    "cortes_caja",
    __name__,
    url_prefix="/api/cortes-caja"
)

CENTAVOS = Decimal("0.01")
MAX_IMPORTE = Decimal("999999999999.99")


def dinero(valor):
    return Decimal(str(valor or 0)).quantize(
        CENTAVOS,
        rounding=ROUND_HALF_UP
    )


@cortes_caja_bp.post("/cerrar")
@requiere_roles("administrador")
def cerrar_caja():

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Debes enviar un objeto JSON."
        }), 400

    fecha_texto = datos.get("fecha")
    efectivo_texto = datos.get("efectivo_contado")
    observaciones = datos.get("observaciones", "")

    if not isinstance(fecha_texto, str):
        return jsonify({
            "status": "error",
            "message": "Debes indicar una fecha válida."
        }), 400

    try:
        fecha = date.fromisoformat(fecha_texto)

        if fecha.isoformat() != fecha_texto:
            raise ValueError()

        if fecha > date.today():
            return jsonify({
                "status": "error",
                "message": "No se permiten cierres futuros."
            }), 400

    except ValueError:
        return jsonify({
            "status": "error",
            "message": "Usa fecha con formato AAAA-MM-DD."
        }), 400

    if (
        isinstance(efectivo_texto, bool)
        or not isinstance(
            efectivo_texto, (int, float, str)
        )
        or (
            isinstance(efectivo_texto, str)
            and not efectivo_texto.strip()
        )
    ):
        return jsonify({
            "status": "error",
            "message": "Indica el efectivo contado."
        }), 400

    try:
        efectivo_contado = Decimal(
            str(efectivo_texto)
        )

        if (
            not efectivo_contado.is_finite()
            or efectivo_contado < 0
            or efectivo_contado > MAX_IMPORTE
            or efectivo_contado != efectivo_contado.quantize(
                CENTAVOS
            )
        ):
            raise ValueError()

    except (InvalidOperation, ValueError):
        return jsonify({
            "status": "error",
            "message": (
                "El efectivo contado debe ser "
                "un importe válido, no negativo "
                "y con máximo dos decimales."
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

    inicio = datetime.combine(fecha, time.min)
    fin = inicio + timedelta(days=1)

    parametros = {
        "inicio": inicio,
        "fin": fin
    }

    try:
        # Esta consulta no depende del formulario:
        # calcula los ingresos desde los pagos reales.
        ingresos = db.session.execute(
            text("""
                SELECT
                    COALESCE(SUM(
                        CASE
                            WHEN p.metodo = 'efectivo'
                            THEN p.monto ELSE 0
                        END
                    ), 0) AS efectivo,

                    COALESCE(SUM(
                        CASE
                            WHEN p.metodo = 'tarjeta'
                            THEN p.monto ELSE 0
                        END
                    ), 0) AS tarjeta,

                    COALESCE(SUM(
                        CASE
                            WHEN p.metodo = 'transferencia'
                            THEN p.monto ELSE 0
                        END
                    ), 0) AS transferencia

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

        # Solo egresos realmente registrados
        # como entregados en efectivo.
        egresos = db.session.execute(
            text("""
                SELECT
                    COALESCE(SUM(r.monto), 0)
                        AS reembolsos_efectivo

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

        total_efectivo = dinero(
            ingresos["efectivo"]
        )

        total_tarjeta = dinero(
            ingresos["tarjeta"]
        )

        total_transferencia = dinero(
            ingresos["transferencia"]
        )

        total_devoluciones = dinero(
            egresos["reembolsos_efectivo"]
        )

        total_ventas = (
            total_efectivo
            + total_tarjeta
            + total_transferencia
        )

        efectivo_esperado = (
            total_efectivo
            - total_devoluciones
        )

        diferencia = (
            efectivo_contado
            - efectivo_esperado
        )

        importes = (
            total_efectivo,
            total_tarjeta,
            total_transferencia,
            total_devoluciones,
            total_ventas,
            efectivo_esperado,
            diferencia
        )

        if any(
            abs(importe) > MAX_IMPORTE
            for importe in importes
        ):
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "Un importe excede la capacidad "
                    "de las columnas de caja."
                )
            }), 409

        # Se requiere UNIQUE(fecha_corte)
        # en MySQL para evitar cierres duplicados.
        resultado = db.session.execute(
            text("""
                INSERT INTO cortes_caja (
                    fecha_corte,
                    total_ventas,
                    total_devoluciones,
                    total_efectivo,
                    total_tarjeta,
                    total_transferencia,
                    efectivo_esperado,
                    efectivo_contado,
                    diferencia_efectivo,
                    usuario_cierre_id,
                    observaciones
                )
                VALUES (
                    :fecha_corte,
                    :total_ventas,
                    :total_devoluciones,
                    :total_efectivo,
                    :total_tarjeta,
                    :total_transferencia,
                    :efectivo_esperado,
                    :efectivo_contado,
                    :diferencia_efectivo,
                    :usuario_cierre_id,
                    :observaciones
                )
            """),
            {
                "fecha_corte": fecha,
                "total_ventas": str(total_ventas),
                "total_devoluciones":
                    str(total_devoluciones),
                "total_efectivo": str(total_efectivo),
                "total_tarjeta": str(total_tarjeta),
                "total_transferencia":
                    str(total_transferencia),
                "efectivo_esperado":
                    str(efectivo_esperado),
                "efectivo_contado":
                    str(efectivo_contado),
                "diferencia_efectivo":
                    str(diferencia),
                "usuario_cierre_id":
                    g.usuario_actual.id,
                "observaciones":
                    observaciones or None
            }
        )

        corte_id = resultado.lastrowid

        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": (
                "Corte de caja registrado correctamente."
            ),
            "corte": {
                "id": corte_id,
                "fecha_corte": fecha.isoformat(),
                "moneda": "MXN",
                "total_ventas": float(total_ventas),
                "total_devoluciones": float(
                    total_devoluciones
                ),
                "total_efectivo": float(
                    total_efectivo
                ),
                "total_tarjeta": float(
                    total_tarjeta
                ),
                "total_transferencia": float(
                    total_transferencia
                ),
                "efectivo_esperado": float(
                    efectivo_esperado
                ),
                "efectivo_contado": float(
                    efectivo_contado
                ),
                "diferencia_efectivo": float(
                    diferencia
                ),
                "usuario_cierre_id":
                    g.usuario_actual.id,
                "observaciones": observaciones
            }
        }), 201

    except IntegrityError:
        db.session.rollback()

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo registrar el cierre. "
                "La fecha podría estar cerrada "
                "o existe un conflicto de integridad."
            )
        }), 409

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al cerrar caja"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo registrar "
                "el corte de caja."
            )
        }), 500


@cortes_caja_bp.get("/")
@requiere_roles("administrador")
def listar_cortes_caja():

    fecha_texto = request.args.get(
        "fecha", "", type=str
    ).strip()

    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "10"))

        if pagina < 1 or not 1 <= limite <= 100:
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Paginación inválida."
        }), 400

    if fecha_texto:
        try:
            fecha = date.fromisoformat(fecha_texto)

            if fecha.isoformat() != fecha_texto:
                raise ValueError()

        except ValueError:
            return jsonify({
                "status": "error",
                "message": "Fecha inválida. Usa AAAA-MM-DD."
            }), 400
    else:
        fecha = None

    parametros = {
        "fecha": fecha,
        "limite": limite,
        "offset": (pagina - 1) * limite
    }

    try:
        total = db.session.execute(
            text("""
                SELECT COUNT(*)
                FROM cortes_caja
                WHERE (
                    :fecha IS NULL
                    OR fecha_corte = :fecha
                )
            """),
            parametros
        ).scalar_one()

        filas = db.session.execute(
            text("""
                SELECT
                    c.id,
                    c.fecha_corte,
                    c.total_ventas,
                    c.total_devoluciones,
                    c.total_efectivo,
                    c.total_tarjeta,
                    c.total_transferencia,
                    c.efectivo_esperado,
                    c.efectivo_contado,
                    c.diferencia_efectivo,
                    c.usuario_cierre_id,
                    c.observaciones,
                    c.fecha_registro,
                    u.nombre AS responsable,
                    u.apellidos AS responsable_apellidos

                FROM cortes_caja c

                LEFT JOIN usuarios u
                    ON u.id = c.usuario_cierre_id

                WHERE (
                    :fecha IS NULL
                    OR c.fecha_corte = :fecha
                )

                ORDER BY c.fecha_corte DESC, c.id DESC

                LIMIT :limite OFFSET :offset
            """),
            parametros
        ).mappings().all()

        cortes = []

        for fila in filas:
            cortes.append({
                "id": fila["id"],
                "fecha_corte": (
                    fila["fecha_corte"].isoformat()
                    if fila["fecha_corte"] else None
                ),
                "total_ventas": float(
                    fila["total_ventas"] or 0
                ),
                "total_devoluciones": float(
                    fila["total_devoluciones"] or 0
                ),
                "total_efectivo": float(
                    fila["total_efectivo"] or 0
                ),
                "total_tarjeta": float(
                    fila["total_tarjeta"] or 0
                ),
                "total_transferencia": float(
                    fila["total_transferencia"] or 0
                ),
                "efectivo_esperado": (
                    float(fila["efectivo_esperado"])
                    if fila["efectivo_esperado"] is not None
                    else None
                ),
                "efectivo_contado": (
                    float(fila["efectivo_contado"])
                    if fila["efectivo_contado"] is not None
                    else None
                ),
                "diferencia_efectivo": (
                    float(fila["diferencia_efectivo"])
                    if fila["diferencia_efectivo"] is not None
                    else None
                ),
                "usuario_cierre_id": (
                    fila["usuario_cierre_id"]
                ),
                "responsable": fila["responsable"],
                "responsable_apellidos": (
                    fila["responsable_apellidos"]
                ),
                "observaciones": fila["observaciones"],
                "fecha_registro": (
                    fila["fecha_registro"].isoformat()
                    if fila["fecha_registro"] else None
                )
            })

        return jsonify({
            "status": "ok",
            "pagina": pagina,
            "limite": limite,
            "total": int(total),
            "total_paginas": (
                int(total) + limite - 1
            ) // limite,
            "moneda": "MXN",
            "cortes": cortes
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al listar cortes de caja"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el historial de cortes."
            )
        }), 500


@cortes_caja_bp.get("/<int:corte_id>")
@requiere_roles("administrador")
def obtener_detalle_corte(corte_id):

    if corte_id <= 0:
        return jsonify({
            "status": "error",
            "message": "ID de corte inválido."
        }), 400

    try:
        fila = db.session.execute(
            text("""
                SELECT
                    c.id,
                    c.fecha_corte,
                    c.total_ventas,
                    c.total_devoluciones,
                    c.total_efectivo,
                    c.total_tarjeta,
                    c.total_transferencia,
                    c.efectivo_esperado,
                    c.efectivo_contado,
                    c.diferencia_efectivo,
                    c.usuario_cierre_id,
                    c.observaciones,
                    c.fecha_registro,
                    u.nombre AS responsable,
                    u.apellidos AS responsable_apellidos

                FROM cortes_caja c

                LEFT JOIN usuarios u
                    ON u.id = c.usuario_cierre_id

                WHERE c.id = :corte_id
            """),
            {"corte_id": corte_id}
        ).mappings().first()

        if fila is None:
            return jsonify({
                "status": "error",
                "message": "El corte no existe."
            }), 404

        def importe(nombre):
            valor = fila[nombre]
            return float(valor) if valor is not None else None

        return jsonify({
            "status": "ok",
            "corte": {
                "id": fila["id"],
                "fecha_corte": (
                    fila["fecha_corte"].isoformat()
                    if fila["fecha_corte"] else None
                ),
                "moneda": "MXN",
                "total_ventas": importe("total_ventas"),
                "total_devoluciones": importe(
                    "total_devoluciones"
                ),
                "total_efectivo": importe(
                    "total_efectivo"
                ),
                "total_tarjeta": importe(
                    "total_tarjeta"
                ),
                "total_transferencia": importe(
                    "total_transferencia"
                ),
                "efectivo_esperado": importe(
                    "efectivo_esperado"
                ),
                "efectivo_contado": importe(
                    "efectivo_contado"
                ),
                "diferencia_efectivo": importe(
                    "diferencia_efectivo"
                ),
                "usuario_cierre_id": (
                    fila["usuario_cierre_id"]
                ),
                "responsable": fila["responsable"],
                "responsable_apellidos": (
                    fila["responsable_apellidos"]
                ),
                "observaciones": fila["observaciones"],
                "fecha_registro": (
                    fila["fecha_registro"].isoformat()
                    if fila["fecha_registro"] else None
                )
            }
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar detalle de corte"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar "
                "el detalle del corte."
            )
        }), 500
