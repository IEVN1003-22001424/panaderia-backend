
import click

from app.extensions import db
from app.models import Usuario, Rol


def registrar_comando_admin(app):

    @app.cli.command("crear-admin")
    @click.option(
        "--correo",
        prompt=True,
        help="Correo del administrador"
    )
    @click.option(
        "--nombre",
        prompt=True,
        help="Nombre del administrador"
    )
    @click.password_option(
        prompt="Contraseña",
        confirmation_prompt=True
    )
    def crear_admin(correo, nombre, password):

        correo = correo.strip().lower()
        nombre = nombre.strip()

        if not correo or "@" not in correo:
            raise click.ClickException(
                "Correo electrónico no válido."
            )

        if not nombre:
            raise click.ClickException(
                "El nombre es obligatorio."
            )

        if len(password) < 12:
            raise click.ClickException(
                "La contraseña debe tener al menos 12 caracteres."
            )

        try:
            rol = db.session.execute(
                db.select(Rol).filter_by(
                    nombre="administrador"
                )
            ).scalar_one_or_none()

            if rol is None:
                raise ValueError(
                    "No existe el rol administrador."
                )

            existente = db.session.execute(
                db.select(Usuario).filter_by(correo=correo)
            ).scalar_one_or_none()

            if existente:
                raise ValueError(
                    "Ya existe un usuario con ese correo."
                )

            usuario = Usuario(
                nombre=nombre,
                correo=correo,
                activo=True
            )

            usuario.establecer_password(password)
            usuario.roles.append(rol)

            db.session.add(usuario)
            db.session.commit()

            click.echo(
                "Administrador creado correctamente."
            )

        except Exception as error:
            db.session.rollback()
            raise click.ClickException(str(error)) from error
