from django.urls import path
from . import views

app_name = "calendario"

urlpatterns = [
    path("", views.calendario_mensual, name="mensual"),
    path("<int:anio>/<int:mes>/", views.calendario_mensual, name="mensual_fecha"),
    path("<int:anio>/<int:mes>/manual/nuevo/", views.agregar_manual, name="agregar_manual"),
    path("<int:anio>/<int:mes>/manual/<int:pk>/toggle/", views.toggle_manual, name="toggle_manual"),
    path("<int:anio>/<int:mes>/tramite/nuevo/", views.agregar_tramite, name="agregar_tramite"),
    path("<int:anio>/<int:mes>/tramite/<int:pk>/toggle/", views.toggle_tramite, name="toggle_tramite"),
    path("<int:anio>/<int:mes>/feriado/nuevo/", views.agregar_feriado, name="agregar_feriado"),
    path("<int:anio>/<int:mes>/excepcion/guardar/", views.guardar_excepcion_mes, name="guardar_excepcion_mes"),
    path("<int:anio>/<int:mes>/excepcion/<int:pk>/eliminar/", views.eliminar_excepcion_mes, name="eliminar_excepcion_mes"),
]