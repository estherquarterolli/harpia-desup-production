from apps.accounts.admin import HarpiaModelAdmin, admin_site

from .models import HorarioAula, PlanejamentoHorario, TempoAula


class TempoAulaAdmin(HarpiaModelAdmin):
    list_display = ('turno', 'numero', 'inicio', 'fim', 'unidade')
    list_filter = ('turno', 'unidade')
    ordering = ('unidade', 'turno', 'numero')


class PlanejamentoHorarioAdmin(HarpiaModelAdmin):
    list_display = ('matriz', 'periodo', 'turma_rotulo', 'turno', 'ano_semestre', 'status', 'unidade')
    list_filter = ('status', 'ano_semestre', 'unidade', 'turno')
    search_fields = ('matriz__nome', 'periodo', 'turma_rotulo')


class HorarioAulaAdmin(HarpiaModelAdmin):
    list_display = ('planejamento', 'componente_matriz', 'docente', 'dia', 'tempo', 'sala')
    list_filter = ('dia', 'planejamento__ano_semestre')
    autocomplete_fields = ('docente',)


admin_site.register(TempoAula, TempoAulaAdmin)
admin_site.register(PlanejamentoHorario, PlanejamentoHorarioAdmin)
admin_site.register(HorarioAula, HorarioAulaAdmin)
