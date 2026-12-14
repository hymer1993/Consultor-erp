# calendario/admin.py
from django.contrib import admin
from .models import Feriado, VencimientoManual, TramitePendiente

admin.site.register(Feriado)
admin.site.register(VencimientoManual)
admin.site.register(TramitePendiente)