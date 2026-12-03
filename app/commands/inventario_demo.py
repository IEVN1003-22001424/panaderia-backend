
import click
from sqlalchemy import text

from app.extensions import db


STOCK_DEMO = {
    "P01": 100,
    "P02": 50,
    "P03": 30,
    "P04": 40,
    "P05": 20
}


def registrar_comandos(app):

    @app.cli.command("cargar-inventario-demo")
    def cargar_inventario_demo():

        try:
            with db.session.begin():

                # Evitar ejecutar dos veces la carga
                registros = db.session.execute(
                    text("""
                        SELECT COUNT(*)
                        FROM movimientos_inventario
                        WHERE referencia_tipo = 'demo_inicial'
                    """)
                ).scalar_one()

                if registros > 0:
                    raise ValueError(
                        "La carga inicial ya fue ejecutada."
                    )

                for clave, cantidad in STOCK_DEMO.items():

                    # Bloquear el saldo durante la operación
                    inventario = db.session.execute(
                        text("""
                            SELECT
                                inv.id,
                                inv.existencia,
                                inv.reservado,
                                p.id AS producto_id
                            FROM inventario_productos inv
                            INNER JOIN productos p
                                ON p.id = inv.producto_id
                            WHERE p.clave = :clave
                            FOR UPDATE
                        """),
                        {"clave": clave}
                    ).mappings().first()

                    if inventario is None:
                        raise ValueError(
                            f"No existe inventario para {clave}"
                        )

                    anterior = inventario["existencia"]

                    # No sobrescribir inventario existente
                    if anterior != 0 or inventario["reservado"] != 0:
                        raise ValueError(
                            f"{clave} ya tiene existencias "
                            "o reservas registradas."
                        )

                    nuevo = anterior + cantidad

                    # Actualizar saldo
                    db.session.execute(
                        text("""
                            UPDATE inventario_productos
                            SET existencia = :nuevo
                            WHERE id = :inventario_id
                        """),
                        {
                            "nuevo": nuevo,
                            "inventario_id": inventario["id"]
                        }
                    )

                    # Registrar movimiento auditable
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
                                referencia_tipo,
                                observaciones
                            )
                            VALUES (
                                'producto',
                                :producto_id,
                                'entrada',
                                'Inventario inicial',
                                :cantidad,
                                :anterior,
                                :nuevo,
                                'demo_inicial',
                                'Carga local de demostracion'
                            )
                        """),
                        {
                            "producto_id": inventario["producto_id"],
                            "cantidad": cantidad,
                            "anterior": anterior,
                            "nuevo": nuevo
                        }
                    )

            click.echo(
                "Inventario de demostracion registrado correctamente."
            )

            for clave, cantidad in STOCK_DEMO.items():
                click.echo(f"{clave}: +{cantidad} unidades")

        except Exception as error:
            db.session.rollback()
            raise click.ClickException(str(error)) from error
