
from app.extensions import db
from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)


usuarios_roles = db.Table(
    "usuarios_roles",

    db.Column(
        "usuario_id",
        db.Integer,
        db.ForeignKey("usuarios.id"),
        primary_key=True
    ),

    db.Column(
        "rol_id",
        db.Integer,
        db.ForeignKey("roles.id"),
        primary_key=True
    )
)


class Rol(db.Model):
    __tablename__ = "roles"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(50), nullable=False, unique=True)
    descripcion = db.Column(db.String(255))


class Usuario(db.Model):
    __tablename__ = "usuarios"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    apellidos = db.Column(db.String(150))
    correo = db.Column(db.String(150), nullable=False, unique=True)

    password_hash = db.Column(
        db.String(255),
        nullable=False
    )

    activo = db.Column(db.Boolean, nullable=False, default=True)
    fecha_registro = db.Column(db.DateTime)

    roles = db.relationship(
        "Rol",
        secondary=usuarios_roles,
        lazy="selectin"
    )

    def establecer_password(self, password):
        self.password_hash = generate_password_hash(password)

    def verificar_password(self, password):
        return check_password_hash(
            self.password_hash,
            password
        )

    def tiene_rol(self, nombre):
        return any(
            rol.nombre == nombre for rol in self.roles
        )

    def to_dict(self):
        return {
            "id": self.id,
            "nombre": self.nombre,
            "apellidos": self.apellidos,
            "correo": self.correo,
            "activo": self.activo,
            "roles": [
                rol.nombre for rol in self.roles
            ]
        }
