from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from caja_chica.models import ConfiguracionEmpresa

@login_required
def dashboard(request):
    config_empresa, _ = ConfiguracionEmpresa.objects.get_or_create(id=1)
    return render(request, 'inicio.html', {
        'config_empresa': config_empresa
    })