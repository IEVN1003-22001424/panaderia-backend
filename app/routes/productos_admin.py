"""Administración de productos de Panadería El Faro."""

from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request, current_app
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.utils.permisos import requiere_roles


productos_admin_bp = Blueprint(
    'productos_admin',
    __name__,
    url_prefix='/api/productos-admin'
)


# =========================================================
# VALIDACIÓN DE PRODUCTOS
# =========================================================

def validar_producto(datos):

    if not isinstance(datos, dict):
        return None, 'Envía un JSON válido.'

    clave = datos.get('clave')
    nombre = datos.get('nombre')
    descripcion = datos.get('descripcion', '')
    unidad = datos.get('unidad', 'pieza')
    imagen = datos.get('imagen_url', '')
    categoria = datos.get('categoria_id')
    precio_raw = datos.get('precio')

    campos = (
        clave,
        nombre,
        descripcion,
        unidad,
        imagen
    )

    if any(not isinstance(x, str) for x in campos):
        return None, 'Los campos de texto no son válidos.'

    clave, nombre, descripcion, unidad, imagen = (
        x.strip() for x in campos
    )

    if not (
        1 <= len(clave) <= 20
        and 1 <= len(nombre) <= 150
        and len(descripcion) <= 1000
        and 1 <= len(unidad) <= 30
        and len(imagen) <= 500
    ):
        return None, 'Revisa los campos y sus longitudes.'

    if imagen and not imagen.startswith(
        ('https://', 'http://', '/images/')
    ):
        return None, (
            'La URL de imagen debe comenzar '
            'con http(s):// o /images/.'
        )

    try:

        if isinstance(categoria, bool):
            raise ValueError()

        categoria_id = int(categoria)

        if (
            categoria_id <= 0
            or str(categoria_id) != str(categoria).strip()
        ):
            raise ValueError()

        if isinstance(precio_raw, bool):
            raise ValueError()

        precio = Decimal(str(precio_raw))

        if (
            not precio.is_finite()
            or precio <= 0
            or precio > Decimal('99999999.99')
        ):
            raise ValueError()

        if precio != precio.quantize(Decimal('0.01')):
            raise ValueError()

    except (ValueError, TypeError, InvalidOperation):
        return None, 'Categoría o precio inválido.'

    return {
        'clave': clave,
        'categoria_id': categoria_id,
        'nombre': nombre,
        'descripcion': descripcion or None,
        'unidad': unidad,
        'precio': str(precio),
        'imagen_url': imagen or None
    }, None


# =========================================================
# CONSULTAR PRODUCTOS
# =========================================================

@productos_admin_bp.get('/')
@requiere_roles('administrador')
def listar_productos():

    try:

        filas = db.session.execute(text('''
            SELECT
                p.id,
                p.clave,
                p.categoria_id,
                p.nombre,
                p.descripcion,
                p.unidad,
                p.precio,
                p.imagen_url,
                p.activo

            FROM productos p

            ORDER BY p.nombre ASC, p.id ASC
        ''')).mappings().all()

        productos = []

        for fila in filas:

            productos.append({
                'id': fila['id'],
                'clave': fila['clave'],
                'categoria_id': fila['categoria_id'],
                'nombre': fila['nombre'],
                'descripcion': fila['descripcion'],
                'unidad': fila['unidad'],
                'precio': float(fila['precio']),
                'imagen_url': fila['imagen_url'],
                'activo': bool(fila['activo'])
            })

        return jsonify(
            status='ok',
            productos=productos,
            total=len(productos)
        ), 200

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            'No se pudieron consultar los productos'
        )

        return jsonify(
            status='error',
            message='No fue posible consultar los productos.'
        ), 500


# =========================================================
# CREAR PRODUCTO
# =========================================================

@productos_admin_bp.post('/')
@requiere_roles('administrador')
def crear_producto():

    datos = request.get_json(silent=True)

    valores, error = validar_producto(datos)

    if error:
        return jsonify(
            status='error',
            message=error
        ), 400

    try:

        resultado = db.session.execute(text('''
            INSERT INTO productos (
                clave,
                categoria_id,
                nombre,
                descripcion,
                unidad,
                precio,
                imagen_url,
                activo
            )
            VALUES (
                :clave,
                :categoria_id,
                :nombre,
                :descripcion,
                :unidad,
                :precio,
                :imagen_url,
                1
            )
        '''), valores)

        producto_id = resultado.lastrowid

        db.session.execute(text('''
            INSERT INTO inventario_productos (
                producto_id,
                existencia,
                reservado,
                ultima_actualizacion
            )
            VALUES (
                :producto_id,
                0,
                0,
                NOW()
            )
        '''), {
            'producto_id': producto_id
        })

        db.session.commit()

        return jsonify(
            status='ok',
            message='Producto registrado correctamente.',
            producto={
                'id': producto_id,
                'clave': valores['clave'],
                'nombre': valores['nombre']
            }
        ), 201

    except IntegrityError:

        db.session.rollback()

        return jsonify(
            status='error',
            message=(
                'La clave ya existe o la categoría '
                'indicada no es válida.'
            )
        ), 409

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            'No se pudo registrar un producto'
        )

        return jsonify(
            status='error',
            message='No fue posible registrar el producto.'
        ), 500


# =========================================================
# EDITAR PRODUCTO
# =========================================================

@productos_admin_bp.put('/<int:producto_id>')
@requiere_roles('administrador')
def editar_producto(producto_id):

    datos = request.get_json(silent=True)

    valores, error = validar_producto(datos)

    if error:
        return jsonify(
            status='error',
            message=error
        ), 400

    try:

        producto = db.session.execute(text('''
            SELECT id
            FROM productos
            WHERE id = :id
            FOR UPDATE
        '''), {
            'id': producto_id
        }).first()

        if producto is None:

            db.session.rollback()

            return jsonify(
                status='error',
                message='El producto no existe.'
            ), 404

        valores['id'] = producto_id

        db.session.execute(text('''
            UPDATE productos

            SET
                clave = :clave,
                categoria_id = :categoria_id,
                nombre = :nombre,
                descripcion = :descripcion,
                unidad = :unidad,
                precio = :precio,
                imagen_url = :imagen_url

            WHERE id = :id
        '''), valores)

        db.session.commit()

        return jsonify(
            status='ok',
            message='Producto actualizado correctamente.',
            producto={
                'id': producto_id,
                'clave': valores['clave'],
                'nombre': valores['nombre']
            }
        ), 200

    except IntegrityError:

        db.session.rollback()

        return jsonify(
            status='error',
            message=(
                'La clave ya existe o la categoría '
                'indicada no es válida.'
            )
        ), 409

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            'No se pudo actualizar el producto'
        )

        return jsonify(
            status='error',
            message='No fue posible actualizar el producto.'
        ), 500


# =========================================================
# ELIMINACIÓN LÓGICA
# =========================================================

@productos_admin_bp.delete('/<int:producto_id>')
@requiere_roles('administrador')
def eliminar_producto(producto_id):

    try:

        producto = db.session.execute(text('''
            SELECT id, nombre, activo

            FROM productos

            WHERE id = :id

            FOR UPDATE
        '''), {
            'id': producto_id
        }).mappings().first()

        if producto is None:

            db.session.rollback()

            return jsonify(
                status='error',
                message='El producto no existe.'
            ), 404

        if not producto['activo']:

            db.session.rollback()

            return jsonify(
                status='error',
                message='El producto ya se encuentra inactivo.'
            ), 409

        db.session.execute(text('''
            UPDATE productos

            SET activo = 0

            WHERE id = :id
        '''), {
            'id': producto_id
        })

        db.session.commit()

        return jsonify(
            status='ok',
            message='Producto desactivado correctamente.',
            producto={
                'id': producto_id,
                'nombre': producto['nombre'],
                'activo': False
            }
        ), 200

    except IntegrityError:

        db.session.rollback()

        return jsonify(
            status='error',
            message='No fue posible desactivar el producto.'
        ), 409

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            'No se pudo desactivar el producto'
        )

        return jsonify(
            status='error',
            message='Ocurrió un error al desactivar el producto.'
        ), 500


# =========================================================
# REACTIVAR PRODUCTO
# =========================================================

@productos_admin_bp.patch('/<int:producto_id>/reactivar')
@requiere_roles('administrador')
def reactivar_producto(producto_id):

    try:

        producto = db.session.execute(text('''
            SELECT id, nombre, activo

            FROM productos

            WHERE id = :id

            FOR UPDATE
        '''), {
            'id': producto_id
        }).mappings().first()

        if producto is None:

            db.session.rollback()

            return jsonify(
                status='error',
                message='El producto no existe.'
            ), 404

        if producto['activo']:

            db.session.rollback()

            return jsonify(
                status='error',
                message='El producto ya se encuentra activo.'
            ), 409

        db.session.execute(text('''
            UPDATE productos

            SET activo = 1

            WHERE id = :id
        '''), {
            'id': producto_id
        })

        db.session.commit()

        return jsonify(
            status='ok',
            message='Producto reactivado correctamente.',
            producto={
                'id': producto_id,
                'nombre': producto['nombre'],
                'activo': True
            }
        ), 200

    except Exception:

        db.session.rollback()

        current_app.logger.exception(
            'No se pudo reactivar el producto'
        )

        return jsonify(
            status='error',
            message='No fue posible reactivar el producto.'
        ), 500