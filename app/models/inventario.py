from app.extensions import db


class InventarioProducto(db.Model):
    __tablename__ = "inventario_productos"

    id = db.Column(db.Integer, primary_key=True)

    producto_id = db.Column(
        db.Integer,
        db.ForeignKey("productos.id"),
        nullable=False,
        unique=True
    )

    existencia = db.Column(
        db.Numeric(14, 3),
        nullable=False,
        default=0
    )

    reservado = db.Column(
        db.Numeric(14, 3),
        nullable=False,
        default=0
    )

    ultima_actualizacion = db.Column(db.DateTime)

    producto = db.relationship("Producto")

    def to_dict(self):
        existencia = self.existencia or 0
        reservado = self.reservado or 0

        return {
            "producto_id": self.producto_id,
            "clave": self.producto.clave,
            "nombre": self.producto.nombre,
            "unidad": self.producto.unidad,
            "existencia": float(existencia),
            "reservado": float(reservado),
            "disponible": float(existencia - reservado)
        }