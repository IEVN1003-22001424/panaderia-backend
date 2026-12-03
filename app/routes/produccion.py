
from decimal import Decimal, ROUND_HALF_UP
from flask import g, jsonify, current_app
from sqlalchemy import text

from flask import (
    Blueprint,
    request,
    jsonify,
    current_app,
    g
)

from sqlalchemy import text

from app.extensions import db
from app.utils.permisos import requiere_roles


produccion_bp = Blueprint(
    "produccion",
    __name__,
    url_prefix="/api/produccion"
)


@produccion_bp.post("/lotes")
@requiere_roles("administrador", "produccion")
def crear_lote():

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Se requiere un JSON válido."
        }), 400

    receta_id = datos.get("receta_id")
    cantidad = datos.get("cantidad_planeada")
    observaciones = datos.get("observaciones")

    # Validar números enteros positivos.
    if type(receta_id) is not int or receta_id <= 0:
        return jsonify({
            "status": "error",
            "message": "La receta seleccionada no es válida."
        }), 400

    if (
        type(cantidad) is not int
        or cantidad <= 0
        or cantidad > 1000000
    ):
        return jsonify({
            "status": "error",
            "message": "La cantidad debe ser un entero entre 1 y 1000000."
        }), 400

    if observaciones is not None:
        if not isinstance(observaciones, str):
            return jsonify({
                "status": "error",
                "message": "Las observaciones deben ser texto."
            }), 400

        observaciones = observaciones.strip()

        if len(observaciones) > 1000:
            return jsonify({
                "status": "error",
                "message": "Las observaciones son demasiado largas."
            }), 400

    try:
        # La receta debe existir, estar activa
        # y corresponder a un producto activo.
        receta = db.session.execute(
            text("""
                SELECT
                    r.id,
                    r.rendimiento,
                    p.nombre AS producto
                FROM recetas r
                INNER JOIN productos p
                    ON p.id = r.producto_id
                WHERE r.id = :receta_id
                  AND r.activa = 1
                  AND p.activo = 1
            """),
            {"receta_id": receta_id}
        ).mappings().first()

        if receta is None:
            return jsonify({
                "status": "error",
                "message": "No existe una receta activa con ese ID."
            }), 404

        if receta["rendimiento"] <= 0:
            return jsonify({
                "status": "error",
                "message": "La receta tiene un rendimiento inválido."
            }), 409

        resultado = db.session.execute(
            text("""
                INSERT INTO lotes_produccion (
                    receta_id,
                    usuario_id,
                    fecha_produccion,
                    cantidad_planeada,
                    cantidad_producida,
                    cantidad_buena,
                    sobrante,
                    merma,
                    estado,
                    observaciones,
                    fecha_registro
                )
                VALUES (
                    :receta_id,
                    :usuario_id,
                    CURDATE(),
                    :cantidad_planeada,
                    0,
                    0,
                    0,
                    0,
                    'planeado',
                    :observaciones,
                    NOW()
                )
            """),
            {
                "receta_id": receta_id,
                "usuario_id": g.usuario_actual.id,
                "cantidad_planeada": cantidad,
                "observaciones": observaciones
            }
        )

        lote_id = resultado.lastrowid

        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": "Lote de producción planeado correctamente.",
            "lote": {
                "id": lote_id,
                "receta_id": receta_id,
                "producto": receta["producto"],
                "cantidad_planeada": cantidad,
                "estado": "planeado",
                "usuario_id": g.usuario_actual.id
            }
        }), 201

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al registrar lote de producción"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo registrar el lote."
        }), 500


@produccion_bp.get("/lotes/<int:lote_id>")
@requiere_roles("administrador", "produccion")
def consultar_lote(lote_id):

    try:
        fila = db.session.execute(
            text("""
                SELECT
                    l.id,
                    l.receta_id,
                    p.nombre AS producto,
                    l.usuario_id,
                    l.fecha_produccion,
                    l.cantidad_planeada,
                    l.cantidad_producida,
                    l.cantidad_buena,
                    l.sobrante,
                    l.merma,
                    l.estado,
                    l.observaciones,
                    l.fecha_inicio,
                    l.fecha_finalizacion
                FROM lotes_produccion l
                INNER JOIN recetas r
                    ON r.id = l.receta_id
                INNER JOIN productos p
                    ON p.id = r.producto_id
                WHERE l.id = :lote_id
            """),
            {"lote_id": lote_id}
        ).mappings().first()

        if fila is None:
            return jsonify({
                "status": "error",
                "message": "Lote no encontrado."
            }), 404

        lote = dict(fila)

        for campo in (
            "fecha_produccion",
            "fecha_inicio",
            "fecha_finalizacion"
        ):
            if lote[campo] is not None:
                lote[campo] = lote[campo].isoformat()

        for campo in (
            "cantidad_planeada",
            "cantidad_producida",
            "cantidad_buena",
            "sobrante",
            "merma"
        ):
            lote[campo] = float(lote[campo])

        return jsonify({
            "status": "ok",
            "lote": lote
        }), 200

    except Exception:
        current_app.logger.exception(
            "Error al consultar lote de producción"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar el lote."
        }), 500


@produccion_bp.post("/lotes/<int:lote_id>/iniciar")
@requiere_roles("administrador", "produccion")
def iniciar_lote(lote_id):

    class ErrorProduccion(Exception):
        def __init__(self, mensaje, codigo=409):
            super().__init__(mensaje)
            self.codigo = codigo

    try:
        # La sesión puede tener una transacción iniciada
        # por la autenticación. Usamos commit/rollback
        # sobre esa misma transacción.

        # 1. Bloquear el lote para impedir inicios simultáneos.
        lote = db.session.execute(
            text("""
                SELECT
                    id,
                    receta_id,
                    cantidad_planeada,
                    estado
                FROM lotes_produccion
                WHERE id = :lote_id
                FOR UPDATE
            """),
            {"lote_id": lote_id}
        ).mappings().first()

        if lote is None:
            raise ErrorProduccion(
                "El lote no existe.",
                404
            )

        if lote["estado"] != "planeado":
            raise ErrorProduccion(
                "Solamente se pueden iniciar lotes planeados."
            )

        # 2. Consultar y validar la receta.
        receta = db.session.execute(
            text("""
                SELECT
                    r.id,
                    r.rendimiento,
                    p.nombre AS producto
                FROM recetas r
                INNER JOIN productos p
                    ON p.id = r.producto_id
                WHERE r.id = :receta_id
                  AND r.activa = 1
                  AND p.activo = 1
            """),
            {"receta_id": lote["receta_id"]}
        ).mappings().first()

        if receta is None:
            raise ErrorProduccion(
                "La receta ya no está disponible."
            )

        rendimiento = Decimal(str(receta["rendimiento"]))
        cantidad = Decimal(str(lote["cantidad_planeada"]))

        if rendimiento <= 0 or cantidad <= 0:
            raise ErrorProduccion(
                "El lote o la receta tienen cantidades inválidas."
            )

        factor = cantidad / rendimiento

        # 3. Consultar ingredientes de la receta.
        filas = db.session.execute(
            text("""
                SELECT
                    rd.insumo_id,
                    i.nombre,
                    i.activo AS insumo_activo,
                    rd.cantidad
                FROM receta_detalle rd
                INNER JOIN insumos i
                    ON i.id = rd.insumo_id
                WHERE rd.receta_id = :receta_id
                ORDER BY rd.insumo_id
            """),
            {"receta_id": lote["receta_id"]}
        ).mappings().all()

        if not filas:
            raise ErrorProduccion(
                "La receta no tiene ingredientes activos."
            )

        # Agrupamos por insumo para evitar descontar
        # dos veces por separado el mismo inventario.
        requerimientos = {}
        nombres = {}

        for fila in filas:
            insumo_id = fila["insumo_id"]
            
            if not fila["insumo_activo"]:
                raise ErrorProduccion(
                    f"El insumo {fila['nombre']} está inactivo."
                )

            cantidad_base = Decimal(
                str(fila["cantidad"])
            )

            if cantidad_base <= 0:
                raise ErrorProduccion(
                    "La receta contiene cantidades inválidas."
                )

            requerimientos[insumo_id] = (
                requerimientos.get(insumo_id, Decimal("0"))
                + cantidad_base * factor
            )

            nombres[insumo_id] = fila["nombre"]

        # Los inventarios manejan cuatro decimales.
        precision = Decimal("0.0001")

        for insumo_id in requerimientos:
            requerimientos[insumo_id] = (
                requerimientos[insumo_id].quantize(
                    precision,
                    rounding=ROUND_HALF_UP
                )
            )

            if requerimientos[insumo_id] <= 0:
                raise ErrorProduccion(
                    "El consumo calculado es demasiado pequeño."
                )

        # 4. Bloquear inventarios en orden fijo.
        # Esto ayuda a reducir conflictos entre
        # operaciones simultáneas.
        inventarios = []

        for insumo_id in sorted(requerimientos):

            inventario = db.session.execute(
                text("""
                    SELECT
                        id,
                        insumo_id,
                        existencia,
                        reservado
                    FROM inventario_insumos
                    WHERE insumo_id = :insumo_id
                    FOR UPDATE
                """),
                {"insumo_id": insumo_id}
            ).mappings().first()

            if inventario is None:
                raise ErrorProduccion(
                    f"No existe inventario para "
                    f"{nombres[insumo_id]}."
                )

            existencia = Decimal(
                str(inventario["existencia"])
            )

            reservado = Decimal(
                str(inventario["reservado"])
            )

            necesario = requerimientos[insumo_id]
            disponible = existencia - reservado

            if disponible < necesario:
                faltante = necesario - disponible

                raise ErrorProduccion(
                    f"Inventario insuficiente de "
                    f"{nombres[insumo_id]}. "
                    f"Faltan {faltante} unidades."
                )

            inventarios.append({
                "id": inventario["id"],
                "insumo_id": insumo_id,
                "nombre": nombres[insumo_id],
                "necesario": necesario,
                "anterior": existencia,
                "nuevo": existencia - necesario
            })

        # 5. Descontar ingredientes y registrar
        # sus movimientos, todo en la misma transacción.
        movimientos = []

        for item in inventarios:

            db.session.execute(
                text("""
                    UPDATE inventario_insumos
                    SET
                        existencia = :nuevo,
                        ultima_actualizacion = NOW()
                    WHERE id = :inventario_id
                """),
                {
                    "nuevo": item["nuevo"],
                    "inventario_id": item["id"]
                }
            )

            db.session.execute(
                text("""
                    INSERT INTO movimientos_inventario (
                        tipo_articulo,
                        insumo_id,
                        tipo_movimiento,
                        motivo,
                        cantidad,
                        saldo_anterior,
                        saldo_nuevo,
                        lote_id,
                        usuario_id,
                        referencia_tipo,
                        referencia_id,
                        observaciones
                    )
                    VALUES (
                        'insumo',
                        :insumo_id,
                        'salida',
                        'Consumo de producción',
                        :cantidad,
                        :anterior,
                        :nuevo,
                        :lote_id,
                        :usuario_id,
                        'lote_produccion',
                        :lote_id,
                        'Consumo al iniciar lote'
                    )
                """),
                {
                    "insumo_id": item["insumo_id"],
                    "cantidad": item["necesario"],
                    "anterior": item["anterior"],
                    "nuevo": item["nuevo"],
                    "lote_id": lote_id,
                    "usuario_id": g.usuario_actual.id
                }
            )

            movimientos.append({
                "insumo_id": item["insumo_id"],
                "ingrediente": item["nombre"],
                "cantidad_consumida": float(
                    item["necesario"]
                ),
                "saldo_nuevo": float(item["nuevo"])
            })

        # 6. Cambiar el estado del lote.
        db.session.execute(
            text("""
                UPDATE lotes_produccion
                SET
                    estado = 'en_proceso',
                    fecha_inicio = NOW()
                WHERE id = :lote_id
                  AND estado = 'planeado'
            """),
            {"lote_id": lote_id}
        )

        # Todas las operaciones se confirman juntas.
        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": "Producción iniciada correctamente.",
            "lote": {
                "id": lote_id,
                "producto": receta["producto"],
                "cantidad_planeada": float(cantidad),
                "estado": "en_proceso"
            },
            "movimientos": movimientos
        }), 200

    except ErrorProduccion as error:
        db.session.rollback()

        return jsonify({
            "status": "error",
            "message": str(error)
        }), error.codigo

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al iniciar el lote %s",
            lote_id
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo iniciar la producción."
        }), 500


@produccion_bp.post("/lotes/<int:lote_id>/finalizar")
@requiere_roles("administrador", "produccion")
def finalizar_lote(lote_id):

    class ErrorFinalizacion(Exception):
        def __init__(self, mensaje, codigo=409):
            super().__init__(mensaje)
            self.codigo = codigo

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Se requiere un JSON válido."
        }), 400

    campos = (
        "cantidad_producida",
        "cantidad_buena",
        "merma",
        "sobrante"
    )

    # Validamos enteros y evitamos aceptar True/False
    # como cantidades, porque bool hereda de int.
    for campo in campos:

        if campo not in datos:
            return jsonify({
                "status": "error",
                "message": f"Falta el campo {campo}."
            }), 400

        valor = datos[campo]

        if type(valor) is not int or valor < 0:
            return jsonify({
                "status": "error",
                "message": (
                    f"{campo} debe ser "
                    "un número entero no negativo."
                )
            }), 400

    producida = datos["cantidad_producida"]
    buena = datos["cantidad_buena"]
    merma = datos["merma"]
    sobrante = datos["sobrante"]

    if producida <= 0 or producida > 1000000:
        return jsonify({
            "status": "error",
            "message": "La cantidad producida no es válida."
        }), 400

    if buena + merma + sobrante != producida:
        return jsonify({
            "status": "error",
            "message": (
                "La suma de piezas buenas, "
                "merma y sobrante debe coincidir "
                "con la cantidad producida."
            )
        }), 400

    observaciones = datos.get("observaciones")

    if observaciones is not None:

        if not isinstance(observaciones, str):
            return jsonify({
                "status": "error",
                "message": "Las observaciones deben ser texto."
            }), 400

        observaciones = observaciones.strip()

        if len(observaciones) > 1000:
            return jsonify({
                "status": "error",
                "message": "Las observaciones son demasiado largas."
            }), 400

    try:
        # 1. Bloquear el lote durante la operación.
        lote = db.session.execute(
            text("""
                SELECT
                    id,
                    receta_id,
                    cantidad_planeada,
                    estado,
                    observaciones
                FROM lotes_produccion
                WHERE id = :lote_id
                FOR UPDATE
            """),
            {"lote_id": lote_id}
        ).mappings().first()

        if lote is None:
            raise ErrorFinalizacion(
                "El lote no existe.",
                404
            )

        if lote["estado"] != "en_proceso":
            raise ErrorFinalizacion(
                "Solo se pueden finalizar lotes en proceso."
            )

        planeada = Decimal(
            str(lote["cantidad_planeada"])
        )

        if Decimal(producida) > planeada:
            raise ErrorFinalizacion(
                "La cantidad producida no puede "
                "superar la cantidad planeada."
            )

        # 2. Obtener el producto de la receta.
        # No exigimos que la receta siga activa:
        # este lote ya había iniciado su fabricación.
        producto = db.session.execute(
            text("""
                SELECT
                    p.id AS producto_id,
                    p.nombre AS producto
                FROM recetas r
                INNER JOIN productos p
                    ON p.id = r.producto_id
                WHERE r.id = :receta_id
            """),
            {"receta_id": lote["receta_id"]}
        ).mappings().first()

        if producto is None:
            raise ErrorFinalizacion(
                "No se encontró el producto del lote."
            )

        producto_id = producto["producto_id"]

        # 3. Bloquear inventario de producto terminado.
        inventario = db.session.execute(
            text("""
                SELECT
                    id,
                    existencia,
                    reservado
                FROM inventario_productos
                WHERE producto_id = :producto_id
                FOR UPDATE
            """),
            {"producto_id": producto_id}
        ).mappings().first()

        if inventario is None:
            raise ErrorFinalizacion(
                "El producto no tiene un registro de inventario."
            )

        anterior = Decimal(
            str(inventario["existencia"])
        )

        cantidad_entrada = Decimal(buena)

        nuevo = anterior + cantidad_entrada

        # 4. Conservar las observaciones originales.
        observaciones_finales = (
            observaciones
            if observaciones is not None
            else lote["observaciones"]
        )

        # 5. Actualizar inventario exclusivamente
        # con las unidades buenas.
        if buena > 0:

            db.session.execute(
                text("""
                    UPDATE inventario_productos
                    SET
                        existencia = :nuevo,
                        ultima_actualizacion = NOW()
                    WHERE id = :inventario_id
                """),
                {
                    "nuevo": nuevo,
                    "inventario_id": inventario["id"]
                }
            )

            # 6. Registrar entrada auditable.
            db.session.execute(
                text("""
                    INSERT INTO movimientos_inventario (
                        tipo_articulo,
                        producto_id,
                        tipo_movimiento,
                        motivo,
                        cantidad,
                        saldo_anterior,
                        saldo_nuevo,
                        lote_id,
                        usuario_id,
                        referencia_tipo,
                        referencia_id,
                        observaciones
                    )
                    VALUES (
                        'producto',
                        :producto_id,
                        'entrada',
                        'Producción finalizada',
                        :cantidad,
                        :anterior,
                        :nuevo,
                        :lote_id,
                        :usuario_id,
                        'lote_produccion',
                        :lote_id,
                        'Ingreso de productos buenos'
                    )
                """),
                {
                    "producto_id": producto_id,
                    "cantidad": cantidad_entrada,
                    "anterior": anterior,
                    "nuevo": nuevo,
                    "lote_id": lote_id,
                    "usuario_id": g.usuario_actual.id
                }
            )

        # 7. Guardar los resultados del lote.
        resultado = db.session.execute(
            text("""
                UPDATE lotes_produccion
                SET
                    cantidad_producida = :producida,
                    cantidad_buena = :buena,
                    merma = :merma,
                    sobrante = :sobrante,
                    estado = 'finalizado',
                    fecha_finalizacion = NOW(),
                    observaciones = :observaciones
                WHERE id = :lote_id
                  AND estado = 'en_proceso'
            """),
            {
                "producida": producida,
                "buena": buena,
                "merma": merma,
                "sobrante": sobrante,
                "observaciones": observaciones_finales,
                "lote_id": lote_id
            }
        )

        if resultado.rowcount != 1:
            raise ErrorFinalizacion(
                "No se pudo actualizar el estado del lote."
            )

        # 8. Confirmar todo como una sola transacción.
        db.session.commit()

        return jsonify({
            "status": "ok",
            "message": "Lote finalizado correctamente.",
            "lote": {
                "id": lote_id,
                "producto": producto["producto"],
                "cantidad_planeada": float(planeada),
                "cantidad_producida": producida,
                "cantidad_buena": buena,
                "merma": merma,
                "sobrante": sobrante,
                "estado": "finalizado"
            },
            "inventario": {
                "producto_id": producto_id,
                "entrada": buena,
                "saldo_anterior": float(anterior),
                "saldo_nuevo": float(nuevo)
            }
        }), 200

    except ErrorFinalizacion as error:
        db.session.rollback()

        return jsonify({
            "status": "error",
            "message": str(error)
        }), error.codigo

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al finalizar el lote %s",
            lote_id
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo finalizar el lote."
        }), 500


@produccion_bp.get("/lotes")
@requiere_roles("administrador", "produccion")
def listar_lotes():

    estados_validos = {
        "planeado",
        "en_proceso",
        "finalizado",
        "cancelado"
    }

    estado = request.args.get(
        "estado",
        default="",
        type=str
    ).strip().lower()

    if estado and estado not in estados_validos:
        return jsonify({
            "status": "error",
            "message": "El estado solicitado no es válido."
        }), 400

    try:
        pagina = int(request.args.get("pagina", "1"))
        limite = int(request.args.get("limite", "10"))

    except (TypeError, ValueError):
        return jsonify({
            "status": "error",
            "message": "La página y el límite deben ser enteros."
        }), 400

    if pagina < 1:
        return jsonify({
            "status": "error",
            "message": "La página debe ser mayor o igual a 1."
        }), 400

    if limite < 1 or limite > 100:
        return jsonify({
            "status": "error",
            "message": "El límite debe estar entre 1 y 100."
        }), 400

    desplazamiento = (pagina - 1) * limite

    try:
        parametros = {
            "estado": estado,
            "limite": limite,
            "desplazamiento": desplazamiento
        }

        # 1. Contar registros del historial.
        total = db.session.execute(
            text("""
                SELECT COUNT(*)
                FROM lotes_produccion l
                WHERE (
                    :estado = ''
                    OR l.estado = :estado
                )
            """),
            {"estado": estado}
        ).scalar_one()

        # 2. Consultar los lotes con sus
        # productos y responsables.
        resultados = db.session.execute(
            text("""
                SELECT
                    l.id,
                    l.receta_id,
                    p.id AS producto_id,
                    p.clave AS producto_clave,
                    p.nombre AS producto,
                    u.id AS usuario_id,
                    u.nombre AS responsable,

                    l.fecha_produccion,
                    l.cantidad_planeada,
                    l.cantidad_producida,
                    l.cantidad_buena,
                    l.merma,
                    l.sobrante,

                    l.estado,
                    l.observaciones,
                    l.fecha_inicio,
                    l.fecha_finalizacion,
                    l.fecha_registro

                FROM lotes_produccion l

                INNER JOIN recetas r
                    ON r.id = l.receta_id

                INNER JOIN productos p
                    ON p.id = r.producto_id

                INNER JOIN usuarios u
                    ON u.id = l.usuario_id

                WHERE (
                    :estado = ''
                    OR l.estado = :estado
                )

                ORDER BY l.id DESC

                LIMIT :limite
                OFFSET :desplazamiento
            """),
            parametros
        ).mappings().all()

        lotes = []

        # 3. Convertir registros a JSON.
        for fila in resultados:

            lote = dict(fila)

            campos_fecha = (
                "fecha_produccion",
                "fecha_inicio",
                "fecha_finalizacion",
                "fecha_registro"
            )

            for campo in campos_fecha:
                if lote[campo] is not None:
                    lote[campo] = lote[campo].isoformat()

            campos_numericos = (
                "cantidad_planeada",
                "cantidad_producida",
                "cantidad_buena",
                "merma",
                "sobrante"
            )

            for campo in campos_numericos:
                lote[campo] = float(lote[campo])

            lotes.append(lote)

        total_paginas = (
            (total + limite - 1) // limite
        )

        return jsonify({
            "status": "ok",
            "total": total,
            "pagina": pagina,
            "limite": limite,
            "total_paginas": total_paginas,
            "lotes": lotes
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar historial de producción"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar el historial."
        }), 500


@produccion_bp.get("/lotes/<int:lote_id>/trazabilidad")
@requiere_roles("administrador", "produccion")
def consultar_trazabilidad(lote_id):

    try:
        # 1. Consultar el lote y su responsable.
        fila = db.session.execute(
            text("""
                SELECT
                    l.id,
                    l.receta_id,
                    r.version AS version_receta,
                    p.id AS producto_id,
                    p.clave AS producto_clave,
                    p.nombre AS producto,
                    p.unidad AS unidad_producto,

                    l.usuario_id,
                    u.nombre AS responsable,
                    u.apellidos AS responsable_apellidos,

                    l.fecha_produccion,
                    l.fecha_registro,
                    l.fecha_inicio,
                    l.fecha_finalizacion,

                    l.cantidad_planeada,
                    l.cantidad_producida,
                    l.cantidad_buena,
                    l.merma,
                    l.sobrante,

                    l.estado,
                    l.observaciones

                FROM lotes_produccion l

                INNER JOIN recetas r
                    ON r.id = l.receta_id

                INNER JOIN productos p
                    ON p.id = r.producto_id

                INNER JOIN usuarios u
                    ON u.id = l.usuario_id

                WHERE l.id = :lote_id
            """),
            {"lote_id": lote_id}
        ).mappings().first()

        if fila is None:
            return jsonify({
                "status": "error",
                "message": "El lote no existe."
            }), 404

        lote = dict(fila)

        # Convertir fechas y números para JSON.
        for campo in (
            "fecha_produccion",
            "fecha_registro",
            "fecha_inicio",
            "fecha_finalizacion"
        ):
            if lote[campo] is not None:
                lote[campo] = lote[campo].isoformat()

        for campo in (
            "cantidad_planeada",
            "cantidad_producida",
            "cantidad_buena",
            "merma",
            "sobrante"
        ):
            if lote[campo] is not None:
                lote[campo] = float(lote[campo])

        # 2. Consultar movimientos asociados al lote.
        filas_movimientos = db.session.execute(
            text("""
                SELECT
                    m.id,
                    m.tipo_articulo,
                    m.insumo_id,
                    m.producto_id,

                    CASE
                        WHEN m.tipo_articulo = 'insumo'
                            THEN i.nombre
                        ELSE p.nombre
                    END AS articulo,

                    CASE
                        WHEN m.tipo_articulo = 'insumo'
                            THEN um.abreviatura
                        ELSE p.unidad
                    END AS unidad,

                    m.tipo_movimiento,
                    m.motivo,
                    m.cantidad,
                    m.saldo_anterior,
                    m.saldo_nuevo,
                    m.usuario_id,
                    u.nombre AS usuario_responsable,

                    m.referencia_tipo,
                    m.referencia_id,
                    m.observaciones,
                    m.fecha_movimiento

                FROM movimientos_inventario m

                LEFT JOIN insumos i
                    ON i.id = m.insumo_id

                LEFT JOIN unidades_medida um
                    ON um.id = i.unidad_id

                LEFT JOIN productos p
                    ON p.id = m.producto_id

                LEFT JOIN usuarios u
                    ON u.id = m.usuario_id

                WHERE m.lote_id = :lote_id

                ORDER BY m.fecha_movimiento ASC, m.id ASC
            """),
            {"lote_id": lote_id}
        ).mappings().all()

        movimientos = []

        for fila_movimiento in filas_movimientos:

            movimiento = dict(fila_movimiento)

            for campo in (
                "cantidad",
                "saldo_anterior",
                "saldo_nuevo"
            ):
                if movimiento[campo] is not None:
                    movimiento[campo] = float(
                        movimiento[campo]
                    )

            if movimiento["fecha_movimiento"] is not None:
                movimiento["fecha_movimiento"] = (
                    movimiento["fecha_movimiento"].isoformat()
                )

            movimientos.append(movimiento)

        # 3. Preparar un resumen de auditoría.
        salidas_insumos = [
            m for m in movimientos
            if (
                m["tipo_articulo"] == "insumo"
                and m["tipo_movimiento"] == "salida"
            )
        ]

        entradas_productos = [
            m for m in movimientos
            if (
                m["tipo_articulo"] == "producto"
                and m["tipo_movimiento"] == "entrada"
            )
        ]

        return jsonify({
            "status": "ok",
            "lote": lote,
            "resumen": {
                "total_movimientos": len(movimientos),
                "salidas_insumos": len(salidas_insumos),
                "entradas_productos": len(entradas_productos)
            },
            "movimientos": movimientos
        }), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            "Error al consultar trazabilidad del lote %s",
            lote_id
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo consultar la trazabilidad."
        }), 500
