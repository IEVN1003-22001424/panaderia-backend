from decimal import Decimal, ROUND_HALF_UP

from flask import Blueprint, request, jsonify, current_app

from flask_jwt_extended import (
    create_access_token,
    jwt_required,
    get_jwt_identity
)

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from app.extensions import db


clientes_web_bp = Blueprint(
    'clientes_web',
    __name__,
    url_prefix='/api/clientes-web'
)


def dato_texto(datos, nombre):
    valor = datos.get(nombre, '')

    return (
        valor.strip()
        if isinstance(valor, str)
        else ''
    )


def dato_opcional(
    datos,
    nombre,
    limite
):
    valor = dato_texto(
        datos,
        nombre
    )

    if not valor:
        return None

    return valor[:limite]


@clientes_web_bp.post('/registro')
def registrar_cliente():
    datos = request.get_json(
        silent=True
    )

    if not isinstance(
        datos,
        dict
    ):
        return jsonify(
            status='error',
            message='Envía datos JSON.'
        ), 400

    nombre = dato_texto(
        datos,
        'nombre'
    )

    apellidos = dato_texto(
        datos,
        'apellidos'
    )

    correo = dato_texto(
        datos,
        'correo'
    ).lower()

    clave = dato_texto(
        datos,
        'password'
    )

    if not (
        2 <= len(nombre) <= 100
        and
        2 <= len(apellidos) <= 120
        and
        5 <= len(correo) <= 150
        and
        '@' in correo
        and
        8 <= len(clave) <= 128
    ):
        return jsonify(
            status='error',
            message=(
                'Revisa nombre, apellidos, correo '
                'y contraseña (mínimo 8 caracteres).'
            )
        ), 400

    try:
        rol = db.session.execute(
            text(
                """
                SELECT id
                FROM roles
                WHERE nombre = 'cliente'
                LIMIT 1
                """
            )
        ).scalar_one_or_none()

        if rol is None:
            return jsonify(
                status='error',
                message=(
                    'Falta el rol cliente. '
                    'Revisa las instrucciones SQL.'
                )
            ), 409

        correo_existente = (
            db.session.execute(
                text(
                    """
                    SELECT id
                    FROM usuarios
                    WHERE correo = :correo
                    LIMIT 1
                    """
                ),
                {
                    'correo': correo
                }
            )
            .scalar_one_or_none()
        )

        if correo_existente:
            return jsonify(
                status='error',
                message=(
                    'El correo ya está registrado.'
                )
            ), 409

        resultado = db.session.execute(
            text(
                """
                INSERT INTO usuarios
                    (
                        nombre,
                        apellidos,
                        correo,
                        password_hash,
                        activo
                    )
                VALUES
                    (
                        :nombre,
                        :apellidos,
                        :correo,
                        :hash,
                        1
                    )
                """
            ),
            {
                'nombre': nombre,
                'apellidos': apellidos,
                'correo': correo,
                'hash': generate_password_hash(
                    clave
                )
            }
        )

        usuario_id = (
            resultado.lastrowid
        )

        db.session.execute(
            text(
                """
                INSERT INTO usuarios_roles
                    (
                        usuario_id,
                        rol_id
                    )
                VALUES
                    (
                        :id,
                        :rol
                    )
                """
            ),
            {
                'id': usuario_id,
                'rol': rol
            }
        )

        db.session.commit()

        return jsonify(
            status='ok',
            message=(
                'Cuenta creada. '
                'Ahora inicia sesión.'
            )
        ), 201

    except IntegrityError:
        db.session.rollback()

        return jsonify(
            status='error',
            message=(
                'No se pudo registrar '
                'ese correo.'
            )
        ), 409

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            'Error registro cliente'
        )

        return jsonify(
            status='error',
            message=(
                'No fue posible '
                'crear la cuenta.'
            )
        ), 500


@clientes_web_bp.post('/login')
def login_cliente():
    datos = request.get_json(
        silent=True
    )

    if not isinstance(
        datos,
        dict
    ):
        return jsonify(
            status='error',
            message=(
                'Envía un JSON válido.'
            )
        ), 400

    correo = dato_texto(
        datos,
        'correo'
    ).lower()

    clave = dato_texto(
        datos,
        'password'
    )

    try:
        usuario = db.session.execute(
            text(
                """
                SELECT
                    u.id,
                    u.nombre,
                    u.correo,
                    u.password_hash,
                    u.activo
                FROM usuarios u

                INNER JOIN usuarios_roles ur
                    ON ur.usuario_id = u.id

                INNER JOIN roles r
                    ON r.id = ur.rol_id

                WHERE
                    u.correo = :correo
                    AND r.nombre = 'cliente'

                LIMIT 1
                """
            ),
            {
                'correo': correo
            }
        ).mappings().first()

        if (
            not usuario
            or
            not usuario['activo']
            or
            not check_password_hash(
                usuario['password_hash'],
                clave
            )
        ):
            return jsonify(
                status='error',
                message=(
                    'Correo o contraseña '
                    'incorrectos.'
                )
            ), 401

        token = create_access_token(
            identity=str(
                usuario['id']
            )
        )

        return jsonify(
            status='ok',

            access_token=token,

            usuario={
                'id': usuario['id'],
                'nombre': usuario['nombre'],
                'correo': usuario['correo']
            }
        ), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            'Error login cliente'
        )

        return jsonify(
            status='error',
            message=(
                'No se pudo iniciar sesión.'
            )
        ), 500


def cliente_actual():
    try:
        uid = int(
            get_jwt_identity()
        )

    except (
        TypeError,
        ValueError
    ):
        return None

    return db.session.execute(
        text(
            """
            SELECT
                u.id,
                u.nombre

            FROM usuarios u

            INNER JOIN usuarios_roles ur
                ON ur.usuario_id = u.id

            INNER JOIN roles r
                ON r.id = ur.rol_id

            WHERE
                u.id = :id
                AND u.activo = 1
                AND r.nombre = 'cliente'

            LIMIT 1
            """
        ),
        {
            'id': uid
        }
    ).mappings().first()


@clientes_web_bp.get('/mis-pedidos')
@jwt_required()
def mis_pedidos():
    try:
        cliente = cliente_actual()

        if not cliente:
            return jsonify(
                status='error',
                message=(
                    'Acceso solo para clientes.'
                )
            ), 403

        filas = db.session.execute(
            text(
                """
                SELECT
                    v.id,
                    v.folio,
                    v.estado,
                    v.total,
                    v.fecha_venta

                FROM pedidos_web_clientes pc

                INNER JOIN ventas v
                    ON v.id = pc.venta_id

                WHERE pc.usuario_id = :id

                ORDER BY v.id DESC

                LIMIT 30
                """
            ),
            {
                'id': cliente['id']
            }
        ).mappings().all()

        pedidos = [
            {
                'id': fila['id'],
                'folio': fila['folio'],
                'estado': fila['estado'],
                'total': float(
                    fila['total']
                ),
                'fecha': (
                    fila[
                        'fecha_venta'
                    ].isoformat()
                    if fila[
                        'fecha_venta'
                    ]
                    else None
                )
            }
            for fila in filas
        ]

        return jsonify(
            status='ok',
            pedidos=pedidos
        ), 200

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            'Error mis pedidos'
        )

        return jsonify(
            status='error',
            message=(
                'No fue posible '
                'consultar pedidos.'
            )
        ), 500


@clientes_web_bp.post('/pedidos')
@jwt_required()
def crear_pedido():

    datos = request.get_json(
        silent=True
    )

    if (
        not isinstance(
            datos,
            dict
        )
        or
        not isinstance(
            datos.get('productos'),
            list
        )
        or
        not datos['productos']
    ):
        return jsonify(
            status='error',
            message='Tu carrito está vacío.'
        ), 400

    productos = datos['productos']

    if len(productos) > 30:
        return jsonify(
            status='error',
            message='Demasiados productos.'
        ), 400

    # =========================================
    # TIPO DE ENTREGA
    # =========================================

    tipo_entrega = dato_texto(
        datos,
        'tipo_entrega'
    ).lower()

    if tipo_entrega not in {
        'recoger',
        'domicilio',
        'regalo'
    }:
        return jsonify(
            status='error',
            message=(
                'Tipo de entrega no válido.'
            )
        ), 400

    entrega = datos.get(
        'entrega'
    )

    if not isinstance(
        entrega,
        dict
    ):
        entrega = {}

    destinatario_nombre = (
        dato_opcional(
            entrega,
            'destinatario_nombre',
            150
        )
    )

    destinatario_telefono = (
        dato_opcional(
            entrega,
            'destinatario_telefono',
            30
        )
    )

    calle_numero = dato_opcional(
        entrega,
        'calle_numero',
        200
    )

    colonia = dato_opcional(
        entrega,
        'colonia',
        150
    )

    codigo_postal = dato_opcional(
        entrega,
        'codigo_postal',
        10
    )

    ciudad = dato_opcional(
        entrega,
        'ciudad',
        120
    )

    referencias = dato_opcional(
        entrega,
        'referencias',
        255
    )

    mensaje_regalo = dato_opcional(
        entrega,
        'mensaje_regalo',
        300
    )

    if tipo_entrega in {
        'domicilio',
        'regalo'
    }:
        if not all([
            calle_numero,
            colonia,
            codigo_postal,
            ciudad
        ]):
            return jsonify(
                status='error',
                message=(
                    'Completa los datos '
                    'de entrega.'
                )
            ), 400

        if (
            not codigo_postal.isdigit()
            or
            len(codigo_postal) != 5
        ):
            return jsonify(
                status='error',
                message=(
                    'Código postal no válido.'
                )
            ), 400

    if (
        tipo_entrega == 'regalo'
        and
        not (
            destinatario_nombre
            and
            destinatario_telefono
        )
    ):
        return jsonify(
            status='error',
            message=(
                'Completa el nombre y teléfono '
                'de quien recibirá el regalo.'
            )
        ), 400

    # =========================================
    # MÉTODO DE PAGO
    # =========================================

    pago = datos.get(
        'pago'
    )

    if not isinstance(
        pago,
        dict
    ):
        return jsonify(
            status='error',
            message=(
                'Selecciona un método de pago.'
            )
        ), 400

    metodo_pago = dato_texto(
        pago,
        'metodo'
    ).lower()

    if metodo_pago not in {
        'efectivo',
        'tarjeta'
    }:
        return jsonify(
            status='error',
            message=(
                'Método de pago no válido.'
            )
        ), 400

    ultimos4 = None

    if metodo_pago == 'tarjeta':
        ultimos4 = dato_texto(
            pago,
            'ultimos4'
        )

        if (
            not ultimos4.isdigit()
            or
            len(ultimos4) != 4
        ):
            return jsonify(
                status='error',
                message=(
                    'Datos de tarjeta '
                    'simulada no válidos.'
                )
            ), 400

    # =========================================
    # PRODUCTOS
    # =========================================

    cantidades = {}

    for item in productos:

        if (
            not isinstance(
                item,
                dict
            )
            or
            type(
                item.get(
                    'producto_id'
                )
            ) is not int
            or
            type(
                item.get(
                    'cantidad'
                )
            ) is not int
        ):
            return jsonify(
                status='error',
                message=(
                    'Producto o cantidad '
                    'incorrectos.'
                )
            ), 400

        producto_id = (
            item['producto_id']
        )

        cantidad = (
            item['cantidad']
        )

        if (
            producto_id <= 0
            or
            not 1 <= cantidad <= 1000
            or
            producto_id in cantidades
        ):
            return jsonify(
                status='error',
                message=(
                    'Producto duplicado '
                    'o cantidad incorrecta.'
                )
            ), 400

        cantidades[
            producto_id
        ] = cantidad

    try:

        cliente = cliente_actual()

        if not cliente:
            return jsonify(
                status='error',
                message=(
                    'Debes entrar con una '
                    'cuenta de cliente.'
                )
            ), 403

        items = []

        total = Decimal(
            '0.00'
        )

        # =====================================
        # VALIDAR PRODUCTOS E INVENTARIO
        # =====================================

        for producto_id in sorted(
            cantidades
        ):

            fila = db.session.execute(
                text(
                    """
                    SELECT
                        p.id,
                        p.nombre,
                        p.precio,
                        p.activo,

                        ip.id
                            AS inventario_id,

                        ip.existencia,
                        ip.reservado

                    FROM productos p

                    LEFT JOIN
                        inventario_productos ip
                        ON
                        ip.producto_id = p.id

                    WHERE p.id = :id

                    FOR UPDATE
                    """
                ),
                {
                    'id': producto_id
                }
            ).mappings().first()

            if (
                not fila
                or
                not fila['activo']
                or
                fila['inventario_id']
                is None
            ):
                db.session.rollback()

                return jsonify(
                    status='error',
                    message=(
                        'Un producto ya no '
                        'está disponible.'
                    )
                ), 409

            cantidad = Decimal(
                cantidades[
                    producto_id
                ]
            )

            disponible = (
                Decimal(
                    str(
                        fila[
                            'existencia'
                        ]
                    )
                )
                -
                Decimal(
                    str(
                        fila[
                            'reservado'
                        ]
                    )
                )
            )

            precio = Decimal(
                str(
                    fila[
                        'precio'
                    ]
                )
            ).quantize(
                Decimal('0.01'),
                rounding=ROUND_HALF_UP
            )

            if (
                precio <= 0
                or
                cantidad > disponible
            ):
                db.session.rollback()

                return jsonify(
                    status='error',
                    message=(
                        'Existencias insuficientes '
                        f'para {fila["nombre"]}.'
                    )
                ), 409

            subtotal = (
                precio * cantidad
            )

            total += subtotal

            items.append({
                'id':
                    producto_id,

                'nombre':
                    fila['nombre'],

                'inventario_id':
                    fila[
                        'inventario_id'
                    ],

                'cantidad':
                    cantidad,

                'precio':
                    precio,

                'subtotal':
                    subtotal,

                'existencia':
                    Decimal(
                        str(
                            fila[
                                'existencia'
                            ]
                        )
                    )
            })

        # =====================================
        # CREAR VENTA
        # =====================================

        observaciones = (
            'PEDIDO WEB / '
            f'PAGO {metodo_pago.upper()} / '
            'PROYECTO ACADÉMICO'
        )

        venta = db.session.execute(
            text(
                """
                INSERT INTO ventas
                    (
                        cliente_id,
                        cajero_id,
                        canal,
                        estado,
                        subtotal,
                        descuento,
                        total,
                        observaciones,
                        fecha_venta
                    )
                VALUES
                    (
                        NULL,
                        NULL,
                        'web',
                        'pendiente',
                        :total,
                        0,
                        :total,
                        :observaciones,
                        NOW()
                    )
                """
            ),
            {
                'total':
                    str(total),

                'observaciones':
                    observaciones
            }
        )

        venta_id = (
            venta.lastrowid
        )

        folio = (
            f'ELF-WEB-'
            f'{venta_id:012d}'
        )

        db.session.execute(
            text(
                """
                UPDATE ventas

                SET folio = :folio

                WHERE id = :id
                """
            ),
            {
                'folio': folio,
                'id': venta_id
            }
        )

        # =====================================
        # DATOS WEB / ENTREGA
        # =====================================

        db.session.execute(
            text(
                """
                INSERT INTO
                    pedidos_web_clientes
                    (
                        venta_id,
                        usuario_id,
                        tipo_entrega,
                        destinatario_nombre,
                        destinatario_telefono,
                        calle_numero,
                        colonia,
                        codigo_postal,
                        ciudad,
                        referencias,
                        mensaje_regalo
                    )

                VALUES
                    (
                        :venta_id,
                        :usuario_id,
                        :tipo_entrega,
                        :destinatario_nombre,
                        :destinatario_telefono,
                        :calle_numero,
                        :colonia,
                        :codigo_postal,
                        :ciudad,
                        :referencias,
                        :mensaje_regalo
                    )
                """
            ),
            {
                'venta_id':
                    venta_id,

                'usuario_id':
                    cliente['id'],

                'tipo_entrega':
                    tipo_entrega,

                'destinatario_nombre':
                    (
                        destinatario_nombre
                        if
                        tipo_entrega
                        == 'regalo'
                        else None
                    ),

                'destinatario_telefono':
                    (
                        destinatario_telefono
                        if
                        tipo_entrega
                        == 'regalo'
                        else None
                    ),

                'calle_numero':
                    (
                        calle_numero
                        if
                        tipo_entrega
                        != 'recoger'
                        else None
                    ),

                'colonia':
                    (
                        colonia
                        if
                        tipo_entrega
                        != 'recoger'
                        else None
                    ),

                'codigo_postal':
                    (
                        codigo_postal
                        if
                        tipo_entrega
                        != 'recoger'
                        else None
                    ),

                'ciudad':
                    (
                        ciudad
                        if
                        tipo_entrega
                        != 'recoger'
                        else None
                    ),

                'referencias':
                    (
                        referencias
                        if
                        tipo_entrega
                        != 'recoger'
                        else None
                    ),

                'mensaje_regalo':
                    (
                        mensaje_regalo
                        if
                        tipo_entrega
                        == 'regalo'
                        else None
                    )
            }
        )

        # =====================================
        # PAGO
        # =====================================

        referencia_pago = None

        if metodo_pago == 'tarjeta':

            referencia_pago = (
                f'SIM-'
                f'{venta_id}-'
                f'{ultimos4}'
            )

            estado_pago = (
                'aprobado'
            )

        else:

            estado_pago = (
                'pendiente'
            )

        db.session.execute(
            text(
                """
                INSERT INTO pagos
                    (
                        venta_id,
                        metodo,
                        estado,
                        monto,
                        referencia,
                        fecha_pago
                    )

                VALUES
                    (
                        :venta_id,
                        :metodo,
                        :estado,
                        :monto,
                        :referencia,
                        NOW()
                    )
                """
            ),
            {
                'venta_id':
                    venta_id,

                'metodo':
                    metodo_pago,

                'estado':
                    estado_pago,

                'monto':
                    str(total),

                'referencia':
                    referencia_pago
            }
        )

        # =====================================
        # DETALLE + INVENTARIO
        # =====================================

        for item in items:

            db.session.execute(
                text(
                    """
                    INSERT INTO venta_detalle
                        (
                            venta_id,
                            producto_id,
                            cantidad,
                            precio_unitario,
                            subtotal
                        )

                    VALUES
                        (
                            :venta_id,
                            :producto_id,
                            :cantidad,
                            :precio,
                            :subtotal
                        )
                    """
                ),
                {
                    'venta_id':
                        venta_id,

                    'producto_id':
                        item['id'],

                    'cantidad':
                        str(
                            item[
                                'cantidad'
                            ]
                        ),

                    'precio':
                        str(
                            item[
                                'precio'
                            ]
                        ),

                    'subtotal':
                        str(
                            item[
                                'subtotal'
                            ]
                        )
                }
            )

            db.session.execute(
                text(
                    """
                    UPDATE
                        inventario_productos

                    SET
                        existencia =
                            existencia
                            - :cantidad,

                        ultima_actualizacion =
                            NOW()

                    WHERE id = :id
                    """
                ),
                {
                    'cantidad':
                        str(
                            item[
                                'cantidad'
                            ]
                        ),

                    'id':
                        item[
                            'inventario_id'
                        ]
                }
            )

            db.session.execute(
                text(
                    """
                    INSERT INTO
                        movimientos_inventario
                        (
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

                    VALUES
                        (
                            'producto',
                            :producto_id,
                            'salida',
                            'Pedido web',
                            :cantidad,
                            :saldo_anterior,
                            :saldo_nuevo,
                            :usuario_id,
                            'venta',
                            :venta_id,
                            'Pedido web académico'
                        )
                    """
                ),
                {
                    'producto_id':
                        item['id'],

                    'cantidad':
                        str(
                            item[
                                'cantidad'
                            ]
                        ),

                    'saldo_anterior':
                        str(
                            item[
                                'existencia'
                            ]
                        ),

                    'saldo_nuevo':
                        str(
                            item[
                                'existencia'
                            ]
                            -
                            item[
                                'cantidad'
                            ]
                        ),

                    'usuario_id':
                        cliente['id'],

                    'venta_id':
                        venta_id
                }
            )

        db.session.commit()

        # =====================================
        # RESPUESTA
        # =====================================

        return jsonify(
            status='ok',

            message=(
                'Pedido registrado correctamente.'
            ),

            pedido={
                'id':
                    venta_id,

                'folio':
                    folio,

                'total':
                    float(total),

                'estado':
                    'pendiente',

                'pago_simulado':
                    (
                        metodo_pago
                        == 'tarjeta'
                    ),

                'tipo_entrega':
                    tipo_entrega,

                'metodo_pago':
                    metodo_pago,

                'ultimos4':
                    ultimos4,

                'referencia_pago':
                    referencia_pago
            }
        ), 201

    except IntegrityError:
        db.session.rollback()

        current_app.logger.exception(
            'Integridad al crear pedido web'
        )

        return jsonify(
            status='error',
            message=(
                'No se pudo registrar el pedido '
                'por un conflicto de datos.'
            )
        ), 409

    except Exception:
        db.session.rollback()

        current_app.logger.exception(
            'Error crear pedido web'
        )

        return jsonify(
            status='error',
            message=(
                'No se pudo guardar el pedido.'
            )
        ), 500