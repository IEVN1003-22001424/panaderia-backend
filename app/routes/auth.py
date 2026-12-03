
from app.utils.permisos import requiere_roles
from flask import g

from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import (
    create_access_token,
    jwt_required,
    get_jwt_identity
)

from app.extensions import db
from app.models import Usuario


auth_bp = Blueprint(
    "auth",
    __name__,
    url_prefix="/api/auth"
)


@auth_bp.post("/login")
def login():

    datos = request.get_json(silent=True)

    if not isinstance(datos, dict):
        return jsonify({
            "status": "error",
            "message": "Se requiere un JSON válido"
        }), 400

    correo = datos.get("correo")
    password = datos.get("password")

    if not isinstance(correo, str) or not isinstance(password, str):
        return jsonify({
            "status": "error",
            "message": "Correo y contraseña requeridos"
        }), 400

    correo = correo.strip().lower()

    if not correo or not password:
        return jsonify({
            "status": "error",
            "message": "Correo y contraseña requeridos"
        }), 400

    try:
        usuario = db.session.execute(
            db.select(Usuario).filter_by(correo=correo)
        ).scalar_one_or_none()

        if (
            usuario is None
            or not usuario.activo
            or not usuario.verificar_password(password)
        ):
            return jsonify({
                "status": "error",
                "message": "Credenciales incorrectas"
            }), 401

        token = create_access_token(
            identity=str(usuario.id)
        )

        return jsonify({
            "status": "ok",
            "access_token": token,
            "token_type": "Bearer",
            "usuario": usuario.to_dict()
        }), 200

    except Exception:
        current_app.logger.exception(
            "Error al iniciar sesión"
        )

        return jsonify({
            "status": "error",
            "message": "No se pudo iniciar sesión"
        }), 500


@auth_bp.get("/me")
@jwt_required()
def obtener_perfil():

    usuario_id = int(get_jwt_identity())

    usuario = db.session.get(Usuario, usuario_id)

    if usuario is None or not usuario.activo:
        return jsonify({
            "status": "error",
            "message": "Usuario no autorizado"
        }), 401

    return jsonify({
        "status": "ok",
        "usuario": usuario.to_dict()
    }), 200


@auth_bp.get("/verificar-produccion")
@requiere_roles("administrador", "produccion")
def verificar_acceso_produccion():

    usuario = g.usuario_actual

    return jsonify({
        "status": "ok",
        "message": "Acceso autorizado al módulo de producción",
        "usuario": {
            "id": usuario.id,
            "nombre": usuario.nombre,
            "roles": [
                rol.nombre for rol in usuario.roles
            ]
        }
    }), 200
