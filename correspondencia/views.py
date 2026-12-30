import base64
import datetime
import io
import os
import re
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.humanize.templatetags.humanize import intcomma
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from playwright.sync_api import sync_playwright
from pypdf import PdfReader, PdfWriter

from caja_chica.models import CartaCobro, ConfiguracionEmpresa, ReciboCajaChica
from clientes.models import Cliente
from .forms import CorrespondenciaForm
from .models import (
    ControlCorrespondencia,
    DetalleActaEntrega,
    ItemActaEntrega,
    PlantillaActaEntrega,
)

MESES_ES = {
    1: "enero", 2: "febrero", 3: "marzo", 4: "abril",
    5: "mayo", 6: "junio", 7: "julio", 8: "agosto",
    9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre"
}


def normalizar_texto(texto):
    """Normaliza razones sociales eliminando puntos, comas y espacios extras (ej. 'S.R.L.' -> 'SRL')."""
    if not texto:
        return ""
    sin_puntuacion = re.sub(r"[.,]", "", texto.upper())
    return re.sub(r"\s+", " ", sin_puntuacion).strip()


def limpiar_numero_factura(valor):
    """Convierte 'FACT-125', 'FACT 00125' o 'N° 125' en únicamente '125'."""
    if not valor:
        return "S/N"
    texto = str(valor).strip()
    limpio = re.sub(r"^(?:FACT(?:URA)?|N[°RO.]*)\s*[-:#]?\s*0*", "", texto, flags=re.IGNORECASE).strip()
    return limpio if limpio else texto


def construir_objeto_honorarios(tipo_servicio, fecha_ref):
    """
    Genera el objeto del libro de correspondencia en MAYÚSCULAS con servicio, mes y año:
    Ej: 'COBRO DE HONORARIOS - OUTSOURCING CONTABLE - NOVIEMBRE 2026'
    """
    servicio = (tipo_servicio or "SERVICIOS CONTABLES").strip()
    servicio = re.sub(r"^servicio\s*:\s*", "", servicio, flags=re.IGNORECASE)
    servicio = re.sub(r"outosourcing", "OUTSOURCING", servicio, flags=re.IGNORECASE)
    mes_nombre = MESES_ES.get(fecha_ref.month, "").upper()
    return f"COBRO DE HONORARIOS - {servicio} - {mes_nombre} {fecha_ref.year}".upper()


def parsear_nombre_factura(nombre_sin_extension):
    """
    Extrae el número de factura limpio y el nombre del cliente desde el formato:
    'FACT-123 RODAMAGRO S.R.L.' -> ('123', 'RODAMAGRO S.R.L.')
    """
    match = re.match(r"^\s*FACT[-\s_]*0*(\d+)\s+(.+?)\s*$", nombre_sin_extension, re.IGNORECASE)
    if match:
        return limpiar_numero_factura(match.group(1)), match.group(2).strip()
    return None, nombre_sin_extension.strip()


def imagen_a_base64(image_field):
    """Convierte un ImageField de Django a Data URI Base64 para renderizado seguro en Playwright."""
    if not image_field:
        return ""
    try:
        ruta = image_field.path
        if os.path.exists(ruta):
            ext = os.path.splitext(ruta)[1].lower().replace(".", "")
            if ext == "jpg":
                ext = "jpeg"
            with open(ruta, "rb") as f:
                encoded = base64.b64encode(f.read()).decode("utf-8")
            return f"data:image/{ext};base64,{encoded}"
    except Exception:
        pass
    return ""


def obtener_recursos_empresa():
    """Obtiene la configuración institucional y sus imágenes listas para PDF."""
    config, _ = ConfiguracionEmpresa.objects.get_or_create(id=1)
    return {
        "config_empresa": config,
        "logo_b64": imagen_a_base64(config.logo),
        "marca_agua_b64": imagen_a_base64(config.logo_marca_agua),
        "qr_b64": imagen_a_base64(config.qr_cobro),
        "firma_b64": imagen_a_base64(config.rep_firma),
    }


def numero_a_letras_bs(monto):
    """Convierte un valor Decimal/float a su expresión literal en Bolivianos."""
    if monto is None:
        monto = Decimal("0.00")
    monto_dec = Decimal(str(monto)).quantize(Decimal("0.01"))
    entero = int(monto_dec)
    centavos = int(round((monto_dec - entero) * 100))

    unidades = ["", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve"]
    especiales = ["diez", "once", "doce", "trece", "catorce", "quince", "dieciséis", "diecisiete", "dieciocho", "diecinueve"]
    decenas = ["", "diez", "veinte", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa"]
    centenas = ["", "ciento", "doscientos", "trescientos", "cuatrocientos", "quinientos", "seiscientos", "setecientos", "ochocientos", "novecientos"]

    def convertir(n):
        if n == 0:
            return "cero"
        if n < 10:
            return unidades[n]
        if n < 20:
            return especiales[n - 10]
        if n < 100:
            d, u = divmod(n, 10)
            if d == 2 and u > 0:
                return f"veinti{unidades[u]}"
            return decenas[d] + (f" y {unidades[u]}" if u > 0 else "")
        if n < 1000:
            if n == 100:
                return "cien"
            c, r = divmod(n, 100)
            return centenas[c] + (f" {convertir(r)}" if r > 0 else "")
        if n < 1000000:
            m, r = divmod(n, 1000)
            prefijo = "mil" if m == 1 else f"{convertir(m)} mil"
            return prefijo + (f" {convertir(r)}" if r > 0 else "")
        return str(n)

    texto = f"{convertir(entero)} {centavos:02d}/100 Bolivianos"
    return texto[0].upper() + texto[1:]


def formatear_servicio_texto(tipo_servicio):
    """Adapta el campo tipo_servicio del cliente para insertarlo naturalmente en la redacción."""
    if not tipo_servicio:
        return "servicios contables"
    servicio = tipo_servicio.strip().lower()
    servicio = re.sub(r"^servicio\s*:\s*", "", servicio)
    servicio = servicio.replace("outosourcing", "outsourcing")
    if servicio.startswith("servicio"):
        return servicio
    return f"servicios de {servicio}"


def extraer_datos_factura_pdf(archivo_pdf, numero_desde_nombre, fecha_respaldo):
    """
    Usa el número limpio extraído de 'FACT-123 ...' y lee el contenido del PDF
    para obtener la fecha de emisión real (y el número si faltara).
    """
    numero_factura = limpiar_numero_factura(numero_desde_nombre) if numero_desde_nombre else None
    fecha_factura = fecha_respaldo

    try:
        archivo_pdf.seek(0)
        reader = PdfReader(archivo_pdf)
        texto_pdf = ""
        for page in reader.pages[:2]:
            texto_pdf += (page.extract_text() or "") + "\n"

        if not numero_factura:
            match_nro = re.search(
                r"(?:FACTURA\s*(?:N°|NRO\.?|NO\.?)?|N°\s*FACTURA|NRO\.?\s*FACTURA)\s*[:\-]?\s*0*(\d+)",
                texto_pdf,
                re.IGNORECASE,
            )
            if match_nro:
                numero_factura = match_nro.group(1)

        match_fecha = re.search(
            r"(?:FECHA\s*(?:DE\s*EMISI[ÓO]N)?\s*[:\-]?\s*)?(\d{2})/(\d{2})/(\d{4})",
            texto_pdf,
            re.IGNORECASE,
        )
        if match_fecha:
            dia, mes, anio = map(int, match_fecha.groups())
            fecha_factura = datetime.date(anio, mes, dia)
    except Exception:
        pass
    finally:
        archivo_pdf.seek(0)

    return limpiar_numero_factura(numero_factura), fecha_factura


def construir_contexto_carta(carta, cliente=None, recursos_empresa=None):
    """Construye un contexto unificado para generar cartas individuales o masivas."""
    if recursos_empresa is None:
        recursos_empresa = obtener_recursos_empresa()

    if cliente is None and carta.nit:
        cliente = Cliente.objects.filter(nit=carta.nit).first()

    fecha_carta = carta.fecha or timezone.localdate()
    fecha_formateada = f"Santa Cruz de la Sierra, {fecha_carta.day} de {MESES_ES[fecha_carta.month]} del {fecha_carta.year}"
    correlativo = f"{carta.unidad_cites} {carta.correlativo_completo}".strip()

    fecha_emision_fac = carta.fecha_factura if isinstance(carta.fecha_factura, datetime.date) else fecha_carta
    fecha_factura_str = fecha_emision_fac.strftime("%d/%m/%Y")
    periodo_str = f"{MESES_ES[fecha_emision_fac.month]} del {fecha_emision_fac.year}"

    if cliente and cliente.tipo_servicio:
        servicio_texto = formatear_servicio_texto(cliente.tipo_servicio)
    elif carta.objeto and "-" in carta.objeto:
        partes = [p.strip() for p in carta.objeto.split("-") if p.strip()]
        servicio_candidato = partes[1] if len(partes) >= 2 else partes[-1]
        servicio_texto = formatear_servicio_texto(servicio_candidato)
    else:
        servicio_texto = "servicios contables"

    monto_val = carta.monto if carta.monto is not None else Decimal("0.00")
    monto_formateado = intcomma(f"{Decimal(str(monto_val)):.2f}")
    monto_literal = numero_a_letras_bs(monto_val)

    contexto = {
        "carta": carta,
        "cliente": cliente,
        "fecha_formateada": fecha_formateada,
        "correlativo_carta": correlativo,
        "destino": cliente.razon_social if cliente else carta.destino,
        "nit": cliente.nit if cliente else (carta.nit or "No registrado"),
        "referencia": "Solicitud de Honorarios Profesionales",
        "tipo_servicio_texto": servicio_texto,
        "periodo": periodo_str,
        "monto": monto_formateado,
        "monto_literal": monto_literal,
        "numero_factura": limpiar_numero_factura(carta.numero_factura),
        "fecha_factura": fecha_factura_str,
    }
    contexto.update(recursos_empresa)
    return contexto


def _construir_contexto_acta(carta, recursos_empresa=None):
    """Construye el contexto para visualizar o exportar en PDF un Acta de Entrega."""
    if recursos_empresa is None:
        recursos_empresa = obtener_recursos_empresa()

    cliente = Cliente.objects.filter(nit=carta.nit).first() if carta.nit else None
    detalle = getattr(carta, "detalle_acta", None)
    items_acta = carta.items_acta.all().order_by("orden", "id")
    fecha_acta = carta.fecha or timezone.localdate()

    ctx = {
        "carta": carta,
        "cliente": cliente,
        "detalle": detalle,
        "items_acta": items_acta,
        "fecha_acta": fecha_acta,
        "correlativo_carta": f"{carta.unidad_cites} {carta.correlativo_completo}".strip(),
        "destino": carta.destino,
        "nit": carta.nit or "No registrado",
    }
    ctx.update(recursos_empresa)
    return ctx


def lista_correspondencia(request):
    cartas = ControlCorrespondencia.objects.all().order_by("-gestion", "-numero")
    return render(request, "correspondencia/lista.html", {"cartas": cartas})


def crear_correspondencia(request):
    clientes_habilitados = Cliente.objects.filter(habilitado_para_cobro=True).order_by("razon_social")
    hoy = timezone.localdate()

    if request.method == "POST":
        form = CorrespondenciaForm(request.POST, request.FILES)
        if form.is_valid():
            nueva_carta = form.save(commit=False)
            fecha_ref = nueva_carta.fecha or hoy
            nueva_carta.gestion = fecha_ref.year
            if nueva_carta.numero_factura:
                nueva_carta.numero_factura = limpiar_numero_factura(nueva_carta.numero_factura)
            if nueva_carta.objeto:
                nueva_carta.objeto = nueva_carta.objeto.strip().upper()
            nueva_carta.save()
            return redirect("generar_pdf_carta", carta_id=nueva_carta.id)
    else:
        cliente_id = request.GET.get("cliente_id")
        if cliente_id:
            cliente_sel = get_object_or_404(Cliente, id=cliente_id)
            form = CorrespondenciaForm(initial={
                "destino": cliente_sel.razon_social,
                "nit": cliente_sel.nit,
                "monto": cliente_sel.honorarios_mensuales,
                "objeto": construir_objeto_honorarios(cliente_sel.tipo_servicio, hoy),
                "tipo_carta": "COBRO",
            })
        else:
            form = CorrespondenciaForm()
    return render(request, "correspondencia/crear.html", {"form": form, "clientes": clientes_habilitados})


def listas_predefinidas_acta(request):
    if request.method == "POST":
        eliminar_id = request.POST.get("eliminar_id", "").strip()
        if eliminar_id:
            plantilla_del = PlantillaActaEntrega.objects.filter(pk=eliminar_id).first()
            if plantilla_del:
                nombre_del = plantilla_del.nombre
                plantilla_del.delete()
                messages.success(request, f'Lista predefinida "{nombre_del}" eliminada.')
            return redirect("listas_predefinidas_acta")

        editar_id = request.POST.get("editar_id", "").strip()
        nombre = request.POST.get("nombre", "").strip().upper()
        item_por_defecto = request.POST.get("item_por_defecto", "").strip().upper() or "1 DOCUMENTO"
        documentos_predefinidos = request.POST.get("documentos_predefinidos", "").strip().upper()
        observaciones_por_defecto = (
            request.POST.get("observaciones_por_defecto", "").strip().upper()
            or "DOCUMENTOS ORIGINALES"
        )

        if not nombre or not documentos_predefinidos:
            messages.error(request, "Debes ingresar el nombre de la lista y los documentos que incluye.")
            return redirect("listas_predefinidas_acta")

        if editar_id:
            plantilla = get_object_or_404(PlantillaActaEntrega, pk=editar_id)
            duplicado = (
                PlantillaActaEntrega.objects.filter(nombre__iexact=nombre)
                .exclude(pk=plantilla.pk)
                .exists()
            )
            if duplicado:
                messages.error(request, f'Ya existe otra lista llamada "{nombre}".')
                return redirect("listas_predefinidas_acta")

            plantilla.nombre = nombre
            plantilla.item_por_defecto = item_por_defecto
            plantilla.documentos_predefinidos = documentos_predefinidos
            plantilla.observaciones_por_defecto = observaciones_por_defecto
            plantilla.save()
            messages.success(request, f'Lista predefinida "{nombre}" actualizada.')
        else:
            if PlantillaActaEntrega.objects.filter(nombre__iexact=nombre).exists():
                messages.error(request, f'Ya existe una lista predefinida con el nombre "{nombre}".')
                return redirect("listas_predefinidas_acta")

            PlantillaActaEntrega.objects.create(
                nombre=nombre,
                item_por_defecto=item_por_defecto,
                documentos_predefinidos=documentos_predefinidos,
                observaciones_por_defecto=observaciones_por_defecto,
            )
            messages.success(request, f'Lista predefinida "{nombre}" guardada.')

        return redirect("listas_predefinidas_acta")

    plantillas = PlantillaActaEntrega.objects.all().order_by("nombre")
    return render(
        request,
        "correspondencia/listas_predefinidas.html",
        {"plantillas": plantillas},
    )


def crear_acta_entrega(request):
    """Crea un Acta de Entrega con correlativo automático y datos autocompletados desde Cliente."""
    clientes = Cliente.objects.all().order_by("razon_social")
    plantillas = PlantillaActaEntrega.objects.all().order_by("nombre")
    cartas = ControlCorrespondencia.objects.all().order_by("-gestion", "-numero")
    config_empresa, _ = ConfiguracionEmpresa.objects.get_or_create(id=1)
    hoy = timezone.localdate()

    if request.method == "POST":
        fecha_str = request.POST.get("fecha_acta")
        try:
            fecha_acta = datetime.datetime.strptime(fecha_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            fecha_acta = hoy

        razon_social = request.POST.get("razon_social", "").strip()
        nit = request.POST.get("nit", "").strip()
        tipo_doc_gral = request.POST.get("tipo_documento_general", "").strip() or f"DOCUMENTOS GESTIÓN {fecha_acta.year}"
        departamento = request.POST.get("departamento", "SANTA CRUZ").strip() or "SANTA CRUZ"

        items_texto = request.POST.getlist("item_texto[]")
        docs_list = request.POST.getlist("documentos_presentados[]")
        periodos_list = request.POST.getlist("periodo[]")
        gestiones_list = request.POST.getlist("gestion[]")
        obs_list = request.POST.getlist("observaciones[]")

        with transaction.atomic():
            carta = ControlCorrespondencia.objects.create(
                tipo_carta="ACTA_ENTREGA",
                gestion=fecha_acta.year,
                fecha=fecha_acta,
                destino=razon_social,
                nit=nit,
                objeto=f"ACTA DE ENTREGA - {tipo_doc_gral}".upper(),
            )

            DetalleActaEntrega.objects.create(
                correspondencia=carta,
                departamento=departamento,
                tipo_documento_general=tipo_doc_gral,
                representante_legal=request.POST.get("representante_legal", "").strip(),
                actividad_principal=request.POST.get("actividad_principal", "").strip(),
                domicilio_tributario=request.POST.get("domicilio_tributario", "").strip(),
                telefono=request.POST.get("telefono", "").strip(),
                entregado_por=request.POST.get("entregado_por", "").strip(),
                recibido_por=(request.POST.get("recibido_por", "").strip() or razon_social),
            )

            for idx, doc_txt in enumerate(docs_list):
                doc_limpio = doc_txt.strip()
                if not doc_limpio:
                    continue
                ItemActaEntrega.objects.create(
                    correspondencia=carta,
                    orden=idx + 1,
                    item_texto=(items_texto[idx].strip() if idx < len(items_texto) and items_texto[idx].strip() else "1 DOCUMENTO"),
                    documentos_presentados=doc_limpio,
                    periodo=(periodos_list[idx].strip() if idx < len(periodos_list) else ""),
                    gestion=(gestiones_list[idx].strip() if idx < len(gestiones_list) and gestiones_list[idx].strip() else str(fecha_acta.year)),
                    observaciones=(obs_list[idx].strip() if idx < len(obs_list) else ""),
                )

        messages.success(request, f"Acta generada con correlativo {carta.unidad_cites} {carta.correlativo_completo}.")
        return redirect("ver_acta_entrega", carta_id=carta.id)

    return render(
        request,
        "correspondencia/crear_acta.html",
        {
            "clientes": clientes,
            "plantillas": plantillas,
            "cartas": cartas,
            "config_empresa": config_empresa,
            "hoy": hoy,
            "fecha_valor": hoy,
            "tipo_doc_default": f"DOCUMENTOS GESTIÓN {hoy.year}",
            "editando": False,
            "items_iniciales": [],
        },
    )


def editar_acta_entrega(request, carta_id):
    """Permite editar un Acta de Entrega ya creada conservando su correlativo."""
    carta = get_object_or_404(ControlCorrespondencia, id=carta_id)
    detalle, _ = DetalleActaEntrega.objects.get_or_create(correspondencia=carta)
    clientes = Cliente.objects.all().order_by("razon_social")
    plantillas = PlantillaActaEntrega.objects.all().order_by("nombre")
    cartas = ControlCorrespondencia.objects.all().order_by("-gestion", "-numero")
    config_empresa, _ = ConfiguracionEmpresa.objects.get_or_create(id=1)
    hoy = timezone.localdate()

    if request.method == "POST":
        fecha_str = request.POST.get("fecha_acta")
        try:
            fecha_acta = datetime.datetime.strptime(fecha_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            fecha_acta = carta.fecha or hoy

        razon_social = request.POST.get("razon_social", "").strip()
        nit = request.POST.get("nit", "").strip()
        tipo_doc_gral = request.POST.get("tipo_documento_general", "").strip() or f"DOCUMENTOS GESTIÓN {fecha_acta.year}"
        departamento = request.POST.get("departamento", "SANTA CRUZ").strip() or "SANTA CRUZ"

        items_texto = request.POST.getlist("item_texto[]")
        docs_list = request.POST.getlist("documentos_presentados[]")
        periodos_list = request.POST.getlist("periodo[]")
        gestiones_list = request.POST.getlist("gestion[]")
        obs_list = request.POST.getlist("observaciones[]")

        with transaction.atomic():
            carta.fecha = fecha_acta
            carta.destino = razon_social
            carta.nit = nit
            carta.objeto = f"ACTA DE ENTREGA - {tipo_doc_gral}".upper()
            carta.save()

            detalle.departamento = departamento
            detalle.tipo_documento_general = tipo_doc_gral
            detalle.representante_legal = request.POST.get("representante_legal", "").strip()
            detalle.actividad_principal = request.POST.get("actividad_principal", "").strip()
            detalle.domicilio_tributario = request.POST.get("domicilio_tributario", "").strip()
            detalle.telefono = request.POST.get("telefono", "").strip()
            detalle.entregado_por = request.POST.get("entregado_por", "").strip()
            detalle.recibido_por = (request.POST.get("recibido_por", "").strip() or razon_social)
            detalle.save()

            carta.items_acta.all().delete()
            for idx, doc_txt in enumerate(docs_list):
                doc_limpio = doc_txt.strip()
                if not doc_limpio:
                    continue
                ItemActaEntrega.objects.create(
                    correspondencia=carta,
                    orden=idx + 1,
                    item_texto=(items_texto[idx].strip() if idx < len(items_texto) and items_texto[idx].strip() else "1 DOCUMENTO"),
                    documentos_presentados=doc_limpio,
                    periodo=(periodos_list[idx].strip() if idx < len(periodos_list) else ""),
                    gestion=(gestiones_list[idx].strip() if idx < len(gestiones_list) and gestiones_list[idx].strip() else str(fecha_acta.year)),
                    observaciones=(obs_list[idx].strip() if idx < len(obs_list) else ""),
                )

        messages.success(request, f"Acta {carta.unidad_cites} {carta.correlativo_completo} actualizada.")
        return redirect("ver_acta_entrega", carta_id=carta.id)

    cliente_sel = Cliente.objects.filter(nit=carta.nit).first() if carta.nit else None
    items_iniciales = list(carta.items_acta.all().order_by("orden", "id"))

    return render(
        request,
        "correspondencia/crear_acta.html",
        {
            "carta": carta,
            "detalle": detalle,
            "clientes": clientes,
            "plantillas": plantillas,
            "cartas": cartas,
            "config_empresa": config_empresa,
            "hoy": hoy,
            "fecha_valor": carta.fecha or hoy,
            "tipo_doc_default": detalle.tipo_documento_general or f"DOCUMENTOS GESTIÓN {hoy.year}",
            "cliente_seleccionado": cliente_sel,
            "items_iniciales": items_iniciales,
            "editando": True,
        },
    )


def ver_acta_entrega(request, carta_id):
    """Muestra el Acta de Entrega en vista previa membretada lista para imprimir."""
    carta = get_object_or_404(ControlCorrespondencia, id=carta_id)
    contexto = _construir_contexto_acta(carta)
    return render(request, "correspondencia/acta_entrega.html", contexto)


def editar_correspondencia(request, carta_id):
    """Permite corregir datos o reemplazar el PDF de la factura manteniendo el mismo CITE."""
    carta = get_object_or_404(ControlCorrespondencia, id=carta_id)
    clientes_habilitados = Cliente.objects.filter(habilitado_para_cobro=True).order_by("razon_social")

    if request.method == "POST":
        archivo_anterior = carta.factura_pdf.path if carta.factura_pdf else None
        form = CorrespondenciaForm(request.POST, request.FILES, instance=carta)
        if form.is_valid():
            carta_editada = form.save(commit=False)
            if carta_editada.numero_factura:
                carta_editada.numero_factura = limpiar_numero_factura(carta_editada.numero_factura)
            if carta_editada.objeto:
                carta_editada.objeto = carta_editada.objeto.strip().upper()
            carta_editada.save()

            if "factura_pdf" in request.FILES and archivo_anterior and os.path.exists(archivo_anterior):
                try:
                    os.remove(archivo_anterior)
                except OSError:
                    pass

            messages.success(
                request,
                f"Carta {carta_editada.unidad_cites} {carta_editada.correlativo_completo} actualizada correctamente."
            )
            return redirect("generar_pdf_carta", carta_id=carta_editada.id)
    else:
        form = CorrespondenciaForm(instance=carta)

    return render(request, "correspondencia/crear.html", {
        "form": form,
        "clientes": clientes_habilitados,
        "carta_editar": carta,
    })


def anular_correspondencia(request, carta_id):
    """Marca la carta como ANULADA en el Libro de Correspondencia conservando la numeración."""
    if request.method == "POST":
        carta = get_object_or_404(ControlCorrespondencia, id=carta_id)

        if CartaCobro.objects.filter(correspondencia=carta).exists():
            messages.error(
                request,
                "Esta carta proviene de Caja Chica. Debes revertirla desde Caja Chica -> Control de Gastos."
            )
            return redirect("lista_correspondencia")

        with transaction.atomic():
            if carta.factura_pdf:
                carta.factura_pdf.delete(save=False)
                carta.factura_pdf = None

            objeto_previo = (carta.objeto or "").replace("ANULADO - ", "")
            carta.objeto = f"ANULADO - {objeto_previo}"[:250].upper()
            carta.monto = Decimal("0.00")
            carta.numero_factura = "ANULADO"
            carta.save()

        messages.warning(
            request,
            f"El documento {carta.unidad_cites} {carta.correlativo_completo} fue marcado como ANULADO."
        )
    return redirect("lista_correspondencia")


def eliminar_correspondencia(request, carta_id):
    """Elimina el registro y sus PDFs asociados para permitir volver a generar la carta."""
    if request.method == "POST":
        carta = get_object_or_404(ControlCorrespondencia, id=carta_id)

        if CartaCobro.objects.filter(correspondencia=carta).exists():
            messages.error(
                request,
                "No se puede eliminar directamente porque está vinculada a Caja Chica. Reviértela desde Caja Chica -> Control de Gastos."
            )
            return redirect("lista_correspondencia")

        correlativo_txt = f"{carta.unidad_cites} {carta.correlativo_completo}"
        nro_factura = carta.numero_factura
        nit_cliente = carta.nit

        with transaction.atomic():
            if carta.factura_pdf:
                carta.factura_pdf.delete(save=False)

            carpeta_cobranzas = os.path.join(settings.MEDIA_ROOT, "cobranzas_generadas")
            if os.path.exists(carpeta_cobranzas):
                for archivo in os.listdir(carpeta_cobranzas):
                    if (nro_factura and nro_factura not in ("S/N", "ANULADO") and f"FACT-{nro_factura}" in archivo.upper()) or (
                        nit_cliente and f"SinFactura_{nit_cliente}" in archivo
                    ):
                        try:
                            os.remove(os.path.join(carpeta_cobranzas, archivo))
                        except OSError:
                            pass

            carta.delete()

        messages.success(
            request,
            f"Documento {correlativo_txt} eliminado correctamente. Ya puedes volver a generarlo."
        )
    return redirect("lista_correspondencia")


def generar_pdf_carta(request, carta_id):
    carta = get_object_or_404(ControlCorrespondencia, id=carta_id)
    contexto = construir_contexto_carta(carta)

    carta_cobro = CartaCobro.objects.filter(correspondencia=carta).select_related("cliente").first()
    if carta_cobro:
        recibos = ReciboCajaChica.objects.filter(
            carta_cobro=carta_cobro, estado="activo"
        ).order_by("fecha", "id")
        fecha_ref = carta.fecha or carta_cobro.fecha_emision
        contexto.update({
            "carta": carta_cobro,
            "recibos": recibos,
            "cliente": carta_cobro.cliente,
            "fecha_formateada": f"Santa Cruz de la Sierra, {fecha_ref.day} de {MESES_ES[fecha_ref.month]} del {fecha_ref.year}",
            "correlativo_carta": f"{carta.unidad_cites} {carta.correlativo_completo}".strip(),
            "modo_pdf": True,
        })
        template_name = "caja_chica/carta_cobro.html"
    elif carta.tipo_carta == "ACTA_ENTREGA":
        contexto.update(_construir_contexto_acta(carta))
        contexto["modo_pdf"] = True
        template_name = "correspondencia/acta_entrega.html"
    else:
        template_name = "correspondencia/documento.html"

    html_string = render_to_string(template_name, contexto, request=request)
    base_url = request.build_absolute_uri("/")
    html_con_base = f'<base href="{base_url}">{html_string}'

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(html_con_base, wait_until="load")
        pdf_carta_bytes = page.pdf(
            format="Letter",
            print_background=True,
            margin={"top": "0px", "bottom": "0px", "left": "0px", "right": "0px"},
        )
        browser.close()

    if carta.factura_pdf and os.path.exists(carta.factura_pdf.path):
        writer = PdfWriter()
        reader_carta = PdfReader(io.BytesIO(pdf_carta_bytes))
        for page_c in reader_carta.pages:
            writer.add_page(page_c)
        reader_factura = PdfReader(carta.factura_pdf.path)
        for page_f in reader_factura.pages:
            writer.add_page(page_f)
        pdf_final_stream = io.BytesIO()
        writer.write(pdf_final_stream)
        pdf_final_stream.seek(0)
        pdf_bytes_finales = pdf_final_stream.getvalue()
    else:
        pdf_bytes_finales = pdf_carta_bytes

    response = HttpResponse(pdf_bytes_finales, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="Carta_{carta.id}.pdf"'
    return response


def generacion_masiva(request):
    clientes = Cliente.objects.filter(habilitado_para_cobro=True).order_by("razon_social")
    hoy = timezone.localdate()

    if request.method == "POST":
        tipo_carta = request.POST.get("tipo_carta", "COBRO")
        fecha_carta_str = request.POST.get("fecha_carta")

        try:
            fecha_carta_obj = datetime.datetime.strptime(fecha_carta_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            fecha_carta_obj = hoy

        clientes_ids = request.POST.getlist("clientes_seleccionados")
        archivos_subidos = request.FILES.getlist("facturas_pdf")

        if not clientes_ids:
            return render(
                request,
                "correspondencia/masiva.html",
                {"clientes": clientes, "hoy": hoy, "error": "Debes seleccionar al menos un cliente."},
            )

        facturas_procesadas = []
        for archivo in archivos_subidos:
            nombre_limpio = os.path.splitext(archivo.name)[0].strip()
            nro_fac_nombre, cliente_en_nombre = parsear_nombre_factura(nombre_limpio)
            facturas_procesadas.append({
                "archivo": archivo,
                "nombre_original": nombre_limpio,
                "numero_factura_nombre": nro_fac_nombre,
                "cliente_norm": normalizar_texto(cliente_en_nombre),
                "usado": False,
            })

        carpeta_destino = os.path.join(settings.MEDIA_ROOT, "cobranzas_generadas")
        os.makedirs(carpeta_destino, exist_ok=True)

        recursos_empresa = obtener_recursos_empresa()
        archivos_generados = []

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()

            for c_id in clientes_ids:
                cliente = get_object_or_404(Cliente, id=c_id)
                razon_cliente_norm = normalizar_texto(cliente.razon_social)

                factura_match = next(
                    (f for f in facturas_procesadas if not f["usado"] and f["cliente_norm"] == razon_cliente_norm),
                    None,
                )

                if not factura_match and razon_cliente_norm:
                    factura_match = next(
                        (
                            f for f in facturas_procesadas
                            if not f["usado"]
                            and f["cliente_norm"]
                            and (razon_cliente_norm in f["cliente_norm"] or f["cliente_norm"] in razon_cliente_norm)
                        ),
                        None,
                    )

                archivo_factura_encontrado = None
                nombre_original_factura = ""
                numero_factura_extraido = "S/N"
                fecha_factura_extraida = fecha_carta_obj

                if factura_match:
                    factura_match["usado"] = True
                    archivo_factura_encontrado = factura_match["archivo"]
                    nombre_original_factura = factura_match["nombre_original"]
                    numero_factura_extraido, fecha_factura_extraida = extraer_datos_factura_pdf(
                        archivo_factura_encontrado,
                        factura_match["numero_factura_nombre"],
                        fecha_carta_obj,
                    )

                objeto_texto = construir_objeto_honorarios(cliente.tipo_servicio, fecha_factura_extraida)

                nueva_carta = ControlCorrespondencia.objects.create(
                    tipo_carta=tipo_carta,
                    gestion=fecha_carta_obj.year,
                    fecha=fecha_carta_obj,
                    destino=cliente.razon_social,
                    nit=cliente.nit,
                    monto=cliente.honorarios_mensuales,
                    objeto=objeto_texto,
                    numero_factura=limpiar_numero_factura(numero_factura_extraido),
                    fecha_factura=fecha_factura_extraida,
                    factura_pdf=archivo_factura_encontrado,
                )

                contexto = construir_contexto_carta(
                    nueva_carta,
                    cliente=cliente,
                    recursos_empresa=recursos_empresa,
                )

                html_string = render_to_string("correspondencia/documento.html", contexto, request=request)
                base_url = request.build_absolute_uri("/")
                html_con_base = f'<base href="{base_url}">{html_string}'

                page.set_content(html_con_base, wait_until="load")
                pdf_carta_bytes = page.pdf(
                    format="Letter",
                    print_background=True,
                    margin={"top": "0px", "bottom": "0px", "left": "0px", "right": "0px"},
                )

                if archivo_factura_encontrado:
                    writer = PdfWriter()
                    reader_carta = PdfReader(io.BytesIO(pdf_carta_bytes))
                    for p_carta in reader_carta.pages:
                        writer.add_page(p_carta)

                    archivo_factura_encontrado.seek(0)
                    reader_factura = PdfReader(archivo_factura_encontrado)
                    for p_factura in reader_factura.pages:
                        writer.add_page(p_factura)

                    pdf_final_stream = io.BytesIO()
                    writer.write(pdf_final_stream)
                    pdf_final_stream.seek(0)
                    pdf_bytes_finales = pdf_final_stream.getvalue()

                    nombre_salida = f"Cobranza {nombre_original_factura}.pdf"
                else:
                    pdf_bytes_finales = pdf_carta_bytes
                    nombre_salida = f"Cobranza_SinFactura_{cliente.nit}.pdf"

                ruta_completa_archivo = os.path.join(carpeta_destino, nombre_salida)
                with open(ruta_completa_archivo, "wb") as f:
                    f.write(pdf_bytes_finales)

                archivos_generados.append({
                    "nombre": nombre_salida,
                    "url": f"{settings.MEDIA_URL}cobranzas_generadas/{nombre_salida}",
                })

            browser.close()

        return render(
            request,
            "correspondencia/masiva.html",
            {
                "clientes": clientes,
                "hoy": hoy,
                "archivos_generados": archivos_generados,
                "mensaje_exito": f"¡Se generaron {len(archivos_generados)} PDFs correctamente!",
            },
        )

    return render(request, "correspondencia/masiva.html", {"clientes": clientes, "hoy": hoy})