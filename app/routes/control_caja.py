
from datetime import date

from sqlalchemy import text

from app.extensions import db

from app.utils.control_caja import (
    bloquear_caja_hoy,
    CajaCerradaError
)


class CajaCerradaError(Exception):
    """La fecha no admite movimientos financieros."""


class CajaControlError(Exception):
    """Error de integridad del control de caja."""


def bloquear_dia_caja(fecha):
    """
    Crea si es necesario y bloquea el control
    diario de caja dentro de la transacción actual.

    NO realiza commit ni rollback.

    El código que llama a esta función debe
    conservar la misma sesión y transacción
    hasta terminar la operación financiera.
    """

    if not isinstance(fecha, date):
        raise ValueError(
            "La fecha debe ser un objeto date."
        )

    # Garantizar que exista una fila por fecha.
    # La clave primaria impide duplicados.
    db.session.execute(
        text("""
            INSERT INTO caja_control_dias (
                fecha,
                estado
            )
            VALUES (
                :fecha,
                'abierta'
            )
            ON DUPLICATE KEY UPDATE
                fecha = fecha
        """),
        {"fecha": fecha}
    )

    # Bloqueo exclusivo hasta commit o rollback.
    control = db.session.execute(
        text("""
            SELECT
                fecha,
                estado,
                corte_id
            FROM caja_control_dias
            WHERE fecha = :fecha
            FOR UPDATE
        """),
        {"fecha": fecha}
    ).mappings().first()

    if control is None:
        raise CajaControlError(
            "No se encontró el control de caja."
        )

    # Protección adicional contra inconsistencias:
    # un día con corte registrado no debe operar
    # aunque su estado estuviera mal configurado.
    corte_existente = db.session.execute(
        text("""
            SELECT id
            FROM cortes_caja
            WHERE fecha_corte = :fecha
            LIMIT 1
        """),
        {"fecha": fecha}
    ).scalar_one_or_none()

    if (
        control["estado"] != "abierta"
        or control["corte_id"] is not None
        or corte_existente is not None
    ):
        raise CajaCerradaError(
            "La caja de esta fecha ya está cerrada."
        )

    return {
        "fecha": control["fecha"].isoformat(),
        "estado": control["estado"],
        "corte_id": control["corte_id"]
    }


def bloquear_caja_hoy():
    """
    Obtiene la fecha de MySQL y bloquea
    la caja correspondiente a ese día.

    Se utiliza para operaciones realizadas
    en el momento actual.
    """

    hoy = db.session.execute(
        text("SELECT CURRENT_DATE()")
    ).scalar_one()

    return bloquear_dia_caja(hoy)


