"""
Análisis de datos - Identia (Proyecto IPM)

Pregunta principal:
    ¿Qué patrones de retiro de efectivo indican robo interno o fraude,
    y cuánto dinero representan?

Preguntas de apoyo (rúbrica IPM):
    - ¿Qué variable explica mejor las alertas de riesgo?
    - ¿Qué aprendemos del comportamiento de los usuarios?
    - ¿Qué cambiaríamos en la interfaz a partir de los datos?

Uso:
    python analisis_movimientos.py datos.csv
    (el CSV sale de:  python manage.py export_movements --output datos.csv)

Genera los gráficos en ./graficos y un resumen en ./resultados.md.
Todas las conclusiones se calculan de los datos; nada se escribe a mano.
"""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

BASE = Path(__file__).parent
OUT = BASE / "graficos"
OUT.mkdir(exist_ok=True)
VERDE, ROJO, AMBAR, AZUL, GRIS = "#10b981", "#f43f5e", "#f59e0b", "#2f7cf6", "#64748b"
ALERTA_MIN = 60
RAZONES_FRAUDE = {"high_risk", "same_person"}
CATEGORIAS = {
    "suppliers": "Pago a proveedores", "petty": "Gastos menores", "change": "Cambio / sencillo",
    "advance": "Adelanto salarial", "other": "Otro",
}
BANDERAS = {
    "fuera_de_horario": "Fuera de horario", "fin_de_semana": "Fin de semana", "monto_atipico": "Monto atípico",
    "fraccionamiento": "Fraccionamiento", "rafaga": "Ráfaga de retiros", "cerca_limite_diario": "Cerca del límite diario",
    "faltantes_previos": "Faltantes previos", "monto_redondo_repetido": "Monto repetido",
}
ROLES = {"cashier": "Cajero", "supervisor": "Supervisor", "manager": "Encargado"}

plt.rcParams.update({"figure.dpi": 130, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.titleweight": "bold", "font.size": 10})


def colones(x):
    return f"₡{x:,.0f}".replace(",", ".")


def cargar(path):
    df = pd.read_csv(path, dtype={"requester_id": str, "approver_id": str})
    df["created_at"] = pd.to_datetime(df["created_at"], utc=True, format="ISO8601").dt.tz_convert("America/Costa_Rica")
    df["hora"] = df["created_at"].dt.hour
    df["fecha"] = df["created_at"].dt.date
    df["flags"] = df["risk_flags"].fillna("[]").map(json.loads)
    df["alerta"] = (df["risk_score"] >= ALERTA_MIN) | df["reason"].isin(RAZONES_FRAUDE)
    return df


def guardar(fig, nombre):
    fig.tight_layout()
    fig.savefig(OUT / nombre)
    plt.close(fig)


def retiros_aprobados(df):
    return df[(df["kind"] == "withdrawal") & (df["status"] == "approved")]


def etiquetas_empleados(df):
    """Seudónimos estables (E1, E2...) por orden de aparición: el CSV no trae nombres."""
    ids = df["requester_id"].dropna().unique()
    return {rid: f"E{i + 1}" for i, rid in enumerate(ids)}


def por_hora(ret):
    t = ret.groupby("hora")["amount"].agg(["sum", "count"]).reindex(range(24), fill_value=0)
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.bar(t.index, t["sum"] / 1000, color=[ROJO if (h < 6 or h >= 20) else AZUL for h in t.index])
    ax.set(title="Monto retirado por hora del día (rojo = fuera de horario)", xlabel="Hora del día",
           ylabel="Miles de colones", xticks=range(24))
    guardar(fig, "01_monto_por_hora.png")
    return t


def por_categoria(ret):
    t = ret.groupby("category")["amount"].sum().sort_values()
    fig, ax = plt.subplots(figsize=(7, 3.6))
    ax.barh([CATEGORIAS.get(c, c) for c in t.index], t.values / 1000, color=AZUL)
    for i, v in enumerate(t.values):
        ax.text(v / 1000, i, f" {v / t.sum():.0%}", va="center", fontsize=9)
    ax.set(title="Monto retirado por categoría", xlabel="Miles de colones")
    guardar(fig, "02_monto_por_categoria.png")
    return t


def por_empleado(ret, nombres):
    t = ret.groupby("requester_id").agg(monto=("amount", "sum"), cantidad=("id", "count"))
    t["z"] = (t["monto"] - t["monto"].mean()) / t["monto"].std(ddof=0)
    t = t.sort_values("monto", ascending=False)
    atipico = t["z"].idxmax()  # retirar menos que el promedio no es señal de fraude
    fig, ax = plt.subplots(figsize=(8, 4))
    etiquetas = [nombres.get(i, "?") for i in t.index]
    ax.bar(etiquetas, t["monto"] / 1000, color=[ROJO if i == atipico else GRIS for i in t.index])
    ax.axhline(t["monto"].mean() / 1000, color=AMBAR, ls="--", label="Promedio")
    for k, (_, r) in enumerate(t.iterrows()):
        ax.text(k, r["monto"] / 1000, f"{int(r['cantidad'])}", ha="center", va="bottom", fontsize=8)
    ax.set(title="Monto retirado por empleado (número = cantidad de retiros)", ylabel="Miles de colones")
    ax.legend(frameon=False)
    guardar(fig, "03_monto_por_empleado.png")
    return t, atipico


def frente_umbral(df):
    ret = df[df["kind"] == "withdrawal"]
    umbral = float(ret["dual_threshold"].mode().iloc[0])
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.hist(ret["amount"], bins=40, color=AZUL, alpha=0.85)
    ax.axvspan(umbral * 0.7, umbral, color=AMBAR, alpha=0.2, label="Zona de fraccionamiento (70–100 % del umbral)")
    ax.axvline(umbral, color=ROJO, ls="--", label=f"Umbral de doble autorización {colones(umbral)}")
    ax.set(title="Distribución de montos frente al umbral de doble autorización", xlabel="Monto (colones)",
           ylabel="Retiros")
    ax.legend(frameon=False, fontsize=8)
    guardar(fig, "04_montos_vs_umbral.png")
    zona = ret[(ret["amount"] >= umbral * 0.7) & (ret["amount"] < umbral)]
    return umbral, zona, episodios_fraccionamiento(zona)


def episodios_fraccionamiento(zona):
    """Cada alerta de fraccionamiento más los retiros del mismo empleado en la zona durante la hora previa."""
    marcados = zona[zona["flags"].map(lambda f: "fraccionamiento" in f)]
    ids = set()
    for _, m in marcados.iterrows():
        previos = zona[(zona["requester_id"] == m["requester_id"])
                       & (zona["created_at"] >= m["created_at"] - pd.Timedelta(minutes=60))
                       & (zona["created_at"] <= m["created_at"])]
        ids |= set(previos["id"])
    return marcados, zona[zona["id"].isin(ids)]


def linea_tiempo(df):
    alertas = df[df["alerta"]]
    faltantes = df[(df["kind"] == "adjustment") & (df["direction"] == "out")]
    fig, ax = plt.subplots(figsize=(10, 3.8))
    ax.scatter(alertas["created_at"], alertas["amount"] / 1000, color=ROJO, s=50, label="Alerta de riesgo", zorder=3)
    ax.scatter(faltantes["created_at"], faltantes["amount"] / 1000, color=AMBAR, marker="v", s=80,
               label="Faltante en arqueo", zorder=3)
    ax.set(title="Línea de tiempo: alertas de riesgo y faltantes de arqueo", ylabel="Miles de colones")
    ax.set_ylim(bottom=0)
    ax.legend(frameon=False, fontsize=8, loc="upper left")
    fig.autofmt_xdate()
    guardar(fig, "05_alertas_y_faltantes.png")
    return alertas, faltantes


def latencia(df):
    d = df.dropna(subset=["latency_ms"])
    fig, ax = plt.subplots(figsize=(7, 3.5))
    ax.hist(d["latency_ms"], bins=30, color=AZUL, alpha=0.85)
    ax.axvline(d["latency_ms"].median(), color=ROJO, ls="--", label=f"Mediana {d['latency_ms'].median():.0f} ms")
    ax.set(title="Tiempo de verificación facial (ESP32 → AWS → decisión)", xlabel="ms", ylabel="Verificaciones")
    ax.legend(frameon=False)
    guardar(fig, "06_latencia.png")
    return d["latency_ms"].median(), d["latency_ms"].quantile(0.95)


def relevancia(ret):
    """Qué bandera de riesgo aparece más en las alertas y cuánto dinero toca cada una."""
    filas = ret.explode("flags").dropna(subset=["flags"])
    t = filas.groupby("flags").agg(retiros=("id", "count"), monto=("amount", "sum")).sort_values("monto", ascending=False)
    t.index = [BANDERAS.get(f, f) for f in t.index]
    return t


def main(path):
    df = cargar(path)
    ret = retiros_aprobados(df)
    nombres = etiquetas_empleados(df)

    horas = por_hora(ret)
    cats = por_categoria(ret)
    emp, atipico = por_empleado(ret, nombres)
    umbral, zona, (marcados, episodios) = frente_umbral(df)
    alertas, faltantes = linea_tiempo(df)
    med, p95 = latencia(df)
    banderas = relevancia(ret)

    total = ret["amount"].sum()
    fuera = ret[(ret["hora"] < 6) | (ret["hora"] >= 20)]
    # "faltantes_previos" marca a toda la caja, no a la persona: se excluye de las señales de conducta
    sospechoso = ret[ret["flags"].map(lambda f: any(x != "faltantes_previos" for x in f))]
    aprobados_ep = episodios[episodios["status"] == "approved"]
    zona_ap = zona[zona["status"] == "approved"]
    bloqueados = df[(df["kind"] == "withdrawal") & df["reason"].isin(RAZONES_FRAUDE)]
    ea = emp.loc[atipico]
    noct = fuera["requester_id"].value_counts()
    noct_emp, noct_n = (noct.index[0], int(noct.iloc[0])) if len(noct) else (None, 0)
    rechazos = df[(df["kind"] == "withdrawal") & (df["status"] == "rejected")]["reason"].value_counts()
    expirados = (df["status"] == "expired").sum() + (df["status"] == "cancelled").sum()
    duales = ret["requires_dual"].astype(int).sum()
    top_hora = horas["sum"].idxmax()

    lineas = [
        "# Resultados del análisis de datos — Identia",
        "",
        f"> Datos exportados de la base de datos del sistema (`{Path(path).name}`).",
        "",
        f"- Periodo: {df['fecha'].min()} a {df['fecha'].max()} · {len(df)} movimientos · "
        f"{df['cash_box'].nunique()} cajas · {len(nombres)} empleados",
        f"- Retiros aprobados: **{len(ret)}** por **{colones(total)}** "
        f"({duales} con doble autorización, {duales / max(len(ret), 1):.0%}).",
        "",
        "## Pregunta: ¿qué patrones indican robo interno o fraude y cuánto dinero representan?",
        "",
        f"1. **Fraccionamiento:** se detectaron {len(marcados)} episodios en los que un empleado partió un monto "
        f"grande en {len(episodios)} retiros justo debajo del umbral de doble autorización ({colones(umbral)}), por "
        f"{colones(episodios['amount'].sum())} en total ({colones(aprobados_ep['amount'].sum())} salieron de la caja; "
        "el retiro que completa el patrón ya exige al supervisor). "
        f"En todo el periodo, {len(zona_ap)} retiros aprobados "
        f"({len(zona_ap) / max(len(ret), 1):.0%}) cayeron en la zona de 70–100 % del umbral. "
        "Ver `graficos/04_montos_vs_umbral.png`.",
        f"2. **Empleado atípico:** {nombres.get(atipico, '?')} "
        f"({ROLES.get(ret[ret['requester_id'] == atipico]['requester_role'].iloc[0], '')}) retiró "
        f"{colones(ea['monto'])} en {int(ea['cantidad'])} retiros, {ea['z']:+.1f} desviaciones estándar frente al "
        f"promedio del equipo ({colones(emp['monto'].mean())}). Ver `03_monto_por_empleado.png`.",
        f"3. **Retiros fuera de horario (antes de 6 h o después de 20 h):** {len(fuera)} por {colones(fuera['amount'].sum())}"
        f" ({fuera['amount'].sum() / total:.1%} del dinero)"
        + (f"; {noct_n} de ellos ({noct_n / len(fuera):.0%}) son de {nombres.get(noct_emp, '?')}" if noct_n else "")
        + ". Ver `01_monto_por_hora.png`.",
        f"4. **Faltantes de arqueo:** {len(faltantes)} por {colones(faltantes['amount'].sum())}. "
        f"**Alertas de riesgo:** {len(alertas)}; {len(bloqueados)} retiros fueron bloqueados automáticamente "
        "(riesgo alto o supervisor igual al solicitante). Ver `05_alertas_y_faltantes.png`.",
        f"5. **Dinero con al menos una señal de conducta de riesgo** (sin contar \"faltantes previos\", que marca a "
        f"toda la caja): {colones(sospechoso['amount'].sum())} ({sospechoso['amount'].sum() / total:.1%} de lo "
        f"retirado) en {len(sospechoso)} retiros aprobados.",
        "",
        "## ¿Qué variable fue la más relevante?",
        "",
        "Monto aprobado asociado a cada señal del motor de riesgo:",
        "",
        "| Señal | Retiros | Monto |",
        "|---|---|---|",
    ]
    lineas += [f"| {k} | {int(r.retiros)} | {colones(r.monto)} |" for k, r in banderas.iterrows()]
    if len(banderas):
        lineas += ["", f"La señal que más dinero toca es **{banderas.index[0]}**."]
    lineas += [
        "",
        "## ¿Qué aprendimos del comportamiento de los usuarios?",
        "",
        f"- La hora con más dinero retirado es {top_hora}:00–{top_hora}:59 ({colones(horas.loc[top_hora, 'sum'])}). "
        f"La categoría principal es **{CATEGORIAS.get(cats.index[-1], cats.index[-1])}** ({cats.iloc[-1] / total:.0%}). "
        "Ver `02_monto_por_categoria.png`.",
        f"- La verificación facial tarda una mediana de {med:.0f} ms (p95 {p95:.0f} ms): el cajero no espera "
        "más de un par de segundos. Ver `06_latencia.png`.",
        f"- {expirados} movimientos expiraron o se cancelaron: personas que empiezan un retiro y no lo terminan.",
    ]
    if len(rechazos):
        lineas.append("- Motivos de rechazo más frecuentes: "
                      + ", ".join(f"{k} ({v})" for k, v in rechazos.head(3).items()) + ".")
    lineas += [
        "",
        "## ¿Qué cambiaríamos en la interfaz?",
        "",
        "- Mostrar en la OLED cuánto le queda del límite diario antes de confirmar el monto.",
        "- Si el monto cae en la zona de fraccionamiento, advertir \"Requiere supervisor\" antes de tomar la foto.",
        "- Fuera de horario, pedir siempre el rostro del supervisor (hoy solo suma puntos de riesgo).",
        "",
        "## ¿Qué decisiones podrían automatizarse en la siguiente versión?",
        "",
        "- Bloqueo temporal del empleado y aviso por SNS/correo cuando acumule dos alertas de fraccionamiento.",
        "- Umbral de doble autorización dinámico según el historial de faltantes de la caja.",
        "- Arqueo sorpresa sugerido por el sistema después de una alerta alta.",
    ]
    (BASE / "resultados.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print("\n".join(lineas))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Uso: python analisis_movimientos.py datos.csv  (exportado con manage.py export_movements)")
    main(sys.argv[1])
