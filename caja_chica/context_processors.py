from .models import ConfiguracionEmpresa


def empresa_context(request):
    config_empresa = ConfiguracionEmpresa.objects.first()
    return {"config_empresa": config_empresa}