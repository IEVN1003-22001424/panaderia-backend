
from app.extensions import db


class Categoria(db.Model):
    __tablename__ = "categorias"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)
    descripcion = db.Column(db.String(255))
    activo = db.Column(db.Boolean, default=True)


class Producto(db.Model):
    __tablename__ = "productos"

    id = db.Column(db.Integer, primary_key=True)
    clave = db.Column(db.String(20), nullable=False, unique=True)

    categoria_id = db.Column(
        db.Integer,
        db.ForeignKey("categorias.id")
    )

    nombre = db.Column(db.String(150), nullable=False)
    descripcion = db.Column(db.Text)
    unidad = db.Column(db.String(30), nullable=False)
    precio = db.Column(db.Numeric(10, 2), nullable=False)
    imagen_url = db.Column(db.String(500))
    activo = db.Column(db.Boolean, default=True)

    fecha_creacion = db.Column(db.DateTime)

    categoria = db.relationship("Categoria")

    def to_dict(self):
        return {
            "id": self.id,
            "clave": self.clave,
            "nombre": self.nombre,
            "descripcion": self.descripcion,
            "unidad": self.unidad,
            "precio": float(self.precio),
            "imagen_url": self.imagen_url,
            "activo": bool(self.activo),
            "categoria": (
                self.categoria.nombre
                if self.categoria else None
            )
        }
