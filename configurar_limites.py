"""Configura límites académicos de los 12 insumos mediante el API Flask.
Ejecutar en una terminal del backend con `python configurar_limites.py`.
No modifica cantidades de inventario.
"""
from getpass import getpass
import unicodedata
import requests

BASE = "http://https://panaderia-backend-8h4o.onrender.com/api"
# Valores académicos de ejemplo (mínimo, máximo), en unidad del insumo.
LIMITES = {
    "harina": (15, 60),
    "azucar": (8, 25),
    "levadura": (1, 4),
    "sal": (2, 8),
    "grasa": (5, 15),
    "huevo": (40, 150),
    "leche": (10, 30),
    "aceite": (5, 15),
    "cobertura": (2, 8),
    "vainilla": (1, 4),
    "caja": (20, 80),
    "agua": (40, 150),
}


def normalizar(txt):
    s = unicodedata.normalize("NFKD", txt.lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def main():
    print("\nCONFIGURACIÓN DE LÍMITES DE ABASTECIMIENTO (datos de prueba)")
    correo = input("Correo administrador/almacén: ").strip()
    password = getpass("Contraseña: ")
    r = requests.post(f"{BASE}/auth/login", json={"correo": correo, "password": password}, timeout=15)
    r.raise_for_status()
    token = r.json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}

    r = requests.get(f"{BASE}/inventarios/insumos/catalogo", headers=h, timeout=15)
    r.raise_for_status()
    insumos = r.json()["materias_primas"]
    asignaciones = []
    errores = []

    for clave, (minimo, maximo) in LIMITES.items():
        encontrados = [i for i in insumos if clave in normalizar(i["nombre"])]
        if clave == "grasa" and not encontrados:
            encontrados = [i for i in insumos if "manteca" in normalizar(i["nombre"])]
        if len(encontrados) != 1:
            errores.append(f"{clave}: {len(encontrados)} coincidencias")
        else:
            asignaciones.append((encontrados[0], minimo, maximo))

    if errores or len(asignaciones) != 12:
        print("\nNo se modificó nada. Revisa los nombres del catálogo:")
        for i in insumos:
            print(f'  {i["id"]}: {i["nombre"]} ({i["unidad"]})')
        print("Problemas:", ", ".join(errores))
        return

    print("\nPROPUESTA (valores académicos, ajústalos según consumo real):")
    for item, minimo, maximo in asignaciones:
        print(f'  ID {item["id"]:>3}: {item["nombre"]:<27} mín {minimo:>6g} | máx {maximo:>6g} {item["unidad"]}')
    if input("\nEscribe SI para guardar los 12 límites: ").strip() != "SI":
        print("Cancelado: ningún valor se cambió.")
        return

    exitos = 0
    for item, minimo, maximo in asignaciones:
        try:
            r = requests.put(
                f'{BASE}/inventarios/insumos/{item["id"]}/limites',
                headers=h,
                json={"stock_minimo": str(minimo), "stock_maximo": str(maximo)},
                timeout=15,
            )
            if r.status_code == 200:
                exitos += 1
                print(f'OK  {item["nombre"]}')
            else:
                print(f'ERROR {item["nombre"]}: HTTP {r.status_code}, {r.text[:250]}')
        except requests.RequestException as e:
            print(f'ERROR {item["nombre"]}: {e}')

    print(f"\nConfigurados {exitos} de 12 insumos.")
    r = requests.get(f"{BASE}/inventarios/insumos/alertas", headers=h, timeout=15)
    if r.ok:
        print("Resumen de alertas:", r.json()["resumen"])


if __name__ == "__main__":
    main()
