from django.urls import path
from . import views

urlpatterns = [
    path('', views.lista_correspondencia, name='lista_correspondencia'),
    path('crear/', views.crear_correspondencia, name='crear_correspondencia'),
    path('acta-entrega/', views.crear_acta_entrega, name='crear_acta_entrega'),
    path('acta-entrega/<int:carta_id>/', views.ver_acta_entrega, name='ver_acta_entrega'),
    path('acta-entrega/editar/<int:carta_id>/', views.editar_acta_entrega, name='editar_acta_entrega'),
    path('listas-predefinidas/', views.listas_predefinidas_acta, name='listas_predefinidas_acta'),
    path('masiva/', views.generacion_masiva, name='generacion_masiva'),
    path('pdf/<int:carta_id>/', views.generar_pdf_carta, name='generar_pdf_carta'),
    path('editar/<int:carta_id>/', views.editar_correspondencia, name='editar_correspondencia'),
    path('anular/<int:carta_id>/', views.anular_correspondencia, name='anular_correspondencia'),
    path('eliminar/<int:carta_id>/', views.eliminar_correspondencia, name='eliminar_correspondencia'),
]