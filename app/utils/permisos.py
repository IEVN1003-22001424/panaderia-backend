
from functools import wraps

from flask import jsonify, g
from flask_jwt_extended import (
    jwt_required,
    get_jwt_identity
)

from app.extensions import db
from app.models.usuario import Usuario


def requiere_roles(*roles_permitidos):

    def decorador(funcion):

        @wraps(funcion)
        @jwt_required()
        def funcion_protegida(*args, **kwargs):

            identidad = get_jwt_identity()

            try:
                usuario_id = int(identidad)
            except (TypeError, ValueError):
                return jsonify({
                    "status": "error",
                    "message": "Identidad de usuario inválida"
                }), 401

            usuario = db.session.get(
                Usuario,
                usuario_id
            )

            if usuario is None or not usuario.activo:
                return jsonify({
                    "status": "error",
                    "message": "Usuario no autorizado"
                }), 401

            autorizado = any(
                usuario.tiene_rol(rol)
                for rol in roles_permitidos
            )

            if not autorizado:
                return jsonify({
                    "status": "error",
                    "message": "No tienes permisos para esta operación"
                }), 403

            # Disponible durante la petición actual.
            g.usuario_actual = usuario

            return funcion(*args, **kwargs)

        return funcion_protegida

    return decorador
