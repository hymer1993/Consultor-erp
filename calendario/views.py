from datetime import date
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from clientes.models import Cliente
from .models import TramitePendiente, Feriado, VencimientoManual, ExcepcionVencimientoMes
from .forms import (
    VencimientoManualForm,
    TramitePendienteForm,
    FeriadoForm,
    ExcepcionVencimientoMesForm,
)
from .services import construir_grilla_mensual, obtener_clientes_activos_recurrentes

try:
    from caja_chica.models import ConfiguracionEmpresa
except Exception:
    ConfiguracionEmpresa = None

MESES_ES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril",
    5: "Mayo", 6: "Junio", 7: "Julio", 8: "Agosto",
    9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
}


def _obtener_config_empresa():
    if ConfiguracionEmpresa is None:
        return None
    try:
        return ConfiguracionEmpresa.objects.first()
    except Exception:
        return None


def calendario_mensual(request, anio=None, mes=None):
    hoy = timezone.localdate()
    anio = int(anio or request.GET.get("anio") or hoy.year)
    mes = int(mes or request.GET.get("mes") or hoy.month)

    if mes < 1:
        mes, anio = 12, anio - 1
    elif mes > 12:
        mes, anio = 1, anio + 1

    mes_anterior = (anio - 1, 12) if mes == 1 else (anio, mes - 1)
    mes_siguiente = (anio + 1, 1) if mes == 12 else (anio, mes + 1)

    cliente_id = request.GET.get("cliente", "").strip()
    clientes = obtener_clientes_activos_recurrentes(Cliente)

    mes_ref = date(anio, mes, 1)
    tramites_qs = TramitePendiente.objects.filter(mes_referencia=mes_ref).select_related("cliente")
    if cliente_id:
        tramites_qs = tramites_qs.filter(cliente_id=cliente_id)
    tramites = list(tramites_qs)

    (
        semanas,
        feriados_mes,
        grupos_proximos,
        pendientes_ordenados,
        tramites_detalle,
        impuestos_agrupados,
        otras_obligaciones_agrupadas,
    ) = construir_grilla_mensual(
        anio=anio,
        mes=mes,
        clientes=clientes,
        cliente_filtro_id=cliente_id or None,
        fecha_referencia=hoy,
        tramites_mes=tramites,
    )

    excepciones_mes = ExcepcionVencimientoMes.objects.filter(anio=anio, mes=mes)
    config_empresa = _obtener_config_empresa()

    form_manual = VencimientoManualForm(
        initial={"fecha_vencimiento": date(anio, mes, min(hoy.day, 28))}
    )
    form_tramite = TramitePendienteForm(
        initial={"fecha_objetivo": date(anio, mes, min(hoy.day, 28))}
    )
    form_feriado = FeriadoForm(
        initial={"fecha": date(anio, mes, 1)}
    )
    form_excepcion = ExcepcionVencimientoMesForm(
        initial={"fecha_excepcion": date(anio, mes, min(hoy.day, 28))}
    )

    contexto = {
        "anio": anio,
        "mes": mes,
        "nombre_mes": MESES_ES[mes],
        "mes_anterior_anio": mes_anterior[0],
        "mes_anterior_mes": mes_anterior[1],
        "mes_siguiente_anio": mes_siguiente[0],
        "mes_siguiente_mes": mes_siguiente[1],
        "semanas": semanas,
        "feriados_mes": sorted(feriados_mes),
        "grupos_proximos": grupos_proximos,
        "pendientes_ordenados": pendientes_ordenados,
        "tramites_detalle": tramites_detalle,
        "impuestos_agrupados": impuestos_agrupados,
        "otras_obligaciones_agrupadas": otras_obligaciones_agrupadas,
        "excepciones_mes": excepciones_mes,
        "config_empresa": config_empresa,
        "clientes": clientes,
        "cliente_id": cliente_id,
        "tramites": tramites,
        "form_manual": form_manual,
        "form_tramite": form_tramite,
        "form_feriado": form_feriado,
        "form_excepcion": form_excepcion,
        "hoy": hoy,
    }
    return render(request, "calendario/calendario_mensual.html", contexto)


def agregar_manual(request, anio, mes):
    if request.method == "POST":
        form = VencimientoManualForm(request.POST)
        if form.is_valid():
            form.save()
    return redirect("calendario:mensual_fecha", anio=anio, mes=mes)


def toggle_manual(request, pk, anio, mes):
    item = get_object_or_404(VencimientoManual, pk=pk)
    item.completado = not item.completado
    item.save()
    return redirect("calendario:mensual_fecha", anio=anio, mes=mes)


def agregar_tramite(request, anio, mes):
    if request.method == "POST":
        form = TramitePendienteForm(request.POST)
        if form.is_valid():
            tramite = form.save(commit=False)
            tramite.mes_referencia = date(anio, mes, 1)
            if not tramite.fecha_objetivo:
                tramite.fecha_objetivo = date(anio, mes, 1)
            tramite.save()
    return redirect("calendario:mensual_fecha", anio=anio, mes=mes)


def toggle_tramite(request, pk, anio, mes):
    tramite = get_object_or_404(TramitePendiente, pk=pk)
    tramite.completado = not tramite.completado
    tramite.save()
    return redirect("calendario:mensual_fecha", anio=anio, mes=mes)


def agregar_feriado(request, anio, mes):
    if request.method == "POST":
        form = FeriadoForm(request.POST)
        if form.is_valid():
            form.save()
    return redirect("calendario:mensual_fecha", anio=anio, mes=mes)


def guardar_excepcion_mes(request, anio, mes):
    if request.method == "POST":
        form = ExcepcionVencimientoMesForm(request.POST)
        if form.is_valid():
            oblig = form.cleaned_data["obligacion"]
            fecha_exc = form.cleaned_data["fecha_excepcion"]
            motivo = form.cleaned_data["motivo"]
            ExcepcionVencimientoMes.objects.update_or_create(
                anio=int(anio),
                mes=int(mes),
                obligacion=oblig,
                defaults={"fecha_excepcion": fecha_exc, "motivo": motivo},
            )
    return redirect("calendario:mensual_fecha", anio=anio, mes=mes)


def eliminar_excepcion_mes(request, pk, anio, mes):
    exc = get_object_or_404(ExcepcionVencimientoMes, pk=pk)
    exc.delete()
    return redirect("calendario:mensual_fecha", anio=anio, mes=mes)