"""Registro básico de recetas para Panadería El Faro (práctica escolar)."""
from decimal import Decimal, InvalidOperation
from flask import Blueprint, request, jsonify, current_app
from sqlalchemy import text, inspect
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.utils.permisos import requiere_roles

recetas_admin_bp = Blueprint('recetas_admin', __name__, url_prefix='/api/recetas-admin')


def entero_positivo(v):
    return type(v) is int and v > 0


@recetas_admin_bp.post('/')
@requiere_roles('administrador')
def crear_receta():
    datos = request.get_json(silent=True)
    if not isinstance(datos, dict):
        return jsonify(status='error', message='Se requiere JSON válido.'), 400
    producto_id = datos.get('producto_id')
    rendimiento = datos.get('rendimiento')
    ingredientes = datos.get('ingredientes')
    if not entero_positivo(producto_id) or not entero_positivo(rendimiento) or rendimiento > 1000000:
        return jsonify(status='error', message='Producto y rendimiento deben ser enteros positivos.'), 400
    if not isinstance(ingredientes, list) or not 1 <= len(ingredientes) <= 40:
        return jsonify(status='error', message='Agrega entre 1 y 40 ingredientes.'), 400
    cantidades = []
    ids = set()
    for item in ingredientes:
        if not isinstance(item, dict) or not entero_positivo(item.get('insumo_id')):
            return jsonify(status='error', message='Insumo inválido.'), 400
        if item['insumo_id'] in ids:
            return jsonify(status='error', message='No repitas ingredientes.'), 400
        ids.add(item['insumo_id'])
        try:
            cantidad = Decimal(str(item.get('cantidad')))
            if not cantidad.is_finite() or cantidad <= 0 or cantidad > 999999 or cantidad.as_tuple().exponent < -4:
                raise ValueError()
        except (InvalidOperation, ValueError, TypeError):
            return jsonify(status='error', message='Las cantidades deben ser positivas y tener máximo 4 decimales.'), 400
        cantidades.append((item['insumo_id'], cantidad))

    try:
        producto = db.session.execute(text('''
            SELECT id, nombre, unidad FROM productos WHERE id=:id AND activo=1 FOR UPDATE
        '''), {'id': producto_id}).mappings().first()
        if not producto:
            db.session.rollback()
            return jsonify(status='error', message='El producto no existe o está inactivo.'), 404

        # La versión activa ya disponible debe usarse para producir; no se sobrescribe.
        activa = db.session.execute(text('''
            SELECT id FROM recetas WHERE producto_id=:id AND activa=1 LIMIT 1
        '''), {'id': producto_id}).scalar_one_or_none()
        if activa is not None:
            db.session.rollback()
            return jsonify(status='error', message='Este producto ya tiene una receta activa.'), 409

        insumos = db.session.execute(text('''
            SELECT id FROM insumos WHERE id IN :ids AND activo=1
        ''' ).bindparams(__import__('sqlalchemy').bindparam('ids', expanding=True)),
            {'ids': list(ids)}).scalars().all()
        if set(insumos) != ids:
            db.session.rollback()
            return jsonify(status='error', message='Hay ingredientes inexistentes o inactivos.'), 400

        # Se utilizan únicamente columnas existentes en la BD; evita exigir
        # migraciones adicionales para columnas opcionales de recetas.
        campos = {col['name'] for col in inspect(db.engine).get_columns('recetas')}
        valores = {'producto_id': producto_id, 'rendimiento': rendimiento, 'activa': 1}
        if 'version' in campos:
            valores['version'] = db.session.execute(text('''
                SELECT COALESCE(MAX(version),0)+1 FROM recetas WHERE producto_id=:id
            '''), {'id': producto_id}).scalar_one()
        if 'unidad' in campos:
            valores['unidad'] = producto['unidad'] or 'pieza'
        if 'gastos_indirectos' in campos:
            valores['gastos_indirectos'] = 0
        if 'nombre' in campos:
            valores['nombre'] = producto['nombre']
        if 'descripcion' in campos:
            valores['descripcion'] = ''
        if 'instrucciones' in campos:
            valores['instrucciones'] = datos.get('instrucciones', '')[:2000]
        if 'procedimiento' in campos:
            valores['procedimiento'] = datos.get('instrucciones', '')[:2000]
        if 'fecha_creacion' in campos:
            valores['fecha_creacion'] = db.session.execute(text('SELECT NOW()')).scalar_one()
        if 'fecha_registro' in campos:
            valores['fecha_registro'] = db.session.execute(text('SELECT NOW()')).scalar_one()

        columnas = ', '.join(valores)
        marcadores = ', '.join(':'+c for c in valores)
        creacion = db.session.execute(text(f'INSERT INTO recetas ({columnas}) VALUES ({marcadores})'), valores)
        receta_id = creacion.lastrowid
        for insumo_id, cantidad in cantidades:
            db.session.execute(text('''
                INSERT INTO receta_detalle (receta_id, insumo_id, cantidad)
                VALUES (:receta, :insumo, :cantidad)
            '''), {'receta': receta_id, 'insumo': insumo_id, 'cantidad': str(cantidad)})
        db.session.commit()
        return jsonify(status='ok', message='Receta registrada. Ya puedes usarla en Producción.', receta_id=receta_id), 201
    except IntegrityError:
        db.session.rollback()
        current_app.logger.exception('Integridad al crear receta')
        return jsonify(status='error', message='No se pudo guardar la receta. Revisa las columnas obligatorias de tu tabla recetas.'), 409
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al crear receta')
        return jsonify(status='error', message='No se pudo registrar la receta.'), 500


@recetas_admin_bp.get('/opciones')
@requiere_roles('administrador', 'panadero')
def opciones_receta():
    try:
        productos = db.session.execute(text('''
            SELECT id, nombre, unidad FROM productos WHERE activo=1 ORDER BY nombre
        ''')).mappings().all()
        insumos = db.session.execute(text('''
            SELECT id, nombre FROM insumos WHERE activo=1 ORDER BY nombre
        ''')).mappings().all()
        return jsonify(status='ok', productos=[dict(p) for p in productos], insumos=[dict(i) for i in insumos]), 200
    except Exception:
        current_app.logger.exception('Opciones de recetas')
        return jsonify(status='error', message='No se pudieron consultar productos e ingredientes.'), 500


@recetas_admin_bp.get('/')
@requiere_roles('administrador', 'panadero')
def listar_recetas_admin():
    try:
        campos = {col['name'] for col in inspect(db.engine).get_columns('recetas')}
        version = 'r.version' if 'version' in campos else '1'
        filas = db.session.execute(text(f'''
            SELECT r.id, r.producto_id, p.nombre AS producto,
                   r.rendimiento, r.activa, {version} AS version,
                   (SELECT COUNT(*) FROM receta_detalle rd WHERE rd.receta_id=r.id) AS ingredientes
            FROM recetas r
            JOIN productos p ON p.id=r.producto_id
            ORDER BY p.nombre, r.id DESC
        ''')).mappings().all()
        return jsonify(status='ok', recetas=[{
            'id': x['id'], 'producto_id': x['producto_id'], 'producto': x['producto'],
            'rendimiento': float(x['rendimiento']), 'activa': bool(x['activa']),
            'version': x['version'], 'ingredientes': x['ingredientes']
        } for x in filas]), 200
    except Exception:
        current_app.logger.exception('Listado recetas')
        return jsonify(status='error', message='No se pudieron consultar las recetas.'), 500


@recetas_admin_bp.get('/<int:receta_id>')
@requiere_roles('administrador', 'panadero')
def detalle_receta_admin(receta_id):
    try:
        receta = db.session.execute(text('''
            SELECT r.id, r.producto_id, p.nombre AS producto,
                   p.unidad, r.rendimiento, r.activa
            FROM recetas r JOIN productos p ON p.id=r.producto_id
            WHERE r.id=:id
        '''), {'id': receta_id}).mappings().first()
        if not receta:
            return jsonify(status='error', message='No se encontró la receta.'), 404
        campos = {col['name'] for col in inspect(db.engine).get_columns('recetas')}
        columna_guia = next((c for c in ('instrucciones', 'procedimiento', 'descripcion') if c in campos), None)
        texto_guia = db.session.execute(text(f'SELECT {columna_guia} FROM recetas WHERE id=:id'), {'id': receta_id}).scalar_one() if columna_guia else None
        ingredientes = db.session.execute(text('''
            SELECT rd.insumo_id, i.nombre AS ingrediente, rd.cantidad
            FROM receta_detalle rd JOIN insumos i ON i.id=rd.insumo_id
            WHERE rd.receta_id=:id ORDER BY i.nombre
        '''), {'id': receta_id}).mappings().all()
        return jsonify(status='ok', receta={
            'id': receta['id'], 'producto_id': receta['producto_id'],
            'producto': receta['producto'], 'unidad': receta['unidad'],
            'rendimiento': float(receta['rendimiento']), 'activa': bool(receta['activa']),
            'instrucciones': texto_guia or '',
            'ingredientes': [{ 'insumo_id': i['insumo_id'], 'ingrediente': i['ingrediente'],
                               'cantidad': float(i['cantidad']) } for i in ingredientes]
        }), 200
    except Exception:
        current_app.logger.exception('Detalle receta')
        return jsonify(status='error', message='No se pudo consultar la receta.'), 500
