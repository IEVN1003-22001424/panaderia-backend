
from app.extensions import db


class UnidadMedida(db.Model):
    __tablename__ = "unidades_medida"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(50), nullable=False)
    abreviatura = db.Column(db.String(15), nullable=False)


class Insumo(db.Model):
    __tablename__ = "insumos"

    id = db.Column(db.Integer, primary_key=True)

    nombre = db.Column(db.String(150), nullable=False)

    unidad_id = db.Column(
        db.Integer,
        db.ForeignKey("unidades_medida.id"),
        nullable=False
    )

    costo_referencia = db.Column(
        db.Numeric(12, 4),
        nullable=False,
        default=0
    )

    activo = db.Column(db.Boolean, default=True)

    unidad_medida = db.relationship("UnidadMedida")

    def to_dict(self):
        return {
            "id": self.id,
            "nombre": self.nombre,
            "unidad": (
                self.unidad_medida.abreviatura
                if self.unidad_medida else None
            ),
            "costo_referencia": float(
                self.costo_referencia
            ),
            "activo": bool(self.activo)
        }
