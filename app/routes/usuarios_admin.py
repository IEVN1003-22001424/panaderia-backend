"""Usuarios administrativos mínimos para Panadería El Faro."""
from flask import Blueprint, jsonify, request, current_app, g
from sqlalchemy import text
from app.extensions import db
from app.utils.permisos import requiere_roles

usuarios_admin_bp = Blueprint('usuarios_admin', __name__, url_prefix='/api/usuarios-admin')


def _formatear(fila):
    return {
        'id': int(fila['id']),
        'nombre': fila['nombre'],
        'apellidos': fila['apellidos'],
        'correo': fila['correo'],
        'activo': bool(fila['activo']),
        'roles': fila['roles'].split(',') if fila['roles'] else [],
        'fecha_registro': fila['fecha_registro'].isoformat() if fila['fecha_registro'] else None,
    }


@usuarios_admin_bp.get('/')
@requiere_roles('administrador')
def listar_usuarios_admin():
    try:
        filas = db.session.execute(text('''
            SELECT u.id, u.nombre, u.apellidos, u.correo, u.activo, u.fecha_registro,
                   GROUP_CONCAT(DISTINCT r.nombre ORDER BY r.nombre SEPARATOR ',') AS roles
            FROM usuarios u
            LEFT JOIN usuarios_roles ur ON ur.usuario_id = u.id
            LEFT JOIN roles r ON r.id = ur.rol_id
            GROUP BY u.id, u.nombre, u.apellidos, u.correo, u.activo, u.fecha_registro
            ORDER BY u.id DESC
        ''')).mappings().all()
        return jsonify(status='ok', usuarios=[_formatear(f) for f in filas]), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al listar usuarios')
        return jsonify(status='error', message='No se pudo consultar el listado de usuarios.'), 500


@usuarios_admin_bp.patch('/<int:usuario_id>/estado')
@requiere_roles('administrador')
def cambiar_estado_usuario(usuario_id):
    datos = request.get_json(silent=True)
    if not isinstance(datos, dict) or type(datos.get('activo')) is not bool:
        return jsonify(status='error', message='Envía {"activo": true} o {"activo": false}.'), 400

    activo = datos['activo']
    try:
        # No permitir que el administrador se bloquee a sí mismo.
        if usuario_id == int(g.usuario_actual.id):
            return jsonify(status='error', message='No puedes cambiar el estado de tu propia cuenta.'), 409

        usuario = db.session.execute(text('''
            SELECT id, activo FROM usuarios WHERE id = :id FOR UPDATE
        '''), {'id': usuario_id}).mappings().first()
        if usuario is None:
            db.session.rollback()
            return jsonify(status='error', message='El usuario no existe.'), 404

        es_admin = db.session.execute(text('''
            SELECT COUNT(*) FROM usuarios_roles ur
            INNER JOIN roles r ON r.id = ur.rol_id
            WHERE ur.usuario_id = :id AND r.nombre = 'administrador'
        '''), {'id': usuario_id}).scalar_one() > 0
        if es_admin:
            db.session.rollback()
            return jsonify(status='error', message='Las cuentas administradoras no se modifican desde este módulo.'), 409

        db.session.execute(text('''
            UPDATE usuarios SET activo = :activo WHERE id = :id
        '''), {'activo': 1 if activo else 0, 'id': usuario_id})
        db.session.commit()
        return jsonify(status='ok', message='Estado actualizado correctamente.', usuario={'id': usuario_id, 'activo': activo}), 200
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Error al cambiar el estado de usuario')
        return jsonify(status='error', message='No se pudo cambiar el estado del usuario.'), 500
