
import click
from sqlalchemy import text

from app.extensions import db


INSUMOS_DEMO = {
    "Harina de trigo": 100,
    "Azúcar": 30,
    "Levadura": 5,
    "Sal": 10,
    "Grasa / manteca": 20,
    "Huevo": 200,
    "Leche": 40,
    "Aceite": 20,
    "Cobertura / relleno": 10,
    "Vainilla": 5,
    "Caja para pasticeta": 100,
    "Agua": 200
}


def registrar_comandos_insumos(app):

    @app.cli.command("cargar-insumos-demo")
    def cargar_insumos_demo():

        try:
            # Toda la carga se ejecuta como una transacción.
            with db.session.begin():

                # Impedir repetir esta carga inicial.
                registros = db.session.execute(
                    text("""
                        SELECT COUNT(*)
                        FROM movimientos_inventario
                        WHERE referencia_tipo = 'demo_insumos_inicial'
                    """)
                ).scalar_one()

                if registros > 0:
                    raise ValueError(
                        "La carga de insumos ya fue ejecutada."
                    )

                for nombre, cantidad in INSUMOS_DEMO.items():

                    inventario = db.session.execute(
                        text("""
                            SELECT
                                inv.id,
                                inv.insumo_id,
                                inv.existencia,
                                inv.reservado
                            FROM inventario_insumos inv
                            INNER JOIN insumos i
                                ON i.id = inv.insumo_id
                            WHERE i.nombre = :nombre
                            FOR UPDATE
                        """),
                        {"nombre": nombre}
                    ).mappings().all()

                    if len(inventario) != 1:
                        raise ValueError(
                            f"Se esperaba un único insumo: {nombre}"
                        )

                    registro = inventario[0]

                    anterior = registro["existencia"]

                    if anterior != 0 or registro["reservado"] != 0:
                        raise ValueError(
                            f"{nombre} ya tiene existencia "
                            "o reservas registradas."
                        )

                    nuevo = anterior + cantidad

                    db.session.execute(
                        text("""
                            UPDATE inventario_insumos
                            SET existencia = :nuevo
                            WHERE id = :inventario_id
                        """),
                        {
                            "nuevo": nuevo,
                            "inventario_id": registro["id"]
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
                                referencia_tipo,
                                observaciones
                            )
                            VALUES (
                                'insumo',
                                :insumo_id,
                                'entrada',
                                'Inventario inicial',
                                :cantidad,
                                :anterior,
                                :nuevo,
                                'demo_insumos_inicial',
                                'Carga inicial academica de insumos'
                            )
                        """),
                        {
                            "insumo_id": registro["insumo_id"],
                            "cantidad": cantidad,
                            "anterior": anterior,
                            "nuevo": nuevo
                        }
                    )

            click.echo(
                "Inventario inicial de insumos registrado."
            )

            for nombre, cantidad in INSUMOS_DEMO.items():
                click.echo(f"{nombre}: +{cantidad}")

        except Exception as error:
            db.session.rollback()
            raise click.ClickException(str(error)) from error
