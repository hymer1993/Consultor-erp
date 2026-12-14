from django import forms
from .models import VencimientoManual, TramitePendiente, Feriado, ExcepcionVencimientoMes


class VencimientoManualForm(forms.ModelForm):
    class Meta:
        model = VencimientoManual
        fields = ["cliente", "titulo", "categoria", "fecha_vencimiento", "notas"]
        widgets = {
            "cliente": forms.Select(),
            "titulo": forms.TextInput(attrs={"placeholder": "Ej. Finiquito Juan Pérez"}),
            "categoria": forms.Select(),
            "fecha_vencimiento": forms.DateInput(attrs={"type": "date"}),
            "notas": forms.TextInput(attrs={"placeholder": "Detalle opcional..."}),
        }


class TramitePendienteForm(forms.ModelForm):
    class Meta:
        model = TramitePendiente
        fields = ["institucion", "cliente", "descripcion", "fecha_objetivo"]
        widgets = {
            "institucion": forms.TextInput(attrs={"placeholder": "Ej. CNS, SIN, Gestora, Min. Trabajo"}),
            "cliente": forms.Select(),
            "descripcion": forms.TextInput(attrs={"placeholder": "Ej. Actualización de afiliación / planilla"}),
            "fecha_objetivo": forms.DateInput(attrs={"type": "date"}),
        }


class FeriadoForm(forms.ModelForm):
    class Meta:
        model = Feriado
        fields = ["fecha", "nombre", "ambito"]
        widgets = {
            "fecha": forms.DateInput(attrs={"type": "date"}),
            "nombre": forms.TextInput(attrs={"placeholder": "Ej. Feriado nacional"}),
            "ambito": forms.TextInput(),
        }


class ExcepcionVencimientoMesForm(forms.ModelForm):
    class Meta:
        model = ExcepcionVencimientoMes
        fields = ["obligacion", "fecha_excepcion", "motivo"]
        widgets = {
            "obligacion": forms.Select(),
            "fecha_excepcion": forms.DateInput(attrs={"type": "date"}),
            "motivo": forms.TextInput(attrs={"placeholder": "Ej. Atención CNS hasta antes de fin de año"}),
        }