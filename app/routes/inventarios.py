from flask import Blueprint, jsonify, current_app
from sqlalchemy.orm import joinedload

from app.models import InventarioProducto, Producto

from sqlalchemy import text
from app.extensions import db

from app.utils.permisos import requiere_roles

from decimal import Decimal, InvalidOperation

from flask import request, jsonify, current_app, g

from decimal import Decimal, ROUND_HALF_UP


inventarios_bp = Blueprint(
    "inventarios",
    __name__,
    url_prefix="/api/inventarios"
)


@inventarios_bp.get("/productos")
def obtener_inventario_productos():

    try:
        inventarios = (
            InventarioProducto.query
            .join(InventarioProducto.producto)
            .options(joinedload(InventarioProducto.producto))
            .filter(Producto.activo.is_(True))
            .order_by(Producto.clave)
            .all()
        )

        return jsonify({
            "status": "ok",
            "total": len(inventarios),
            "inventarios": [
                inventario.to_dict()
                for inventario in inventarios
            ]
        }), 200

    except Exception:
        current_app.logger.exception(
            "Error al consultar inventario de productos"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar el inventario"
        }), 500


from sqlalchemy import text
from app.extensions import db


@inventarios_bp.get("/insumos")
def obtener_inventario_insumos():

    try:
        resultado = db.session.execute(
            text("""
                SELECT
                    i.id AS insumo_id,
                    i.nombre,
                    u.abreviatura AS unidad,
                    COALESCE(inv.existencia, 0) AS existencia,
                    COALESCE(inv.reservado, 0) AS reservado,
                    (
                        COALESCE(inv.existencia, 0)
                        - COALESCE(inv.reservado, 0)
                    ) AS disponible
                FROM insumos i

                INNER JOIN unidades_medida u
                    ON u.id = i.unidad_id

                LEFT JOIN inventario_insumos inv
                    ON inv.insumo_id = i.id

                WHERE i.activo = TRUE

                ORDER BY i.nombre
            """)
        ).mappings().all()

        inventarios = []

        for fila in resultado:
            inventarios.append({
                "insumo_id": fila["insumo_id"],
                "nombre": fila["nombre"],
                "unidad": fila["unidad"],
                "existencia": float(fila["existencia"]),
                "reservado": float(fila["reservado"]),
                "disponible": float(fila["disponible"])
            })

        return jsonify({
            "status": "ok",
            "total": len(inventarios),
            "inventarios": inventarios
        }), 200

    except Exception:
        current_app.logger.exception(
            "Error al consultar inventario de insumos"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar el inventario de insumos"
        }), 500


@inventarios_bp.get("/insumos/catalogo")
@requiere_roles(
    "administrador",
    "almacen",
    "produccion"
)
def catalogo_materias_primas():

    try:
        filas = db.session.execute(
            text("""
                SELECT
                    i.id,
                    i.nombre,

                    u.id AS unidad_id,
                    u.nombre AS unidad_nombre,
                    u.abreviatura AS unidad,

                    i.costo_referencia,
                    i.activo,

                    COALESCE(
                        inv.existencia, 0
                    ) AS existencia,

                    COALESCE(
                        inv.reservado, 0
                    ) AS reservado,

                    (
                        COALESCE(inv.existencia, 0)
                        -
                        COALESCE(inv.reservado, 0)
                    ) AS disponible

                FROM insumos i

                INNER JOIN unidades_medida u
                    ON u.id = i.unidad_id

                LEFT JOIN inventario_insumos inv
                    ON inv.insumo_id = i.id

                ORDER BY i.nombre ASC
            """)
        ).mappings().all()

        materias_primas = []

        for fila in filas:

            materias_primas.append({
                "id": fila["id"],
                "nombre": fila["nombre"],
                "unidad_id": fila["unidad_id"],
                "unidad_nombre": fila["unidad_nombre"],
                "unidad": fila["unidad"],

                "costo_referencia": float(
                    fila["costo_referencia"] or 0
                ),

                "activo": bool(fila["activo"]),

                "existencia": float(
                    fila["existencia"]
                ),

                "reservado": float(
                    fila["reservado"]
                ),

                "disponible": float(
                    fila["disponible"]
                )
            })

        total_activos = sum(
            1 for item in materias_primas
            if item["activo"]
        )

        total_sin_existencia = sum(
            1 for item in materias_primas
            if item["activo"]
            and item["disponible"] <= 0
        )

        return jsonify({
            "status": "ok",
            "total": len(materias_primas),
            "total_activos": total_activos,
            "total_sin_existencia": total_sin_existencia,
            "materias_primas": materias_primas
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar catálogo de materias primas"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar el catálogo."
        }), 500


@inventarios_bp.post("/insumos/entradas")
@requiere_roles("administrador", "almacen")
def registrar_entrada_insumo():

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Se requiere un JSON válido."
        }), 400

    insumo_id = datos.get("insumo_id")
    cantidad_original = datos.get("cantidad")
    observaciones = datos.get("observaciones", "")

    # 1. Validar el identificador del ingrediente.
    if type(insumo_id) is not int or insumo_id <= 0:
        return jsonify({
            "status": "error",
            "message": "Selecciona un insumo válido."
        }), 400

    # Aceptamos números decimales como texto
    # para evitar errores de precisión.
    if (
        isinstance(cantidad_original, bool)
        or not isinstance(
            cantidad_original,
            (str, int, float)
        )
    ):
        return jsonify({
            "status": "error",
            "message": "La cantidad no es válida."
        }), 400

    try:
        cantidad = Decimal(str(cantidad_original))
    except (InvalidOperation, ValueError):
        return jsonify({
            "status": "error",
            "message": "La cantidad debe ser numérica."
        }), 400

    # Inventario de insumos: precisión de 4 decimales.
    if (
        not cantidad.is_finite()
        or cantidad <= 0
        or cantidad > Decimal("1000000")
        or cantidad.as_tuple().exponent < -4
    ):
        return jsonify({
            "status": "error",
            "message": (
                "La cantidad debe ser positiva, "
                "máximo 1000000 y con hasta "
                "4 decimales."
            )
        }), 400

    if observaciones is None:
        observaciones = ""

    if not isinstance(observaciones, str):
        return jsonify({
            "status": "error",
            "message": "Las observaciones deben ser texto."
        }), 400

    observaciones = observaciones.strip()

    if len(observaciones) > 500:
        return jsonify({
            "status": "error",
            "message": (
                "Las observaciones no pueden "
                "superar 500 caracteres."
            )
        }), 400

    try:
        # 2. Bloquear el inventario.
        # FOR UPDATE evita que dos operaciones
        # alteren simultáneamente el mismo saldo.
        fila = db.session.execute(
            text("""
                SELECT
                    i.id AS insumo_id,
                    i.nombre,
                    i.activo,
                    u.abreviatura AS unidad,
                    inv.id AS inventario_id,
                    inv.existencia,
                    inv.reservado
                FROM insumos i
                INNER JOIN unidades_medida u
                    ON u.id = i.unidad_id
                INNER JOIN inventario_insumos inv
                    ON inv.insumo_id = i.id
                WHERE i.id = :insumo_id
                FOR UPDATE
            """),
            {"insumo_id": insumo_id}
        ).mappings().first()

        if fila is None:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "El insumo no existe o no tiene "
                    "un registro de inventario."
                )
            }), 404

        if not fila["activo"]:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "No se pueden registrar entradas "
                    "de un insumo inactivo."
                )
            }), 409

        anterior = Decimal(str(fila["existencia"]))
        nuevo = anterior + cantidad

        # DECIMAL(14,4): máximo 9999999999.9999
        if nuevo > Decimal("9999999999.9999"):
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "El nuevo saldo excede el máximo permitido."
            }), 409

        # 3. Actualizar existencia.
        db.session.execute(
            text("""
                UPDATE inventario_insumos
                SET
                    existencia = :nuevo,
                    ultima_actualizacion = NOW()
                WHERE id = :inventario_id
            """),
            {
                "nuevo": nuevo,
                "inventario_id": fila["inventario_id"]
            }
        )

        # 4. Registrar movimiento auditable.
        resultado = db.session.execute(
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
                    observaciones
                )
                VALUES (
                    'insumo',
                    :insumo_id,
                    'entrada',
                    'Entrada manual de materia prima',
                    :cantidad,
                    :anterior,
                    :nuevo,
                    :usuario_id,
                    'entrada_manual_insumo',
                    :observaciones
                )
            """),
            {
                "insumo_id": insumo_id,
                "cantidad": cantidad,
                "anterior": anterior,
                "nuevo": nuevo,
                "usuario_id": g.usuario_actual.id,
                "observaciones": observaciones
            }
        )

        movimiento_id = resultado.lastrowid

        # 5. Confirmar ambos cambios juntos.
        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": "Entrada registrada correctamente.",
            "movimiento": {
                "id": movimiento_id,
                "insumo_id": insumo_id,
                "insumo": fila["nombre"],
                "unidad": fila["unidad"],
                "cantidad": float(cantidad),
                "saldo_anterior": float(anterior),
                "saldo_nuevo": float(nuevo),
                "usuario_id": g.usuario_actual.id
            }
        }), 201

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al registrar entrada de insumo"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo registrar la entrada."
        }), 500


@inventarios_bp.get("/insumos/movimientos")
@requiere_roles("administrador", "almacen", "produccion")
def listar_movimientos_insumos():

    tipo = request.args.get(
        "tipo", default="", type=str
    ).strip().lower()

    if tipo not in ("", "entrada", "salida", "ajuste"):
        return jsonify({
            "status": "error",
            "message": "Tipo de movimiento no válido."
        }), 400

    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "10"))
        insumo_id = request.args.get("insumo_id", "").strip()

        if insumo_id:
            insumo_id = int(insumo_id)

            if insumo_id <= 0:
                raise ValueError()
        else:
            insumo_id = None

    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Parámetros numéricos no válidos."
        }), 400

    if pagina < 1 or not 1 <= limite <= 100:
        return jsonify({
            "status": "error",
            "message": "Página o límite fuera de rango."
        }), 400

    desplazamiento = (pagina - 1) * limite

    parametros = {
        "tipo": tipo,
        "insumo_id": insumo_id,
        "limite": limite,
        "desplazamiento": desplazamiento
    }

    condiciones = """
        m.tipo_articulo = 'insumo'
        AND (:tipo = '' OR m.tipo_movimiento = :tipo)
        AND (
            :insumo_id IS NULL
            OR m.insumo_id = :insumo_id
        )
    """

    try:
        total = db.session.execute(
            text(f"""
                SELECT COUNT(*)
                FROM movimientos_inventario m
                WHERE {condiciones}
            """),
            parametros
        ).scalar_one()

        filas = db.session.execute(
            text(f"""
                SELECT
                    m.id,
                    m.insumo_id,
                    i.nombre AS insumo,
                    um.abreviatura AS unidad,
                    m.tipo_movimiento,
                    m.motivo,
                    m.cantidad,
                    m.saldo_anterior,
                    m.saldo_nuevo,
                    m.lote_id,
                    m.usuario_id,
                    u.nombre AS responsable,
                    m.referencia_tipo,
                    m.referencia_id,
                    m.observaciones,
                    m.fecha_movimiento

                FROM movimientos_inventario m

                INNER JOIN insumos i
                    ON i.id = m.insumo_id

                INNER JOIN unidades_medida um
                    ON um.id = i.unidad_id

                LEFT JOIN usuarios u
                    ON u.id = m.usuario_id

                WHERE {condiciones}

                ORDER BY m.fecha_movimiento DESC, m.id DESC

                LIMIT :limite OFFSET :desplazamiento
            """),
            parametros
        ).mappings().all()

        movimientos = []

        for fila in filas:
            movimiento = dict(fila)

            for campo in (
                "cantidad",
                "saldo_anterior",
                "saldo_nuevo"
            ):
                movimiento[campo] = float(
                    movimiento[campo]
                )

            if movimiento["fecha_movimiento"] is not None:
                movimiento["fecha_movimiento"] = (
                    movimiento["fecha_movimiento"].isoformat()
                )

            movimientos.append(movimiento)

        return jsonify({
            "status": "ok",
            "total": total,
            "pagina": pagina,
            "limite": limite,
            "total_paginas": (
                total + limite - 1
            ) // limite,
            "movimientos": movimientos
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar movimientos de insumos"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar el historial."
        }), 500


@inventarios_bp.get("/insumos/alertas")
@requiere_roles("administrador", "almacen", "produccion")
def consultar_alertas_abastecimiento():

    try:
        filas = db.session.execute(
            text("""
                SELECT
                    i.id AS insumo_id,
                    i.nombre,
                    u.abreviatura AS unidad,

                    COALESCE(
                        inv.existencia, 0
                    ) AS existencia,

                    COALESCE(
                        inv.reservado, 0
                    ) AS reservado,

                    (
                        COALESCE(inv.existencia, 0)
                        - COALESCE(inv.reservado, 0)
                    ) AS disponible,

                    l.id AS limite_id,
                    l.stock_minimo,
                    l.stock_maximo

                FROM insumos i

                INNER JOIN unidades_medida u
                    ON u.id = i.unidad_id

                LEFT JOIN inventario_insumos inv
                    ON inv.insumo_id = i.id

                LEFT JOIN limites_abastecimiento l
                    ON l.insumo_id = i.id
                    AND l.activo = 1

                WHERE i.activo = 1

                ORDER BY i.nombre ASC
            """)
        ).mappings().all()

        alertas = []

        resumen = {
            "total_insumos": 0,
            "suficiente": 0,
            "suficientes": 0,
            "reabastecer": 0,
            "sin_existencia": 0,
            "sin_configurar": 0
        }

        for fila in filas:

            resumen["total_insumos"] += 1

            existencia = float(fila["existencia"])
            reservado = float(fila["reservado"])
            disponible = float(fila["disponible"])

            minimo = None
            maximo = None
            compra_sugerida = None

            if fila["limite_id"] is None:

                estado = "sin_configurar"

            else:

                minimo = float(fila["stock_minimo"])
                maximo = float(fila["stock_maximo"])

                # La sugerencia busca llegar
                # al máximo configurado.
                compra_sugerida = round(
                    max(0, maximo - disponible),
                    4
                )

                if disponible <= 0:
                    estado = "sin_existencia"

                elif disponible <= minimo:
                    estado = "reabastecer"

                else:
                    estado = "suficiente"

            resumen[estado] += 1

            if estado == "suficiente":
                resumen["suficientes"] += 1

            alertas.append({
                "insumo_id": fila["insumo_id"],
                "nombre": fila["nombre"],
                "unidad": fila["unidad"],

                "existencia": existencia,
                "reservado": reservado,
                "disponible": disponible,

                "stock_minimo": minimo,
                "stock_maximo": maximo,

                "compra_sugerida": compra_sugerida,
                "estado": estado
            })

        return jsonify({
            "status": "ok",
            "resumen": resumen,
            "alertas": alertas
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar alertas de abastecimiento"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudieron consultar las alertas."
        }), 500


@inventarios_bp.put("/insumos/<int:insumo_id>/limites")
@requiere_roles("administrador", "almacen")
def configurar_limites_insumo(insumo_id):

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Se requiere un JSON válido."
        }), 400

    # Validar que se proporcionen ambos límites.
    if (
        "stock_minimo" not in datos
        or "stock_maximo" not in datos
    ):
        return jsonify({
            "status": "error",
            "message": (
                "Debes proporcionar stock_minimo "
                "y stock_maximo."
            )
        }), 400

    def convertir_cantidad(valor):
        if (
            isinstance(valor, bool)
            or not isinstance(valor, (str, int, float))
        ):
            raise ValueError("Cantidad no válida")

        try:
            numero = Decimal(str(valor))
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Cantidad no numérica")

        if (
            not numero.is_finite()
            or numero < 0
            or numero > Decimal("1000000")
            or numero.as_tuple().exponent < -4
        ):
            raise ValueError("Cantidad fuera de rango")

        return numero

    try:
        minimo = convertir_cantidad(
            datos["stock_minimo"]
        )
        maximo = convertir_cantidad(
            datos["stock_maximo"]
        )

    except ValueError:
        return jsonify({
            "status": "error",
            "message": (
                "Los límites deben ser números "
                "no negativos, de hasta 1000000 "
                "y con máximo 4 decimales."
            )
        }), 400

    if maximo <= minimo:
        return jsonify({
            "status": "error",
            "message": (
                "El stock máximo debe ser "
                "mayor que el stock mínimo."
            )
        }), 400

    if insumo_id <= 0:
        return jsonify({
            "status": "error",
            "message": "Insumo no válido."
        }), 400

    try:
        # Bloquear la fila del insumo permite
        # serializar configuraciones concurrentes.
        insumo = db.session.execute(
            text("""
                SELECT id, nombre, activo
                FROM insumos
                WHERE id = :insumo_id
                FOR UPDATE
            """),
            {"insumo_id": insumo_id}
        ).mappings().first()

        if insumo is None:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": "El insumo no existe."
            }), 404

        if not insumo["activo"]:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "No se pueden configurar límites "
                    "para un insumo inactivo."
                )
            }), 409

        # Consultar cualquier configuración previa,
        # incluso si actualmente está inactiva.
        registros = db.session.execute(
            text("""
                SELECT id
                FROM limites_abastecimiento
                WHERE insumo_id = :insumo_id
                FOR UPDATE
            """),
            {"insumo_id": insumo_id}
        ).mappings().all()

        # Evitamos elegir arbitrariamente entre
        # configuraciones duplicadas.
        if len(registros) > 1:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "El insumo tiene configuraciones "
                    "duplicadas. Deben revisarse "
                    "antes de continuar."
                )
            }), 409

        parametros = {
            "insumo_id": insumo_id,
            "minimo": str(minimo),
            "maximo": str(maximo)
        }

        if registros:

            limite_id = registros[0]["id"]

            db.session.execute(
                text("""
                    UPDATE limites_abastecimiento
                    SET
                        stock_minimo = :minimo,
                        stock_maximo = :maximo,
                        activo = 1
                    WHERE id = :limite_id
                """),
                {
                    **parametros,
                    "limite_id": limite_id
                }
            )

            accion = "actualizado"

        else:

            resultado = db.session.execute(
                text("""
                    INSERT INTO limites_abastecimiento (
                        insumo_id,
                        stock_minimo,
                        stock_maximo,
                        activo
                    )
                    VALUES (
                        :insumo_id,
                        :minimo,
                        :maximo,
                        1
                    )
                """),
                parametros
            )

            limite_id = resultado.lastrowid
            accion = "creado"

        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": (
                "Límites de abastecimiento "
                "guardados correctamente."
            ),
            "accion": accion,
            "limite": {
                "id": limite_id,
                "insumo_id": insumo_id,
                "insumo": insumo["nombre"],
                "stock_minimo": float(minimo),
                "stock_maximo": float(maximo),
                "activo": True
            }
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al configurar límites de abastecimiento"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudieron guardar "
                "los límites de abastecimiento."
            )
        }), 500


@inventarios_bp.get("/insumos/propuesta-compra")
@requiere_roles("administrador", "almacen")
def consultar_propuesta_compra():

    try:
        filas = db.session.execute(
            text("""
                SELECT
                    i.id AS insumo_id,
                    i.nombre,
                    i.costo_referencia,

                    u.abreviatura AS unidad,

                    COALESCE(
                        inv.existencia, 0
                    ) AS existencia,

                    COALESCE(
                        inv.reservado, 0
                    ) AS reservado,

                    l.stock_minimo,
                    l.stock_maximo

                FROM insumos i

                INNER JOIN unidades_medida u
                    ON u.id = i.unidad_id

                LEFT JOIN inventario_insumos inv
                    ON inv.insumo_id = i.id

                INNER JOIN limites_abastecimiento l
                    ON l.insumo_id = i.id
                    AND l.activo = 1

                WHERE i.activo = 1

                ORDER BY i.nombre ASC
            """)
        ).mappings().all()

        propuesta = []

        total_estimado = Decimal("0.00")
        sin_costo = 0

        ids_vistos = set()

        for fila in filas:

            insumo_id = fila["insumo_id"]

            # No permitir duplicados activos
            # que distorsionen el presupuesto.
            if insumo_id in ids_vistos:
                return jsonify({
                    "status": "error",
                    "message": (
                        "Existen límites activos duplicados "
                        "para un ingrediente."
                    )
                }), 409

            ids_vistos.add(insumo_id)

            existencia = Decimal(
                str(fila["existencia"])
            )

            reservado = Decimal(
                str(fila["reservado"])
            )

            disponible = existencia - reservado

            minimo = Decimal(
                str(fila["stock_minimo"])
            )

            maximo = Decimal(
                str(fila["stock_maximo"])
            )

            # Solo se propone comprar cuando
            # se alcanza o baja del mínimo.
            if disponible > minimo:
                continue

            cantidad_sugerida = max(
                Decimal("0"),
                maximo - disponible
            )

            if cantidad_sugerida <= 0:
                continue

            if disponible <= 0:
                estado = "sin_existencia"
            else:
                estado = "reabastecer"

            costo_original = fila["costo_referencia"]

            costo_unitario = None
            subtotal = None

            if costo_original is not None:

                costo = Decimal(
                    str(costo_original)
                )

                # No interpretar costos inválidos
                # como precios confiables.
                if costo.is_finite() and costo >= 0:

                    costo_unitario = costo

                    subtotal = (
                        cantidad_sugerida * costo
                    ).quantize(
                        Decimal("0.01"),
                        rounding=ROUND_HALF_UP
                    )

                    total_estimado += subtotal

            if subtotal is None:
                sin_costo += 1

            propuesta.append({
                "insumo_id": insumo_id,
                "nombre": fila["nombre"],
                "unidad": fila["unidad"],

                "existencia": float(existencia),
                "reservado": float(reservado),
                "disponible": float(disponible),

                "stock_minimo": float(minimo),
                "stock_maximo": float(maximo),

                "cantidad_sugerida": float(
                    cantidad_sugerida
                ),

                "costo_unitario": (
                    float(costo_unitario)
                    if costo_unitario is not None
                    else None
                ),

                "subtotal_estimado": (
                    float(subtotal)
                    if subtotal is not None
                    else None
                ),

                "estado": estado
            })

        return jsonify({
            "status": "ok",
            "total_insumos": len(propuesta),
            "total_estimado": float(
                total_estimado.quantize(
                    Decimal("0.01")
                )
            ),
            "sin_costo_referencia": sin_costo,
            "estimacion_completa": sin_costo == 0,
            "moneda": "MXN",
            "propuesta": propuesta,
            "mensaje": (
                "Propuesta calculada correctamente. "
                "No se ha generado ninguna compra."
            )
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al generar propuesta de compra"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo generar "
                "la propuesta de compra."
            )
        }), 500


@inventarios_bp.get("/productos/movimientos")
@requiere_roles(
    "administrador", "almacen", "produccion"
)
def listar_movimientos_productos():

    tipo = request.args.get(
        "tipo", default="", type=str
    ).strip().lower()

    if tipo not in ("", "entrada", "salida", "ajuste"):
        return jsonify({
            "status": "error",
            "message": "Tipo de movimiento no válido."
        }), 400

    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "10"))
        producto_raw = request.args.get(
            "producto_id", ""
        ).strip()

        producto_id = (
            int(producto_raw) if producto_raw else None
        )

        if (
            pagina < 1
            or not 1 <= limite <= 100
            or (
                producto_id is not None
                and producto_id <= 0
            )
        ):
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Parámetros no válidos."
        }), 400

    filtros = """
        m.tipo_articulo = 'producto'
        AND (:tipo = '' OR m.tipo_movimiento = :tipo)
        AND (
            :producto_id IS NULL
            OR m.producto_id = :producto_id
        )
    """

    parametros = {
        "tipo": tipo,
        "producto_id": producto_id,
        "limite": limite,
        "desplazamiento": (pagina - 1) * limite
    }

    try:
        total = db.session.execute(
            text(f"""
                SELECT COUNT(*)
                FROM movimientos_inventario m
                WHERE {filtros}
            """),
            parametros
        ).scalar_one()

        filas = db.session.execute(
            text(f"""
                SELECT
                    m.id,
                    m.producto_id,
                    p.clave,
                    p.nombre AS producto,
                    p.unidad,
                    m.tipo_movimiento,
                    m.motivo,
                    m.cantidad,
                    m.saldo_anterior,
                    m.saldo_nuevo,
                    m.lote_id,
                    m.usuario_id,
                    u.nombre AS responsable,
                    m.referencia_tipo,
                    m.referencia_id,
                    m.observaciones,
                    m.fecha_movimiento

                FROM movimientos_inventario m

                INNER JOIN productos p
                    ON p.id = m.producto_id

                LEFT JOIN usuarios u
                    ON u.id = m.usuario_id

                WHERE {filtros}

                ORDER BY
                    m.fecha_movimiento DESC,
                    m.id DESC

                LIMIT :limite
                OFFSET :desplazamiento
            """),
            parametros
        ).mappings().all()

        movimientos = []

        for fila in filas:
            movimiento = dict(fila)

            for campo in (
                "cantidad",
                "saldo_anterior",
                "saldo_nuevo"
            ):
                movimiento[campo] = float(
                    movimiento[campo]
                )

            if movimiento["fecha_movimiento"]:
                movimiento["fecha_movimiento"] = (
                    movimiento["fecha_movimiento"].isoformat()
                )

            movimientos.append(movimiento)

        return jsonify({
            "status": "ok",
            "total": int(total),
            "pagina": pagina,
            "limite": limite,
            "total_paginas": (
                total + limite - 1
            ) // limite,
            "movimientos": movimientos
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar movimientos de productos"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo consultar el historial "
                "de productos terminados."
            )
        }), 500


@inventarios_bp.post("/productos/<int:producto_id>/ajustes")
@requiere_roles("administrador", "almacen")
def ajustar_inventario_producto(producto_id):

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Debes enviar un JSON válido."
        }), 400

    nueva_existencia = datos.get("nueva_existencia")
    saldo_esperado = datos.get("saldo_esperado")
    motivo = datos.get("motivo", "")

    # Los productos terminados se cuentan
    # en unidades completas.
    if (
        type(nueva_existencia) is not int
        or nueva_existencia < 0
        or nueva_existencia > 9999999999
    ):
        return jsonify({
            "status": "error",
            "message": (
                "La nueva existencia debe ser "
                "un número entero no negativo."
            )
        }), 400

    # El saldo esperado protege contra
    # formularios desactualizados y reintentos.
    if (
        type(saldo_esperado) is not int
        or saldo_esperado < 0
    ):
        return jsonify({
            "status": "error",
            "message": (
                "Debes indicar el saldo anterior "
                "que observaste en el sistema."
            )
        }), 400

    if not isinstance(motivo, str):
        return jsonify({
            "status": "error",
            "message": "El motivo debe ser texto."
        }), 400

    motivo = motivo.strip()

    if len(motivo) < 10 or len(motivo) > 500:
        return jsonify({
            "status": "error",
            "message": (
                "El motivo debe tener entre "
                "10 y 500 caracteres."
            )
        }), 400

    try:
        # Bloquear producto e inventario.
        producto = db.session.execute(
            text("""
                SELECT
                    p.id,
                    p.clave,
                    p.nombre,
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

        if producto is None:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "El producto no existe o no "
                    "tiene inventario registrado."
                )
            }), 404

        if not producto["activo"]:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "No se puede ajustar el inventario "
                    "de un producto inactivo."
                )
            }), 409

        anterior = Decimal(
            str(producto["existencia"])
        )

        reservado = Decimal(
            str(producto["reservado"])
        )

        nuevo = Decimal(nueva_existencia)

        # Comprobar que el saldo consultado por
        # el usuario siga siendo el vigente.
        if anterior != Decimal(saldo_esperado):
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "Las existencias cambiaron desde "
                    "la última consulta. Actualiza "
                    "el inventario y vuelve a revisar."
                )
            }), 409

        # Un ajuste no puede dejar las existencias
        # por debajo de la cantidad reservada.
        if nuevo < reservado:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "El nuevo saldo no puede ser menor "
                    "que las unidades reservadas."
                )
            }), 409

        diferencia = nuevo - anterior

        if diferencia == 0:
            db.session.rollback()
            return jsonify({
                "status": "error",
                "message": (
                    "No hay diferencia entre el saldo "
                    "actual y el conteo físico."
                )
            }), 409

        # 1. Actualizar existencia.
        db.session.execute(
            text("""
                UPDATE inventario_productos
                SET
                    existencia = :nueva,
                    ultima_actualizacion = NOW()
                WHERE id = :inventario_id
            """),
            {
                "nueva": str(nuevo),
                "inventario_id": producto["inventario_id"]
            }
        )

        # 2. Registrar movimiento auditable.
        resultado = db.session.execute(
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
                    observaciones
                )
                VALUES (
                    'producto',
                    :producto_id,
                    'ajuste',
                    'Ajuste por conteo físico',
                    :cantidad,
                    :anterior,
                    :nuevo,
                    :usuario_id,
                    'ajuste_manual_producto',
                    :observaciones
                )
            """),
            {
                "producto_id": producto_id,
                "cantidad": str(abs(diferencia)),
                "anterior": str(anterior),
                "nuevo": str(nuevo),
                "usuario_id": g.usuario_actual.id,
                "observaciones": motivo
            }
        )

        movimiento_id = resultado.lastrowid

        # 3. Confirmar ambas operaciones juntas.
        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": (
                "Inventario ajustado correctamente."
            ),
            "ajuste": {
                "movimiento_id": movimiento_id,
                "producto_id": producto_id,
                "producto": producto["nombre"],
                "clave": producto["clave"],
                "saldo_anterior": float(anterior),
                "saldo_nuevo": float(nuevo),
                "diferencia": float(diferencia),
                "cantidad_movimiento": float(
                    abs(diferencia)
                ),
                "tipo_movimiento": "ajuste",
                "motivo": motivo,
                "usuario_id": g.usuario_actual.id
            }
        }), 201

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al ajustar inventario de producto"
        )

        return jsonify({
            "status": "error",
            "message": (
                "No se pudo realizar el ajuste "
                "de inventario."
            )
        }), 500
