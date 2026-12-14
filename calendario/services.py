import calendar
import re
from datetime import date, timedelta
from .models import Feriado, VencimientoManual, ExcepcionVencimientoMes


def es_dia_habil(fecha: date, feriados: set[date]) -> bool:
    return fecha.weekday() < 5 and fecha not in feriados


def siguiente_dia_habil(fecha: date, feriados: set[date]) -> date:
    actual = fecha
    while not es_dia_habil(actual, feriados):
        actual += timedelta(days=1)
    return actual


def ultimo_dia_habil_mes(anio: int, mes: int, feriados: set[date]) -> date:
    ultimo_dia = calendar.monthrange(anio, mes)[1]
    actual = date(anio, mes, ultimo_dia)
    while not es_dia_habil(actual, feriados):
        actual -= timedelta(days=1)
    return actual


def fecha_segura_mes(anio: int, mes: int, dia: int) -> date:
    max_dia = calendar.monthrange(anio, mes)[1]
    return date(anio, mes, min(max(dia, 1), max_dia))


def fecha_vencimiento_nit(anio: int, mes: int, ultimo_digito: int, feriados: set[date]) -> date:
    dia_base = ultimo_digito + 13
    fecha_base = fecha_segura_mes(anio, mes, dia_base)
    return siguiente_dia_habil(fecha_base, feriados)


def obtener_nit_cliente(cliente) -> str:
    for attr in ("nit", "numero_nit", "nit_cliente"):
        val = getattr(cliente, attr, None)
        if val:
            return str(val).strip()
    texto = str(cliente)
    match = re.search(r"\bNIT\s*[:\-]?\s*(\d+)\b", texto, re.IGNORECASE)
    return match.group(1) if match else ""


def solo_nombre_empresa(cliente) -> str:
    for attr in ("razon_social", "nombre_empresa", "nombre", "denominacion"):
        val = getattr(cliente, attr, None)
        if val and isinstance(val, str) and val.strip():
            nombre = val.strip()
            break
    else:
        nombre = str(cliente).strip()

    nombre = re.sub(r"\s*\(\s*NIT[^)]*\)", "", nombre, flags=re.IGNORECASE)
    nombre = re.sub(r"\s*[-–—|]\s*NIT\s*[:\-]?\s*[\d\-]+.*$", "", nombre, flags=re.IGNORECASE)
    return nombre.strip()


def es_cliente_activo_recurrente(cliente) -> bool:
    for attr in ("activo", "esta_activo", "recurrente", "es_recurrente"):
        if hasattr(cliente, attr):
            val = getattr(cliente, attr)
            if isinstance(val, bool) and not val:
                return False

    if hasattr(cliente, "estado"):
        estado_val = str(getattr(cliente, "estado") or "").strip().lower()
        if estado_val in {
            "inactivo",
            "inactiva",
            "baja",
            "suspendido",
            "suspendida",
            "archivado",
            "retirado",
        }:
            return False

    return True


def obtener_clientes_activos_recurrentes(modelo_cliente):
    qs = modelo_cliente.objects.all().order_by("id")
    campos = {f.name for f in modelo_cliente._meta.get_fields()}

    if "activo" in campos:
        qs = qs.filter(activo=True)
    elif "estado" in campos:
        qs = qs.exclude(estado__iexact="inactivo").exclude(estado__iexact="baja")

    return [c for c in qs if es_cliente_activo_recurrente(c)]


def construir_grilla_mensual(
    anio: int,
    mes: int,
    clientes,
    cliente_filtro_id=None,
    fecha_referencia=None,
    tramites_mes=None,
):
    if fecha_referencia is None:
        fecha_referencia = date.today()

    feriados = set(
        Feriado.objects.filter(fecha__year=anio, fecha__month=mes).values_list("fecha", flat=True)
    )

    excepciones_qs = ExcepcionVencimientoMes.objects.filter(anio=anio, mes=mes)
    excepciones = {exc.obligacion: exc for exc in excepciones_qs}

    def fecha_obligacion(codigo: str, fecha_por_defecto: date) -> tuple[date, str, bool]:
        exc = excepciones.get(codigo)
        if exc and exc.fecha_excepcion.year == anio and exc.fecha_excepcion.month == mes:
            nota = exc.motivo or "Ajuste especial del mes"
            return exc.fecha_excepcion, nota, True
        return fecha_por_defecto, "", False

    eventos_por_dia: dict[date, list[dict]] = {}
    lista_plana: list[dict] = []
    tramites_detalle: list[dict] = []
    impuestos_agrupados: list[dict] = []
    otras_obligaciones_agrupadas: list[dict] = []

    def agregar_evento(
        fecha_ev: date,
        orden_tipo: int,
        badge: str,
        estilo: str,
        titulo: str,
        subtitulo: str = "",
        completado: bool = False,
        digito_nit: int | None = None,
        empresas_limpias: list[str] | None = None,
        es_tramite: bool = False,
        empresa_nombre: str = "",
        institucion_nombre: str = "",
        codigo_obligacion: str = "",
        es_ajustada: bool = False,
    ):
        ev = {
            "fecha": fecha_ev,
            "orden_tipo": orden_tipo,
            "badge": badge,
            "estilo": estilo,
            "titulo": titulo,
            "subtitulo": subtitulo,
            "completado": completado,
            "digito_nit": digito_nit,
            "empresas_limpias": empresas_limpias or [],
            "es_tramite": es_tramite,
            "empresa_nombre": empresa_nombre,
            "institucion_nombre": institucion_nombre,
            "codigo_obligacion": codigo_obligacion,
            "es_ajustada": es_ajustada,
        }
        eventos_por_dia.setdefault(fecha_ev, []).append(ev)
        lista_plana.append(ev)

    clientes_iter = clientes
    if cliente_filtro_id:
        clientes_iter = [c for c in clientes if str(c.pk) == str(cliente_filtro_id)]

    # 1. Libros de compras (día 9 -> siguiente día hábil) y Subsidios (día 9)
    if not cliente_filtro_id:
        f_lcv, nota_lcv, aj_lcv = fecha_obligacion(
            "LCV", siguiente_dia_habil(fecha_segura_mes(anio, mes, 9), feriados)
        )
        agregar_evento(
            f_lcv, 1, "LCV", "ev-lcv", "Libros de Compras",
            nota_lcv or "Día 9 (hábil sig.)",
            codigo_obligacion="LCV", es_ajustada=aj_lcv,
        )
        otras_obligaciones_agrupadas.append({
            "fecha": f_lcv, "titulo": "Libros de Compras", "ajustada": aj_lcv,
        })

        f_sub, nota_sub, aj_sub = fecha_obligacion("SUBSIDIOS", fecha_segura_mes(anio, mes, 9))
        agregar_evento(
            f_sub, 1, "SUB", "ev-subsidios", "Subsidios",
            nota_sub or "Día 9",
            codigo_obligacion="SUBSIDIOS", es_ajustada=aj_sub,
        )
        otras_obligaciones_agrupadas.append({
            "fecha": f_sub, "titulo": "Subsidios", "ajustada": aj_sub,
        })

    # 2. Impuestos agrupados por fecha de vencimiento y solo nombre de empresa
    agrupado_nit: dict[tuple[date, int], list[str]] = {}
    for cliente in clientes_iter:
        nit_raw = obtener_nit_cliente(cliente)
        digitos = "".join(ch for ch in nit_raw if ch.isdigit())
        if digitos:
            ultimo_digito = int(digitos[-1])
            f_nit = fecha_vencimiento_nit(anio, mes, ultimo_digito, feriados)
            nombre_emp = solo_nombre_empresa(cliente)
            agrupado_nit.setdefault((f_nit, ultimo_digito), []).append(nombre_emp)

    por_fecha_impuestos: dict[date, list[str]] = {}
    for (f_nit, digito), lista_emp in sorted(agrupado_nit.items(), key=lambda item: (item[0][0], item[0][1])):
        cant = len(lista_emp)
        agregar_evento(
            f_nit, 2, f"NIT {digito}", "ev-impuestos",
            f"Impuestos ({cant} empresa{'s' if cant != 1 else ''})",
            f"{cant} empresa{'s' if cant != 1 else ''}",
            digito_nit=digito,
            empresas_limpias=lista_emp,
        )
        por_fecha_impuestos.setdefault(f_nit, []).extend(lista_emp)

    for f_imp, lista_emps in sorted(por_fecha_impuestos.items(), key=lambda x: x[0]):
        impuestos_agrupados.append({
            "fecha": f_imp,
            "empresas": lista_emps,
        })

    # 3. Ministerio de Trabajo, Aguinaldo, Gestora, CNS y Bancarización
    if not cliente_filtro_id:
        f_mt, nota_mt, aj_mt = fecha_obligacion("MIN_TRABAJO", fecha_segura_mes(anio, mes, 15))
        agregar_evento(
            f_mt, 3, "MT", "ev-trabajo", "Ministerio de Trabajo",
            nota_mt or "Día 15 impostergable",
            codigo_obligacion="MIN_TRABAJO", es_ajustada=aj_mt,
        )
        otras_obligaciones_agrupadas.append({
            "fecha": f_mt, "titulo": "Ministerio de Trabajo", "ajustada": aj_mt,
        })

        if mes == 12:
            f_ag, nota_ag, aj_ag = fecha_obligacion("AGUINALDO", fecha_segura_mes(anio, 12, 20))
            agregar_evento(
                f_ag, 4, "AGU", "ev-aguinaldo", "Aguinaldo",
                nota_ag or "20 de diciembre",
                codigo_obligacion="AGUINALDO", es_ajustada=aj_ag,
            )
            otras_obligaciones_agrupadas.append({
                "fecha": f_ag, "titulo": "Aguinaldo", "ajustada": aj_ag,
            })

        ultimo_dia_num = calendar.monthrange(anio, mes)[1]
        f_gestora, nota_ges, aj_ges = fecha_obligacion("GESTORA", date(anio, mes, ultimo_dia_num))
        agregar_evento(
            f_gestora, 5, "GES", "ev-gestora", "Gestora Pública",
            nota_ges or "Fin de mes",
            codigo_obligacion="GESTORA", es_ajustada=aj_ges,
        )
        otras_obligaciones_agrupadas.append({
            "fecha": f_gestora, "titulo": "Gestora Pública", "ajustada": aj_ges,
        })

        f_cns, nota_cns, aj_cns = fecha_obligacion("CNS", ultimo_dia_habil_mes(anio, mes, feriados))
        agregar_evento(
            f_cns, 5, "CNS", "ev-cns", "Caja Nacional de Salud",
            nota_cns or "Último día hábil",
            codigo_obligacion="CNS", es_ajustada=aj_cns,
        )
        otras_obligaciones_agrupadas.append({
            "fecha": f_cns, "titulo": "Caja Nacional de Salud", "ajustada": aj_cns,
        })

        f_banc, nota_banc, aj_banc = fecha_obligacion(
            "BANCARIZACION", ultimo_dia_habil_mes(anio, mes, feriados)
        )
        agregar_evento(
            f_banc, 5, "BAN", "ev-bancarizacion", "Bancarización",
            nota_banc or "Último día hábil",
            codigo_obligacion="BANCARIZACION", es_ajustada=aj_banc,
        )
        otras_obligaciones_agrupadas.append({
            "fecha": f_banc, "titulo": "Bancarización", "ajustada": aj_banc,
        })

    otras_obligaciones_agrupadas.sort(key=lambda x: (x["fecha"], x["titulo"]))

    # 4. Vencimientos manuales (ej. finiquitos)
    manuales_qs = VencimientoManual.objects.filter(
        fecha_vencimiento__year=anio,
        fecha_vencimiento__month=mes,
    ).select_related("cliente")

    if cliente_filtro_id:
        manuales_qs = manuales_qs.filter(cliente_id=cliente_filtro_id)

    for m in manuales_qs:
        emp_txt = solo_nombre_empresa(m.cliente) if m.cliente else "General"
        agregar_evento(
            m.fecha_vencimiento, 6,
            "FIN" if m.categoria == "FINIQUITO" else m.get_categoria_display()[:3].upper(),
            "ev-manual", f"{m.titulo} — {emp_txt}",
            m.notas or m.get_categoria_display(),
            completado=m.completado, empresa_nombre=emp_txt,
        )

    # 5. Trámites manuales con institución y empresa
    for t in (tramites_mes or []):
        fecha_tr = t.fecha_objetivo or date(anio, mes, 1)
        if fecha_tr.year == anio and fecha_tr.month == mes:
            inst_txt = (t.institucion or "").strip() or "Institución"
            emp_txt = solo_nombre_empresa(t.cliente) if t.cliente else "Sin empresa asignada"
            agregar_evento(
                fecha_tr, 6, inst_txt[:8].upper(), "ev-tramite",
                f"{t.descripcion} — {emp_txt}", inst_txt,
                completado=t.completado, es_tramite=True,
                empresa_nombre=emp_txt, institucion_nombre=inst_txt,
            )
            tramites_detalle.append({
                "fecha": fecha_tr,
                "descripcion": t.descripcion,
                "institucion": inst_txt,
                "empresa": emp_txt,
                "completado": t.completado,
            })

    pendientes_mes = [ev for ev in lista_plana if not ev["completado"]]
    if (anio, mes) == (fecha_referencia.year, fecha_referencia.month):
        pendientes_filtrados = [ev for ev in pendientes_mes if ev["fecha"] >= fecha_referencia]
    else:
        pendientes_filtrados = pendientes_mes

    pendientes_ordenados = sorted(
        pendientes_filtrados,
        key=lambda x: (x["fecha"], x["orden_tipo"], x["titulo"]),
    )

    grupos_por_fecha: dict[date, list[dict]] = {}
    for item in pendientes_ordenados:
        grupos_por_fecha.setdefault(item["fecha"], []).append(item)

    grupos_proximos = [
        {"fecha": f_grp, "items": items_grp}
        for f_grp, items_grp in sorted(grupos_por_fecha.items(), key=lambda x: x[0])
    ]

    cal = calendar.Calendar(firstweekday=0)
    semanas = []
    for semana in cal.monthdatescalendar(anio, mes):
        fila_dias = []
        for d in semana:
            evs_dia = sorted(
                eventos_por_dia.get(d, []),
                key=lambda x: (x["orden_tipo"], x["titulo"]),
            )
            digitos_dia = [ev["digito_nit"] for ev in evs_dia if ev["digito_nit"] is not None]
            fila_dias.append({
                "fecha": d,
                "dia": d.day,
                "es_mes_actual": d.month == mes,
                "es_feriado": d in feriados,
                "es_fin_semana": d.weekday() >= 5,
                "eventos": evs_dia,
                "digitos_nit": digitos_dia,
            })
        semanas.append(fila_dias)

    return (
        semanas,
        feriados,
        grupos_proximos,
        pendientes_ordenados,
        tramites_detalle,
        impuestos_agrupados,
        otras_obligaciones_agrupadas,
    )