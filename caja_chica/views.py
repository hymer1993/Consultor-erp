from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.db.models import Q, Sum
from decimal import Decimal, InvalidOperation
from .models import (
    ReciboCajaChica,
    SolicitudCajaChica,
    ConceptoGasto,
    ConfiguracionEmpresa,
    ReembolsoEmpleado,
    CartaCobro,
)
from correspondencia.models import ControlCorrespondencia
from clientes.models import Cliente
from django.contrib.auth.models import User
import datetime
import re

MESES_ES = {
    1: "enero", 2: "febrero", 3: "marzo", 4: "abril",
    5: "mayo", 6: "junio", 7: "julio", 8: "agosto",
    9: "septiembre", 10: "octubre", 11: "noviembre", 12: "diciembre",
}


def clean_decimal(value):
    if value is None or str(value).strip() == '':
        return Decimal('0.00')
    val_str = str(value).strip()
    if ',' in val_str and '.' in val_str:
        if val_str.rfind(',') > val_str.rfind('.'):
            val_str = val_str.replace('.', '').replace(',', '.')
        else:
            val_str = val_str.replace(',', '')
    elif ',' in val_str:
        val_str = val_str.replace(',', '.')
    try:
        return Decimal(val_str).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        return Decimal('0.00')


def _extraer_secuencia(numero_str, fallback=0):
    if not numero_str:
        return fallback
    match = re.search(r'(\d+)$', str(numero_str).strip())
    return int(match.group(1)) if match else fallback


def _parse_fecha_partes(request, prefijo='', default_date=None):
    base = default_date or datetime.date.today()
    campo_dia = f'{prefijo}dia' if prefijo else 'dia'
    campo_mes = f'{prefijo}mes' if prefijo else 'mes'
    campo_anio = f'{prefijo}anio' if prefijo else 'anio'
    try:
        dia = int(request.POST.get(campo_dia, base.day))
        mes = int(request.POST.get(campo_mes, base.month))
        anio = int(request.POST.get(campo_anio, base.year))
        return datetime.date(anio, mes, dia)
    except (ValueError, TypeError):
        return base


@login_required
def caja_chica_dashboard(request):
    accion = request.GET.get('accion', '')
    recibo_id = request.GET.get('id')
    sol_id = request.GET.get('id_sol')

    recibos = ReciboCajaChica.objects.all().order_by('-fecha', '-id')
    solicitudes = SolicitudCajaChica.objects.all().order_by('-id')
    clientes = Cliente.objects.all()
    conceptos_gasto = ConceptoGasto.objects.all()
    usuarios = User.objects.all()

    config_empresa, _ = ConfiguracionEmpresa.objects.get_or_create(id=1)

    recibo_editar = get_object_or_404(ReciboCajaChica, id=recibo_id) if recibo_id else None
    solicitud_editar = get_object_or_404(SolicitudCajaChica, id=sol_id) if sol_id else None

    if request.method == 'POST':
        form_type = request.POST.get('form_type')

        if form_type == 'guardar_recibo':
            if recibo_editar and recibo_editar.estado == 'anulado':
                messages.error(request, "No se puede editar un recibo anulado.")
                return redirect(f'/caja-chica/?id={recibo_editar.id}')

            fecha_recibo = _parse_fecha_partes(request, default_date=datetime.date.today())

            with transaction.atomic():
                if recibo_editar:
                    recibo = recibo_editar
                else:
                    ultimo = ReciboCajaChica.objects.order_by('-id').first()
                    max_seq = _extraer_secuencia(ultimo.numero if ultimo else None, ultimo.id if ultimo else 0)
                    nuevo_num = f"REC-{str(max_seq + 1).zfill(5)}"
                    recibo = ReciboCajaChica(numero=nuevo_num, creado_por=request.user)

                recibo.fecha = fecha_recibo
                recibo.lugar = request.POST.get('lugar', 'Santa Cruz').strip()
                recibo.tercero_nombre = request.POST.get('tercero_nombre', '').strip()
                recibo.nit_ci = request.POST.get('nit_ci', '').strip()
                recibo.concepto = request.POST.get('concepto', '').strip()
                recibo.concepto_gasto_id = request.POST.get('concepto_gasto_id') or None
                recibo.tipo_retencion = request.POST.get('tipo_retencion', 'ninguna')

                bruto = clean_decimal(request.POST.get('imp_total', 0))
                ret_iva = clean_decimal(request.POST.get('ret_iva', 0))
                ret_iue = clean_decimal(request.POST.get('ret_iue', 0))
                ret_it = clean_decimal(request.POST.get('ret_it', 0))

                recibo.total_bruto = bruto
                recibo.retencion_rc_iva = ret_iva
                recibo.retencion_iue = ret_iue
                recibo.retencion_it = ret_it
                recibo.total_pagado = bruto - (ret_iva + ret_iue + ret_it)

                recibo.factura_nro = request.POST.get('factura_nro', '').strip()

                cli_id = request.POST.get('cliente_id')
                recibo.cliente_id = cli_id or None
                recibo.asumido_por_cliente = 'asumido_por_cliente' in request.POST

                recibo.save()

            messages.success(request, f"Recibo {recibo.numero} guardado exitosamente.")
            return redirect(f'/caja-chica/?id={recibo.id}')

        elif form_type == 'anular_recibo' and recibo_editar:
            if recibo_editar.devuelto_al_empleado or recibo_editar.cobrado_al_cliente:
                messages.error(request, "No se puede anular un recibo ya reembolsado o cobrado.")
            else:
                recibo_editar.estado = 'anulado'
                recibo_editar.save()
                messages.warning(request, "Recibo anulado.")
            return redirect(f'/caja-chica/?id={recibo_editar.id}')

        elif form_type == 'guardar_solicitud':
            if solicitud_editar and solicitud_editar.estado == 'rendida':
                messages.error(request, "No se puede editar una solicitud ya rendida.")
                return redirect(f'/caja-chica/?accion=solicitud&id_sol={solicitud_editar.id}')

            solicitante_nombre = request.POST.get('solicitante_nombre', '').strip()
            with transaction.atomic():
                usuario_obj = None
                if solicitante_nombre:
                    usuario_obj = User.objects.filter(
                        Q(username__iexact=solicitante_nombre)
                        | Q(first_name__iexact=solicitante_nombre)
                    ).first()
                if not usuario_obj:
                    usuario_obj = request.user

                if solicitud_editar:
                    sol = solicitud_editar
                else:
                    ultimo = SolicitudCajaChica.objects.order_by('-id').first()
                    max_seq_sol = _extraer_secuencia(
                        ultimo.numero_solicitud if ultimo else None,
                        ultimo.id if ultimo else 0,
                    )
                    nuevo_num = f"SOL-{str(max_seq_sol + 1).zfill(4)}"

                    ultima_rendida = SolicitudCajaChica.objects.filter(
                        estado='rendida', solicitante=usuario_obj
                    ).order_by('-id').first()
                    if not ultima_rendida:
                        ultima_rendida = SolicitudCajaChica.objects.filter(
                            estado='rendida'
                        ).order_by('-id').first()

                    saldo_arrastre = ultima_rendida.saldo_final if ultima_rendida else Decimal('0.00')

                    sol = SolicitudCajaChica(
                        numero_solicitud=nuevo_num,
                        solicitante=usuario_obj,
                        saldo_anterior=saldo_arrastre,
                        prestamo_tercero=Decimal('0.00'),
                    )

                sol.fecha_solicitud = _parse_fecha_partes(request, prefijo='sol_', default_date=datetime.date.today())
                sol.solicitante = usuario_obj
                sol.area = request.POST.get('area', '').strip()
                sol.proveedor = request.POST.get('proveedor', '').strip()
                sol.motivo_gasto = request.POST.get('motivo_gasto', '').strip()
                sol.importe_solicitado = clean_decimal(request.POST.get('importe_solicitado', 0))
                sol.save()

            messages.success(request, f"Solicitud {sol.numero_solicitud} guardada correctamente.")
            return redirect(f'/caja-chica/?accion=solicitud&id_sol={sol.id}')

        elif form_type == 'cerrar_solicitud' and solicitud_editar:
            if solicitud_editar.estado != 'rendida':
                with transaction.atomic():
                    recibos_sol = ReciboCajaChica.objects.filter(solicitud=solicitud_editar, estado='activo')
                    total_gastado_sol = sum((r.total_pagado for r in recibos_sol), Decimal('0.00'))
                    solicitud_editar.saldo_final = (
                        solicitud_editar.importe_solicitado
                        - total_gastado_sol
                        + (solicitud_editar.saldo_anterior or Decimal('0.00'))
                        + (solicitud_editar.prestamo_tercero or Decimal('0.00'))
                    )
                    solicitud_editar.estado = 'rendida'
                    solicitud_editar.save()
                messages.success(request, f"Solicitud {solicitud_editar.numero_solicitud} cerrada.")
            return redirect(f'/caja-chica/?accion=solicitud&id_sol={solicitud_editar.id}')

    hoy = datetime.date.today()

    ultimo_recibo_get = ReciboCajaChica.objects.order_by('-id').first()
    max_seq_get = _extraer_secuencia(
        ultimo_recibo_get.numero if ultimo_recibo_get else None,
        ultimo_recibo_get.id if ultimo_recibo_get else 0,
    )
    proximo_numero = f"REC-{str(max_seq_get + 1).zfill(5)}"

    if recibo_editar:
        proximo_numero = recibo_editar.numero
        hoy = recibo_editar.fecha

    ultima_sol_get = SolicitudCajaChica.objects.order_by('-id').first()
    max_seq_sol_get = _extraer_secuencia(
        ultima_sol_get.numero_solicitud if ultima_sol_get else None,
        ultima_sol_get.id if ultima_sol_get else 0,
    )
    proximo_numero_sol = f"SOL-{str(max_seq_sol_get + 1).zfill(4)}"

    context = {
        'recibos': recibos,
        'solicitudes': solicitudes,
        'clientes': clientes,
        'conceptos_gasto': conceptos_gasto,
        'config_empresa': config_empresa,
        'recibo_editar': recibo_editar,
        'solicitud_editar': solicitud_editar,
        'usuarios': usuarios,
        'accion': accion,
        'proximo_numero': proximo_numero,
        'proximo_numero_sol': proximo_numero_sol,
        'dia_actual': hoy.day,
        'mes_actual': hoy.month,
        'anio_actual': hoy.year,
    }
    return render(request, 'caja_chica/dashboard.html', context)


@login_required
def imprimir_solicitud_pdf(request, sol_id):
    solicitud = get_object_or_404(SolicitudCajaChica, id=sol_id)
    return render(request, 'caja_chica/print_solicitud.html', {
        'solicitud': solicitud,
        'config_empresa': ConfiguracionEmpresa.objects.get_or_create(id=1)[0],
    })


@login_required
def configuracion_empresa(request):
    config, _ = ConfiguracionEmpresa.objects.get_or_create(id=1)
    dias_para_vencer = None
    if config.qr_vencimiento:
        dias_para_vencer = (config.qr_vencimiento - datetime.date.today()).days

    if request.method == 'POST':
        config.nombre = request.POST.get('nombre', '').strip()
        config.nit = request.POST.get('nit', '').strip()
        config.direccion = request.POST.get('direccion', '').strip()
        config.rep_nombre = request.POST.get('rep_nombre', '').strip()
        config.rep_cargo = request.POST.get('rep_cargo', '').strip()

        fecha_venc = request.POST.get('qr_vencimiento')
        if fecha_venc:
            try:
                config.qr_vencimiento = datetime.datetime.strptime(fecha_venc, '%Y-%m-%d').date()
            except ValueError:
                messages.error(request, "Fecha de vencimiento QR inválida.")
                return redirect('configuracion_empresa')
        else:
            config.qr_vencimiento = None

        if 'logo' in request.FILES:
            config.logo = request.FILES['logo']
        if 'logo_marca_agua' in request.FILES:
            config.logo_marca_agua = request.FILES['logo_marca_agua']
        if 'qr_cobro' in request.FILES:
            config.qr_cobro = request.FILES['qr_cobro']
        if 'rep_firma' in request.FILES:
            config.rep_firma = request.FILES['rep_firma']

        config.save()
        messages.success(request, "Configuración de la empresa guardada exitosamente.")
        return redirect('configuracion_empresa')

    return render(request, 'caja_chica/configuracion_empresa.html', {
        'config': config,
        'dias_para_vencer': dias_para_vencer,
    })


@login_required
def configuracion_conceptos(request):
    conceptos = ConceptoGasto.objects.all().order_by('nombre')
    accion = request.GET.get('accion', '')
    concepto_id = request.GET.get('id')
    concepto_seleccionado = None
    codigo_debe_edit = nombre_debe_edit = codigo_haber_edit = nombre_haber_edit = ''

    if concepto_id:
        concepto_seleccionado = get_object_or_404(ConceptoGasto, id=concepto_id)
        partes_debe = concepto_seleccionado.cuenta_debe.split(' ', 1)
        codigo_debe_edit = partes_debe[0] if partes_debe else ''
        nombre_debe_edit = partes_debe[1] if len(partes_debe) > 1 else ''
        partes_haber = concepto_seleccionado.cuenta_haber.split(' ', 1)
        codigo_haber_edit = partes_haber[0] if partes_haber else ''
        nombre_haber_edit = partes_haber[1] if len(partes_haber) > 1 else ''

    if request.method == 'POST':
        form_type = request.POST.get('form_type')
        if form_type == 'guardar':
            nombre = request.POST.get('nombre', '').strip()
            cuenta_debe = f"{request.POST.get('codigo_debe', '').strip()} {request.POST.get('nombre_debe', '').strip()}".strip()
            cuenta_haber = f"{request.POST.get('codigo_haber', '').strip()} {request.POST.get('nombre_haber', '').strip()}".strip()

            if nombre and cuenta_debe and cuenta_haber:
                if concepto_seleccionado:
                    concepto_seleccionado.nombre = nombre
                    concepto_seleccionado.cuenta_debe = cuenta_debe
                    concepto_seleccionado.cuenta_haber = cuenta_haber
                    concepto_seleccionado.save()
                    messages.success(request, f"Concepto '{nombre}' actualizado correctamente.")
                    return redirect(f'/caja-chica/configuracion-conceptos/?id={concepto_seleccionado.id}')
                nuevo = ConceptoGasto.objects.create(
                    nombre=nombre, cuenta_debe=cuenta_debe, cuenta_haber=cuenta_haber
                )
                messages.success(request, f"Concepto '{nombre}' creado correctamente.")
                return redirect(f'/caja-chica/configuracion-conceptos/?id={nuevo.id}')

        elif form_type == 'eliminar' and concepto_seleccionado:
            nombre = concepto_seleccionado.nombre
            concepto_seleccionado.delete()
            messages.success(request, f"Concepto '{nombre}' eliminado.")
            return redirect('configuracion_conceptos')

    return render(request, 'caja_chica/configuracion_conceptos.html', {
        'conceptos': conceptos,
        'concepto_seleccionado': concepto_seleccionado,
        'accion': accion,
        'concepto_id': concepto_id,
        'codigo_debe_edit': codigo_debe_edit,
        'nombre_debe_edit': nombre_debe_edit,
        'codigo_haber_edit': codigo_haber_edit,
        'nombre_haber_edit': nombre_haber_edit,
    })


@login_required
def control_gastos(request):
    fecha_inicio = request.GET.get('fecha_inicio')
    fecha_fin = request.GET.get('fecha_fin')
    cliente_id = request.GET.get('cliente_id')
    empleado_sel = request.GET.get('empleado', '')
    estado_sel = request.GET.get('estado', '')

    recibos = ReciboCajaChica.objects.all().order_by('-fecha')

    if fecha_inicio:
        try:
            recibos = recibos.filter(fecha__gte=datetime.datetime.strptime(fecha_inicio, '%d/%m/%Y').date())
        except ValueError:
            pass
    if fecha_fin:
        try:
            recibos = recibos.filter(fecha__lte=datetime.datetime.strptime(fecha_fin, '%d/%m/%Y').date())
        except ValueError:
            pass
    if cliente_id:
        recibos = recibos.filter(cliente_id=cliente_id)
    if empleado_sel:
        recibos = recibos.filter(tercero_nombre__icontains=empleado_sel)

    if estado_sel == 'pendiente_reembolso':
        recibos = recibos.filter(devuelto_al_empleado=False, estado='activo')
    elif estado_sel == 'pendiente_cobro':
        recibos = recibos.filter(asumido_por_cliente=True, cliente__isnull=False, cobrado_al_cliente=False, estado='activo')
    elif estado_sel == 'completados':
        recibos = recibos.filter(devuelto_al_empleado=True, cobrado_al_cliente=True, estado='activo')

    empleados_db = (
        ReciboCajaChica.objects.values_list('tercero_nombre', flat=True)
        .distinct()
        .exclude(tercero_nombre__isnull=True)
        .exclude(tercero_nombre='')
    )
    clientes = Cliente.objects.all()

    total_pend_reembolso = recibos.filter(devuelto_al_empleado=False, estado='activo').aggregate(Sum('total_pagado'))['total_pagado__sum'] or 0
    total_pend_cobro = recibos.filter(asumido_por_cliente=True, cobrado_al_cliente=False, estado='activo').aggregate(Sum('total_pagado'))['total_pagado__sum'] or 0

    reembolsos = ReembolsoEmpleado.objects.all().order_by('-id')
    cartas = CartaCobro.objects.select_related('cliente', 'correspondencia').all().order_by('-id')
    total_reembolsos_global = sum((r.total_reembolsado for r in reembolsos), Decimal('0.00'))
    total_cartas_global = sum((c.total_cobrar for c in cartas), Decimal('0.00'))

    documentos = []
    for r in reembolsos:
        documentos.append({
            'tipo': 'reembolso', 'id': r.id, 'numero': r.numero_reembolso,
            'detalle': r.empleado_nombre, 'monto': r.total_reembolsado,
            'url': f'/caja-chica/imprimir-reembolso/{r.id}/', 'pagado': r.pagado,
        })
    for c in cartas:
        nro_visible = f"{c.correspondencia.unidad_cites} {c.correspondencia.correlativo_completo}" if c.correspondencia else c.numero_carta
        documentos.append({
            'tipo': 'carta', 'id': c.id, 'numero': nro_visible,
            'detalle': c.cliente.razon_social, 'monto': c.total_cobrar,
            'url': f'/caja-chica/imprimir-carta/{c.id}/', 'pagado': c.cobrado,
        })
    documentos = sorted(documentos, key=lambda x: x['id'], reverse=True)

    if request.method == 'POST':
        form_type = request.POST.get('form_type')

        if form_type == 'generar_reembolso':
            recibos_ids = request.POST.getlist('recibos_seleccionados')
            empleado_nombre = request.POST.get('empleado_nombre', '').strip()

            if recibos_ids and empleado_nombre:
                with transaction.atomic():
                    recibos_cobrar = ReciboCajaChica.objects.select_for_update().filter(
                        id__in=recibos_ids, reembolso__isnull=True, estado='activo'
                    )
                    if recibos_cobrar.exists():
                        total = sum((r.total_pagado for r in recibos_cobrar), Decimal('0.00'))
                        ultimo = ReembolsoEmpleado.objects.order_by('-id').first()
                        max_seq = _extraer_secuencia(ultimo.numero_reembolso if ultimo else None, 0)
                        nuevo_num = f"REEM-{str(max_seq + 1).zfill(4)}"

                        nuevo_reembolso = ReembolsoEmpleado.objects.create(
                            numero_reembolso=nuevo_num,
                            empleado_nombre=empleado_nombre,
                            total_reembolsado=total,
                            creado_por=request.user,
                            pagado=False,
                        )
                        recibos_cobrar.update(reembolso=nuevo_reembolso)
                        messages.success(request, f"Planilla {nuevo_num} emitida. Confirma el pago al entregar el dinero.")
                        return redirect('imprimir_reembolso', reembolso_id=nuevo_reembolso.id)
            return redirect('control_gastos')

        elif form_type == 'generar_carta':
            recibos_ids = request.POST.getlist('recibos_seleccionados')
            cliente_id_post = request.POST.get('cliente_id')

            if recibos_ids and cliente_id_post:
                with transaction.atomic():
                    cliente = get_object_or_404(Cliente, id=cliente_id_post)
                    recibos_cobrar = ReciboCajaChica.objects.select_for_update().filter(
                        id__in=recibos_ids, carta_cobro__isnull=True,
                        asumido_por_cliente=True, estado='activo'
                    )
                    if recibos_cobrar.exists():
                        recibos_lista = list(recibos_cobrar)
                        total = sum((r.total_pagado for r in recibos_lista), Decimal('0.00'))
                        ultimo = CartaCobro.objects.order_by('-id').first()
                        max_seq = _extraer_secuencia(ultimo.numero_carta if ultimo else None, 0)
                        nuevo_num = f"CC-{str(max_seq + 1).zfill(4)}"

                        nueva_corresp = ControlCorrespondencia.objects.create(
                            tipo_carta='COBRO',
                            fecha=datetime.date.today(),
                            destino=cliente.razon_social,
                            nit=cliente.nit,
                            monto=total,
                            objeto="COBRO GASTOS GESTION DE TRAMITES",
                        )

                        nueva_carta = CartaCobro.objects.create(
                            numero_carta=nuevo_num,
                            cliente=cliente,
                            total_cobrar=total,
                            creado_por=request.user,
                            correspondencia=nueva_corresp,
                            cobrado=False,
                        )

                        ReciboCajaChica.objects.filter(id__in=[r.id for r in recibos_lista]).update(carta_cobro=nueva_carta)
                        messages.success(request, f"Carta emitida con correlativo {nueva_corresp.unidad_cites} {nueva_corresp.correlativo_completo}.")
                        return redirect('imprimir_carta', carta_id=nueva_carta.id)
            return redirect('control_gastos')

    return render(request, 'caja_chica/control_gastos.html', {
        'recibos': recibos, 'clientes': clientes, 'documentos': documentos,
        'fecha_inicio': fecha_inicio, 'fecha_fin': fecha_fin, 'cliente_id': cliente_id,
        'empleados_db': empleados_db, 'empleado_sel': empleado_sel, 'estado_sel': estado_sel,
        'total_reembolsos': total_reembolsos_global, 'total_cartas': total_cartas_global,
        'total_pend_reembolso': total_pend_reembolso, 'total_pend_cobro': total_pend_cobro,
    })


@login_required
def renumerar_recibos(request):
    if request.method == 'POST':
        f_inicio_str = request.POST.get('fecha_inicio')
        f_fin_str = request.POST.get('fecha_fin')

        if not f_inicio_str or not f_fin_str:
            messages.error(request, "Debes seleccionar ambas fechas para renumerar.")
            return redirect('control_gastos')

        try:
            f_inicio = datetime.datetime.strptime(f_inicio_str, '%d/%m/%Y').date()
            f_fin = datetime.datetime.strptime(f_fin_str, '%d/%m/%Y').date()
        except ValueError:
            messages.error(request, "Formato de fecha incorrecto. Use dd/mm/aaaa.")
            return redirect('control_gastos')

        with transaction.atomic():
            recibos_anteriores = ReciboCajaChica.objects.filter(fecha__lt=f_inicio)
            max_seq_anterior = max((_extraer_secuencia(r.numero, 0) for r in recibos_anteriores), default=0)

            condicion_bloqueados = Q(estado='anulado') | Q(solicitud__isnull=False, solicitud__estado='rendida')
            recibos_bloqueados = ReciboCajaChica.objects.filter(condicion_bloqueados, fecha__gte=f_inicio, fecha__lte=f_fin)
            numeros_bloqueados = {_extraer_secuencia(r.numero, -1) for r in recibos_bloqueados}

            recibos_libres = list(
                ReciboCajaChica.objects.filter(~condicion_bloqueados, fecha__gte=f_inicio, fecha__lte=f_fin)
                .order_by('fecha', 'id')
            )

            if not recibos_libres:
                messages.warning(request, "No hay recibos elegibles para renumerar en este rango de fechas.")
                return redirect('control_gastos')

            for r in recibos_libres:
                r.numero = f"TMP-{r.id}"
                r.save()

            siguiente_seq = max_seq_anterior + 1
            for r in recibos_libres:
                while siguiente_seq in numeros_bloqueados:
                    siguiente_seq += 1
                r.numero = f"REC-{str(siguiente_seq).zfill(5)}"
                r.save()
                siguiente_seq += 1

            messages.success(request, f"¡Éxito! Se renumeraron {len(recibos_libres)} recibos libres entre {f_inicio_str} y {f_fin_str}.")
    return redirect('control_gastos')


@login_required
def revertir_reembolso(request, reembolso_id):
    reembolso = get_object_or_404(ReembolsoEmpleado, id=reembolso_id)
    with transaction.atomic():
        ReciboCajaChica.objects.filter(reembolso=reembolso).update(
            devuelto_al_empleado=False, fecha_devolucion=None, reembolso=None
        )
        reembolso.delete()
    messages.warning(request, "El reembolso fue revertido. Los recibos vuelven a estar pendientes.")
    return redirect('control_gastos')


@login_required
def revertir_carta(request, carta_id):
    carta = get_object_or_404(CartaCobro, id=carta_id)
    with transaction.atomic():
        if carta.correspondencia:
            carta.correspondencia.delete()
        ReciboCajaChica.objects.filter(carta_cobro=carta).update(
            cobrado_al_cliente=False, fecha_cobro=None, carta_cobro=None
        )
        carta.delete()
    messages.warning(request, "La carta de cobro fue revertida. Los recibos vuelven a estar pendientes.")
    return redirect('control_gastos')


@login_required
def desanular_recibo(request, recibo_id):
    recibo = get_object_or_404(ReciboCajaChica, id=recibo_id)
    if recibo.devuelto_al_empleado or recibo.cobrado_al_cliente:
        messages.error(request, "No se puede desanular un recibo que ya fue reembolsado o cobrado.")
    else:
        recibo.estado = 'activo'
        recibo.save()
        messages.success(request, f"El recibo {recibo.numero} ha sido reactivado correctamente.")
    return redirect(request.META.get('HTTP_REFERER', 'control_gastos'))


@login_required
def confirmar_pago_reembolso(request, reembolso_id):
    reembolso = get_object_or_404(ReembolsoEmpleado, id=reembolso_id)
    if not reembolso.pagado:
        hoy = datetime.date.today()
        with transaction.atomic():
            reembolso.pagado = True
            reembolso.fecha_pago = hoy
            reembolso.save()
            ReciboCajaChica.objects.filter(reembolso=reembolso).update(
                devuelto_al_empleado=True, fecha_devolucion=hoy
            )
            messages.success(request, f"¡Reembolso {reembolso.numero_reembolso} PAGADO exitosamente!")
    return redirect('control_gastos')


@login_required
def confirmar_pago_carta(request, carta_id):
    carta = get_object_or_404(CartaCobro, id=carta_id)
    if not carta.cobrado:
        hoy = datetime.date.today()
        with transaction.atomic():
            carta.cobrado = True
            carta.fecha_pago = hoy
            carta.save()
            ReciboCajaChica.objects.filter(carta_cobro=carta).update(
                cobrado_al_cliente=True, fecha_cobro=hoy
            )
            messages.success(request, f"¡Carta de Cobro {carta.numero_carta} COBRADA exitosamente!")
    return redirect('control_gastos')


@login_required
def desmarcar_pago_reembolso(request, reembolso_id):
    reembolso = get_object_or_404(ReembolsoEmpleado, id=reembolso_id)
    if reembolso.pagado:
        with transaction.atomic():
            reembolso.pagado = False
            reembolso.fecha_pago = None
            reembolso.save()
            ReciboCajaChica.objects.filter(reembolso=reembolso).update(
                devuelto_al_empleado=False, fecha_devolucion=None
            )
            messages.warning(request, f"Se desmarcó el pago del Reembolso {reembolso.numero_reembolso}.")
    return redirect('control_gastos')


@login_required
def desmarcar_pago_carta(request, carta_id):
    carta = get_object_or_404(CartaCobro, id=carta_id)
    if carta.cobrado:
        with transaction.atomic():
            carta.cobrado = False
            carta.fecha_pago = None
            carta.save()
            ReciboCajaChica.objects.filter(carta_cobro=carta).update(
                cobrado_al_cliente=False, fecha_cobro=None
            )
            messages.warning(request, f"Se desmarcó el cobro de la Carta {carta.numero_carta}.")
    return redirect('control_gastos')


@login_required
def historial_reembolsos(request):
    reembolsos = ReembolsoEmpleado.objects.all().order_by('-id')
    reembolso_id = request.GET.get('id')
    reembolso_editar = get_object_or_404(ReembolsoEmpleado, id=reembolso_id) if reembolso_id else None
    return render(request, 'caja_chica/historial_reembolsos.html', {
        'reembolsos': reembolsos, 'reembolso_editar': reembolso_editar,
    })


@login_required
def imprimir_reembolso(request, reembolso_id):
    reembolso = get_object_or_404(ReembolsoEmpleado, id=reembolso_id)
    recibos = ReciboCajaChica.objects.filter(reembolso=reembolso, estado='activo')
    total_real = sum((r.total_pagado for r in recibos), Decimal('0.00'))
    if total_real != reembolso.total_reembolsado:
        reembolso.total_reembolsado = total_real
        reembolso.save()
    return render(request, 'caja_chica/imprimir_reembolso.html', {
        'reembolso': reembolso, 'recibos': recibos,
        'config_empresa': ConfiguracionEmpresa.objects.get_or_create(id=1)[0],
    })


@login_required
def rendicion_fondos(request):
    solicitudes_db = SolicitudCajaChica.objects.all().order_by('-id')
    sol_id = request.GET.get('id_sol')

    solicitudes = []
    for sol in solicitudes_db:
        recibos_sol = ReciboCajaChica.objects.filter(solicitud=sol)
        total_gastado_sol = sum((r.total_pagado for r in recibos_sol), Decimal('0.00'))
        saldo_ant = sol.saldo_anterior or Decimal('0.00')
        prestamo = sol.prestamo_tercero or Decimal('0.00')
        saldo_actual = sol.saldo_final if sol.estado == 'rendida' else (
            sol.importe_solicitado - total_gastado_sol + saldo_ant + prestamo
        )
        sol.total_gastado = total_gastado_sol
        sol.saldo_actual = saldo_actual
        solicitudes.append(sol)

    solicitud_sel = None
    recibos_vinculados = []
    total_gastado = Decimal('0.00')
    saldo = Decimal('0.00')

    if sol_id:
        solicitud_sel = get_object_or_404(SolicitudCajaChica, id=sol_id)
        recibos_vinculados = sorted(
            ReciboCajaChica.objects.filter(solicitud=solicitud_sel),
            key=lambda r: (_extraer_secuencia(r.numero, 0), r.id),
        )
        total_gastado = sum((r.total_pagado for r in recibos_vinculados), Decimal('0.00'))
        saldo_ant = solicitud_sel.saldo_anterior or Decimal('0.00')
        prestamo = solicitud_sel.prestamo_tercero or Decimal('0.00')
        saldo = solicitud_sel.importe_solicitado - total_gastado + saldo_ant + prestamo

    if request.method == 'POST' and request.POST.get('form_type') == 'guardar_nombres':
        if solicitud_sel and solicitud_sel.estado == 'abierta':
            solicitud_sel.rendido_de = request.POST.get('rendido_de', '').strip()
            solicitud_sel.rendido_a = request.POST.get('rendido_a', '').strip()
            solicitud_sel.saldo_anterior = clean_decimal(request.POST.get('saldo_anterior', '0'))
            solicitud_sel.prestamo_tercero = clean_decimal(request.POST.get('prestamo_tercero', '0'))
            solicitud_sel.save()
            messages.success(request, "Datos y saldos de la rendición actualizados correctamente.")
        return redirect(f'/caja-chica/rendicion/?id_sol={sol_id}')

    return render(request, 'caja_chica/rendicion_fondos.html', {
        'solicitudes': solicitudes, 'solicitud_sel': solicitud_sel,
        'recibos_vinculados': recibos_vinculados, 'total_gastado': total_gastado,
        'saldo': saldo, 'config_empresa': ConfiguracionEmpresa.objects.get_or_create(id=1)[0],
    })


@login_required
def imprimir_rendicion_completa(request, sol_id):
    solicitud = get_object_or_404(SolicitudCajaChica, id=sol_id)
    recibos = sorted(
        ReciboCajaChica.objects.filter(solicitud=solicitud),
        key=lambda r: (_extraer_secuencia(r.numero, 0), r.id),
    )
    total_gastado = sum((r.total_pagado for r in recibos), Decimal('0.00'))
    saldo_ant = solicitud.saldo_anterior or Decimal('0.00')
    prestamo = solicitud.prestamo_tercero or Decimal('0.00')
    saldo_calculado = solicitud.importe_solicitado - total_gastado + saldo_ant + prestamo
    saldo = solicitud.saldo_final if solicitud.estado == 'rendida' else saldo_calculado

    return render(request, 'caja_chica/print_rendicion_completa.html', {
        'solicitud': solicitud, 'recibos': recibos,
        'total_gastado': total_gastado, 'saldo': saldo,
        'config_empresa': ConfiguracionEmpresa.objects.get_or_create(id=1)[0],
        'fecha_actual': datetime.date.today(),
    })


@login_required
def vincular_recibos(request, sol_id):
    solicitud = get_object_or_404(SolicitudCajaChica, id=sol_id)
    if solicitud.estado == 'rendida':
        messages.error(request, "Esta solicitud ya está cerrada.")
        return redirect(f'/caja-chica/rendicion/?id_sol={solicitud.id}')

    todos_recibos = sorted(
        ReciboCajaChica.objects.all(),
        key=lambda r: (_extraer_secuencia(r.numero, 0), r.id),
    )
    recibos_vinculados = sorted(
        ReciboCajaChica.objects.filter(solicitud=solicitud),
        key=lambda r: (_extraer_secuencia(r.numero, 0), r.id),
    )

    if request.method == 'POST':
        recibo_id = request.POST.get('recibo_id')
        accion = request.POST.get('accion')
        if recibo_id:
            recibo = get_object_or_404(ReciboCajaChica, id=recibo_id)
            with transaction.atomic():
                if accion == 'vincular':
                    recibo.solicitud = solicitud
                elif accion == 'desvincular':
                    recibo.solicitud = None
                recibo.save()
        return redirect(f'/caja-chica/rendicion/vincular/{solicitud.id}/')

    return render(request, 'caja_chica/vincular_recibos.html', {
        'solicitud': solicitud, 'recibos_vinculados': recibos_vinculados, 'todos_recibos': todos_recibos,
    })


@login_required
def desvincular_recibo(request, rec_id):
    recibo = get_object_or_404(ReciboCajaChica, id=rec_id)
    if recibo.solicitud and recibo.solicitud.estado == 'abierta':
        sol_id = recibo.solicitud.id
        recibo.solicitud = None
        recibo.save()
        messages.success(request, f"Recibo {recibo.numero} desvinculado.")
        return redirect(f'/caja-chica/rendicion/vincular/{sol_id}/')
    messages.error(request, "No se puede desvincular de una rendición cerrada.")
    return redirect('rendicion_fondos')


@login_required
def cerrar_rendicion(request, sol_id):
    solicitud = get_object_or_404(SolicitudCajaChica, id=sol_id)
    if request.method == 'POST' and solicitud.estado == 'abierta':
        with transaction.atomic():
            if 'rendido_de' in request.POST:
                solicitud.rendido_de = request.POST.get('rendido_de', '').strip()
            if 'rendido_a' in request.POST:
                solicitud.rendido_a = request.POST.get('rendido_a', '').strip()
            if 'saldo_anterior' in request.POST:
                solicitud.saldo_anterior = clean_decimal(request.POST.get('saldo_anterior', '0'))
            if 'prestamo_tercero' in request.POST:
                solicitud.prestamo_tercero = clean_decimal(request.POST.get('prestamo_tercero', '0'))

            recibos = ReciboCajaChica.objects.filter(solicitud=solicitud)
            total_gastado = sum((r.total_pagado for r in recibos), Decimal('0.00'))

            saldo_final = (
                solicitud.importe_solicitado
                - total_gastado
                + (solicitud.saldo_anterior or Decimal('0.00'))
                + (solicitud.prestamo_tercero or Decimal('0.00'))
            )

            solicitud.saldo_final = saldo_final
            solicitud.estado = 'rendida'
            solicitud.save()

            siguiente_abierta = SolicitudCajaChica.objects.filter(
                estado='abierta', id__gt=solicitud.id
            ).order_by('id').first()
            if siguiente_abierta and (siguiente_abierta.saldo_anterior or Decimal('0.00')) == Decimal('0.00'):
                siguiente_abierta.saldo_anterior = solicitud.saldo_final
                siguiente_abierta.save()

            messages.success(request, f"Rendición cerrada. Saldo Caja Chica para la siguiente rendición: Bs. {solicitud.saldo_final:.2f}")
    return redirect(f'/caja-chica/rendicion/?id_sol={solicitud.id}')


@login_required
def revertir_rendicion(request, sol_id):
    solicitud = get_object_or_404(SolicitudCajaChica, id=sol_id)
    if solicitud.estado == 'rendida':
        with transaction.atomic():
            solicitud.estado = 'abierta'
            solicitud.saldo_final = Decimal('0.00')
            solicitud.save()
            messages.warning(request, f"La rendición {solicitud.numero_solicitud} ha sido REVERTIDA a estado ABIERTO.")
    return redirect(f'/caja-chica/rendicion/?id_sol={solicitud.id}')


@login_required
def cartas_cobro_dashboard(request, carta_id=None):
    cartas = CartaCobro.objects.select_related('cliente', 'correspondencia').all().order_by('-id')
    carta_sel = None
    recibos = []
    cliente = None
    fecha_formateada = ""
    correlativo_carta = ""

    if carta_id:
        carta_sel = get_object_or_404(CartaCobro, id=carta_id)
        recibos = sorted(
            ReciboCajaChica.objects.filter(carta_cobro=carta_sel),
            key=lambda r: (_extraer_secuencia(r.numero, 0), r.id),
        )
        cliente = carta_sel.cliente

        f = carta_sel.correspondencia.fecha if carta_sel.correspondencia else carta_sel.fecha_emision
        fecha_formateada = f"Santa Cruz de la Sierra, {f.day} de {MESES_ES[f.month]} del {f.year}"

        if carta_sel.correspondencia:
            correlativo_carta = f"{carta_sel.correspondencia.unidad_cites} {carta_sel.correspondencia.correlativo_completo}"
        else:
            correlativo_carta = carta_sel.numero_carta or ""

    return render(request, 'caja_chica/carta_cobro.html', {
        'cartas': cartas, 'carta': carta_sel, 'recibos': recibos,
        'cliente': cliente, 'fecha_formateada': fecha_formateada,
        'correlativo_carta': correlativo_carta,
        'config_empresa': ConfiguracionEmpresa.objects.get_or_create(id=1)[0],
    })


@login_required
def imprimir_recibo_pdf(request, recibo_id, tipo):
    recibo = get_object_or_404(ReciboCajaChica, id=recibo_id)
    copias = []

    if tipo == 'orig_copia':
        copias = [{'recibo': recibo, 'etiqueta': 'ORIGINAL'}, {'recibo': recibo, 'etiqueta': 'COPIA'}]
    elif tipo == 'lote':
        siguiente = ReciboCajaChica.objects.filter(id__gt=recibo.id).order_by('id').first()
        copias = [{'recibo': recibo, 'etiqueta': 'ORIGINAL'}]
        copias.append({'recibo': siguiente, 'etiqueta': 'ORIGINAL' if siguiente else 'SIGUIENTE'})

    return render(request, 'caja_chica/print_recibo.html', {
        'copias': copias, 'config_empresa': ConfiguracionEmpresa.objects.get_or_create(id=1)[0],
    })


@login_required
def imprimir_recibo_rango(request):
    inicio = request.GET.get('inicio')
    fin = request.GET.get('fin')
    modo = request.GET.get('modo', 'correlativo')

    try:
        seq_inicio = _extraer_secuencia(inicio, -1)
        seq_fin = _extraer_secuencia(fin, -1)
        if seq_inicio < 0 or seq_fin < 0:
            raise ValueError("Rango inválido")

        if seq_inicio > seq_fin:
            seq_inicio, seq_fin = seq_fin, seq_inicio

        recibos_filtrados = [
            r for r in ReciboCajaChica.objects.all()
            if seq_inicio <= _extraer_secuencia(r.numero, -1) <= seq_fin
        ]
        recibos_filtrados.sort(key=lambda r: (_extraer_secuencia(r.numero, 0), r.id))

        copias = []
        for recibo in recibos_filtrados:
            copias.append({'recibo': recibo, 'etiqueta': 'ORIGINAL'})
            if modo == 'orig_copia':
                copias.append({'recibo': recibo, 'etiqueta': 'COPIA'})

        if not copias:
            messages.warning(request, f"No se encontraron recibos en el rango {inicio} al {fin}.")
            return redirect('caja_chica_dashboard')

        return render(request, 'caja_chica/print_recibo.html', {
            'copias': copias, 'config_empresa': ConfiguracionEmpresa.objects.get_or_create(id=1)[0],
        })
    except (ValueError, TypeError):
        messages.error(request, "Rango de números inválido.")
        return redirect('caja_chica_dashboard')