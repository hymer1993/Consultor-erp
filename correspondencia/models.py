from django.db import models, transaction
from django.utils import timezone


def anio_actual():
    return timezone.localdate().year


class ControlCorrespondencia(models.Model):
    TIPO_CARTA_CHOICES = [
        ('COBRO', 'Cobro de Honorarios'),
        ('PROPUESTA', 'Propuesta de Servicios'),
        ('INFORME', 'Informe General'),
        ('ACTA_ENTREGA', 'Acta de Entrega de Documentos'),
    ]

    tipo_carta = models.CharField(
        max_length=20,
        choices=TIPO_CARTA_CHOICES,
        default='COBRO',
        verbose_name="Tipo de Documento",
    )
    gestion = models.IntegerField(default=anio_actual, verbose_name="Gestión")
    numero = models.IntegerField(editable=False, null=True, blank=True, verbose_name="Nro Correlativo")
    unidad_cites = models.CharField(max_length=50, default="GG/BT&A/OF.", verbose_name="Unidad / CITES")

    destino = models.CharField(max_length=200, verbose_name="Destino (Cliente)")
    nit = models.CharField(max_length=50, blank=True, null=True, verbose_name="NIT")

    numero_factura = models.CharField(max_length=50, blank=True, null=True, verbose_name="Nº de Factura")
    fecha_factura = models.DateField(blank=True, null=True, verbose_name="Fecha de Factura")

    factura_pdf = models.FileField(
        upload_to='facturas_pdf/',
        blank=True,
        null=True,
        verbose_name="Adjuntar Factura (PDF)",
    )

    fecha = models.DateField(default=timezone.now, verbose_name="Fecha de la Carta")
    objeto = models.CharField(max_length=300, verbose_name="Objeto / Referencia")
    monto = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
        verbose_name="Monto (Bs)",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["gestion", "numero"],
                name="unique_correlativo_por_gestion",
            )
        ]

    def save(self, *args, **kwargs):
        if not self.gestion:
            fecha_ref = self.fecha
            if hasattr(fecha_ref, "year"):
                self.gestion = fecha_ref.year
            else:
                self.gestion = timezone.localdate().year

        if not self.pk:
            with transaction.atomic():
                ultimo = (
                    ControlCorrespondencia.objects.select_for_update()
                    .filter(gestion=self.gestion)
                    .order_by("-numero")
                    .first()
                )
                self.numero = (ultimo.numero + 1) if ultimo and ultimo.numero else 1
                super().save(*args, **kwargs)
                return

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.unidad_cites} {self.correlativo_completo}"

    @property
    def correlativo_completo(self):
        return f"No. {str(self.numero).zfill(3)}/{self.gestion}"


class PlantillaActaEntrega(models.Model):
    """Listas predefinidas creadas conforme se presenten los casos (ej: Planilla Caja Nacional)."""

    nombre = models.CharField(max_length=150, unique=True, verbose_name="Nombre de Lista Predefinida")
    item_por_defecto = models.CharField(
        max_length=50,
        default="3 DOCUMENTOS",
        verbose_name="Ítem por Defecto",
    )
    documentos_predefinidos = models.TextField(
        verbose_name="Documentos Predefinidos",
        help_text="Ej: FORMULARIO, PLANILLA Y DEPÓSITO",
    )
    observaciones_por_defecto = models.CharField(
        max_length=200,
        default="DOCUMENTOS ORIGINALES",
        blank=True,
        verbose_name="Observaciones por Defecto",
    )

    class Meta:
        verbose_name = "Lista Predefinida de Acta"
        verbose_name_plural = "Listas Predefinidas de Acta"
        ordering = ["nombre"]

    def __str__(self):
        return f"{self.nombre} ({self.item_por_defecto})"


class DetalleActaEntrega(models.Model):
    correspondencia = models.OneToOneField(
        ControlCorrespondencia,
        on_delete=models.CASCADE,
        related_name="detalle_acta",
    )
    departamento = models.CharField(max_length=100, default="SANTA CRUZ")
    tipo_documento_general = models.CharField(
        max_length=200,
        default="DOCUMENTOS GESTIÓN 2026",
    )
    representante_legal = models.CharField(max_length=200, blank=True, default="")
    actividad_principal = models.CharField(max_length=200, blank=True, default="")
    domicilio_tributario = models.CharField(max_length=250, blank=True, default="")
    telefono = models.CharField(max_length=80, blank=True, default="")
    entregado_por = models.CharField(max_length=150, blank=True, default="")
    recibido_por = models.CharField(max_length=150, blank=True, default="")

    def __str__(self):
        return f"Acta {self.correspondencia} - {self.correspondencia.destino}"


class ItemActaEntrega(models.Model):
    correspondencia = models.ForeignKey(
        ControlCorrespondencia,
        on_delete=models.CASCADE,
        related_name="items_acta",
    )
    orden = models.PositiveIntegerField(default=1)
    item_texto = models.CharField(max_length=80, default="3 DOCUMENTOS")
    documentos_presentados = models.TextField()
    periodo = models.CharField(max_length=50, blank=True, default="")
    gestion = models.CharField(max_length=20, blank=True, default="2026")
    observaciones = models.CharField(max_length=200, blank=True, default="DOCUMENTOS ORIGINALES")

    class Meta:
        ordering = ["orden", "id"]

    def __str__(self):
        return f"{self.item_texto} - {self.periodo}/{self.gestion}"