from django.db import models
from clientes.models import Cliente


class Feriado(models.Model):
    fecha = models.DateField(unique=True)
    nombre = models.CharField(max_length=120)
    ambito = models.CharField(max_length=30, default="NACIONAL")

    class Meta:
        ordering = ["fecha"]

    def __str__(self):
        return f"{self.fecha:%d/%m/%Y} - {self.nombre}"


class VencimientoManual(models.Model):
    CATEGORIAS = [
        ("FINIQUITO", "Finiquito"),
        ("TRAMITE", "Trámite"),
        ("LABORAL", "Laboral"),
        ("OTRO", "Otro"),
    ]

    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vencimientos_manuales",
    )
    titulo = models.CharField(max_length=150)
    categoria = models.CharField(max_length=20, choices=CATEGORIAS, default="FINIQUITO")
    fecha_vencimiento = models.DateField()
    notas = models.CharField(max_length=255, blank=True)
    completado = models.BooleanField(default=False)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["fecha_vencimiento", "id"]

    def __str__(self):
        return f"{self.titulo} ({self.fecha_vencimiento:%d/%m/%Y})"


class TramitePendiente(models.Model):
    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tramites_pendientes",
    )
    institucion = models.CharField(
        max_length=100,
        blank=True,
        help_text="Ej. CNS, Gestora, SIN, Ministerio de Trabajo, Alcaldía",
    )
    mes_referencia = models.DateField(
        help_text="Primer día del mes del calendario, ej. 2026-12-01"
    )
    descripcion = models.CharField(max_length=220)
    fecha_objetivo = models.DateField(null=True, blank=True)
    completado = models.BooleanField(default=False)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["completado", "fecha_objetivo", "id"]

    def __str__(self):
        return self.descripcion


class ExcepcionVencimientoMes(models.Model):
    OBLIGACIONES = [
        ("CNS", "Caja Nacional de Salud (CNS)"),
        ("GESTORA", "Gestora Pública"),
        ("BANCARIZACION", "Bancarización"),
        ("LCV", "Libros de Compras"),
        ("SUBSIDIOS", "Subsidios"),
        ("MIN_TRABAJO", "Ministerio de Trabajo"),
        ("AGUINALDO", "Aguinaldo"),
    ]

    anio = models.PositiveIntegerField()
    mes = models.PositiveSmallIntegerField()
    obligacion = models.CharField(max_length=20, choices=OBLIGACIONES)
    fecha_excepcion = models.DateField()
    motivo = models.CharField(max_length=160, blank=True, help_text="Ej. Cierre de fin de año CNS")

    class Meta:
        unique_together = ("anio", "mes", "obligacion")
        ordering = ["fecha_excepcion", "obligacion"]

    def __str__(self):
        return f"{self.get_obligacion_display()} ({self.mes:02d}/{self.anio}) → {self.fecha_excepcion:%d/%m/%Y}"