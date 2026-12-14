from django import template
from apps.core.relatorios import estilo_situacao_carga

register = template.Library()
register.filter('badge_carga', estilo_situacao_carga)
