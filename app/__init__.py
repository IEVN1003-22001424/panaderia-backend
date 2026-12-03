
import os

from flask import Flask, jsonify
from flask_cors import CORS
from dotenv import load_dotenv
from sqlalchemy import text
from urllib.parse import quote_plus
from datetime import timedelta

from app.extensions import db, jwt


def create_app():

    load_dotenv()

    app = Flask(__name__)

    # ==================================================
    # CONFIGURACIÓN DE MYSQL
    # ==================================================

    db_host = os.getenv("DB_HOST", "127.0.0.1")
    db_port = os.getenv("DB_PORT", "3306")
    db_name = os.getenv("DB_NAME", "panaderia_el_faro")
    db_user = os.getenv("DB_USER", "root")
    db_password = quote_plus(os.getenv("DB_PASSWORD", ""))

    # Detectar si se debe utilizar conexión SSL/TLS
    db_ssl = os.getenv("DB_SSL", "false").lower() == "true"

    # Construir conexión SQLAlchemy
    database_uri = (
        f"mysql+pymysql://{db_user}:{db_password}"
        f"@{db_host}:{db_port}/{db_name}?charset=utf8mb4"
    )

    app.config["SQLALCHEMY_DATABASE_URI"] = database_uri

    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    # Configurar TLS para Enzonic
    if db_ssl:
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
            "connect_args": {
                "ssl": {}
            }
        }

    # ==================================================
    # CONFIGURACIÓN JWT
    # ==================================================

    app.config["JWT_SECRET_KEY"] = os.environ["JWT_SECRET_KEY"]

    app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(
        minutes=30
    )

    app.config["JWT_TOKEN_LOCATION"] = ["headers"]

    # ==================================================
    # INICIALIZAR EXTENSIONES
    # ==================================================

    db.init_app(app)

    jwt.init_app(app)
    # ==================================================
    # CONFIGURACIÓN CORS
    # ==================================================

    CORS(
        app,
        resources={
            r"/api/*": {
                "origins": [
                    "http://localhost:4200",
                    "http://127.0.0.1:4200",
                    "https://panaderia-el-faro.vercel.app",
                    r"https://panaderia-el-faro-.*\.vercel\.app"
                ]
            }
        },
        methods=[
            "GET",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
            "OPTIONS"
        ],
        allow_headers=[
            "Content-Type",
            "Authorization"
        ],
        supports_credentials=False,
        always_send=True
    )

    # ==================================================
    # VERIFICAR QUE FLASK FUNCIONA
    # ==================================================

    @app.get("/api/health")
    def health():

        return jsonify({
            "status": "ok",
            "message": "API Panaderia El Faro funcionando"
        }), 200

    # ==================================================
    # VERIFICAR CONEXIÓN A MYSQL
    # ==================================================

    @app.get("/api/health/database")
    def database_health():

        try:
            resultado = db.session.execute(
                text("SELECT DATABASE() AS nombre")
            ).mappings().first()

            return jsonify({
                "status": "ok",
                "message": "Conexion exitosa con MySQL",
                "database": resultado["nombre"]
            }), 200

        except Exception:
            app.logger.exception("Error de conexion con MySQL")

            return jsonify({
                "status": "error",
                "message": "No se pudo conectar con la base de datos"
            }), 503

    # ==================================================
    # PROBAR CONSULTA DE PRODUCTOS
    # ==================================================

    @app.get("/api/test/productos")
    def test_productos():

        try:
            resultado = db.session.execute(
                text("""
                    SELECT
                        clave,
                        nombre,
                        precio,
                        unidad,
                        activo
                    FROM productos
                    ORDER BY clave
                """)
            ).mappings().all()

            productos = []

            for producto in resultado:
                productos.append({
                    "clave": producto["clave"],
                    "nombre": producto["nombre"],
                    "precio": float(producto["precio"]),
                    "unidad": producto["unidad"],
                    "activo": bool(producto["activo"])
                })

            return jsonify({
                "status": "ok",
                "total": len(productos),
                "productos": productos
            }), 200

        except Exception:
            app.logger.exception("Error al consultar productos")

            return jsonify({
                "status": "error",
                "message": "No se pudieron consultar los productos"
            }), 500

    # ==================================================
    # IMPORTAR MODELOS
    # ==================================================

    from app import models

    # ==================================================
    # REGISTRAR RUTAS
    # ==================================================

    from app.routes.productos import productos_bp
    from app.routes.insumos import insumos_bp

    app.register_blueprint(productos_bp)
    app.register_blueprint(insumos_bp)

    from app.routes.inventarios import inventarios_bp

    app.register_blueprint(inventarios_bp)

    from app.commands.inventario_demo import registrar_comandos

    registrar_comandos(app)

    from app.routes.recetas import recetas_bp

    app.register_blueprint(recetas_bp)

    from app.commands.insumos_demo import registrar_comandos_insumos

    registrar_comandos_insumos(app)

    from app.routes.auth import auth_bp

    app.register_blueprint(auth_bp)

    from app.commands.crear_admin import registrar_comando_admin

    registrar_comando_admin(app)

    from app.routes.produccion import produccion_bp

    app.register_blueprint(produccion_bp)

    from app.routes.proveedores import proveedores_bp

    app.register_blueprint(proveedores_bp)

    from app.routes.compras import compras_bp

    app.register_blueprint(compras_bp)

    from app.routes.recepciones import recepciones_bp

    app.register_blueprint(recepciones_bp)

    from app.routes.ventas import ventas_bp

    app.register_blueprint(ventas_bp)

    from app.routes.devoluciones import devoluciones_bp

    app.register_blueprint(devoluciones_bp)

    from app.routes.reembolsos import reembolsos_bp

    app.register_blueprint(reembolsos_bp)

    from app.routes.cortes_caja import cortes_caja_bp

    app.register_blueprint(cortes_caja_bp)

    from app.routes.productos_admin import productos_admin_bp

    app.register_blueprint(productos_admin_bp)

    from app.routes.recetas_admin import recetas_admin_bp

    app.register_blueprint(recetas_admin_bp)

    from app.routes.tienda_publica import tienda_publica_bp

    app.register_blueprint(tienda_publica_bp)

    from app.routes.clientes_web import clientes_web_bp

    app.register_blueprint(clientes_web_bp)

    from app.routes.pedidos_web_admin import pedidos_web_admin_bp

    app.register_blueprint(pedidos_web_admin_bp)

    from app.routes.usuarios_admin import usuarios_admin_bp

    app.register_blueprint(usuarios_admin_bp)

    from app.routes.costos_precios import costos_precios_bp

    app.register_blueprint(costos_precios_bp)

    from app.routes.dashboard_admin import dashboard_admin_bp

    app.register_blueprint(dashboard_admin_bp)

    from app.routes.reportes_admin import reportes_admin_bp

    app.register_blueprint(reportes_admin_bp)

    return app
