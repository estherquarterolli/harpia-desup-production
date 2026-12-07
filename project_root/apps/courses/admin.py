from django.contrib import admin
from unfold.admin import TabularInline
from apps.accounts.admin import HarpiaModelAdmin, admin_site
from .models import Course, CurricularComponent, CurriculumMatrix, MatrixComponent, ClassGroup, CourseUnit

class CourseAdmin(HarpiaModelAdmin):
    list_display = ('nome', 'sigla', 'modalidade')
    list_filter = ('modalidade',)
    search_fields = ('nome', 'sigla')

class CourseUnitAdmin(HarpiaModelAdmin):
    list_display = ('curso', 'unidade', 'ativo')
    search_fields = ('curso__nome', 'curso__sigla', 'unidade__nome')
    list_filter = ('unidade', 'ativo')

class CurricularComponentAdmin(HarpiaModelAdmin):
    list_display = ('nome', 'codigo', 'carga_horaria_padrao', 'creditos')
    search_fields = ('nome', 'codigo')
    filter_horizontal = ('pre_requisitos',)

class MatrixComponentInline(TabularInline):
    model = MatrixComponent
    extra = 1
    autocomplete_fields = ('componente_curricular', 'curso_compartilhado')
    filter_horizontal = ('pre_requisitos',)
    fields = (
        'componente_curricular',
        'codigo',
        'periodo',
        'carga_horaria',
        'creditos',
        'pre_requisitos',
        'compartilhado',
        'curso_compartilhado',
        'carga_horaria_semanal',
        'distribuicao_semanal',
        'area_conhecimento',
        'na_regencia',
        'status',
    )

class CurriculumMatrixAdmin(HarpiaModelAdmin):
    list_display = ('curso', 'turno', 'total_componentes')
    list_filter = ('curso', 'turno')
    search_fields = ('curso__nome', 'curso__sigla', 'unidades__nome')
    inlines = (MatrixComponentInline,)

class MatrixComponentAdmin(HarpiaModelAdmin):
    list_display = (
        'matriz',
        'componente_curricular',
        'codigo',
        'periodo',
        'carga_horaria',
        'creditos',
        'quantidade_turmas',
        'area_conhecimento',
        'na_regencia',
        'compartilhado',
        'status',
    )
    list_filter = ('status', 'compartilhado', 'na_regencia', 'matriz__curso')
    search_fields = (
        'componente_curricular__nome',
        'codigo',
        'matriz__curso__nome',
        'matriz__curso__sigla',
    )
    autocomplete_fields = ('matriz', 'componente_curricular', 'curso_compartilhado')
    filter_horizontal = ('pre_requisitos',)

class ClassGroupAdmin(HarpiaModelAdmin):
    list_display = ('identificador', 'matriz_curricular', 'unidade', 'etapa', 'docente_regente', 'ano_semestre')
    list_filter = ('ano_semestre', 'unidade')
    raw_id_fields = ('docente_regente',)

admin_site.register(Course, CourseAdmin)
admin_site.register(CourseUnit, CourseUnitAdmin)
admin_site.register(CurricularComponent, CurricularComponentAdmin)
admin_site.register(CurriculumMatrix, CurriculumMatrixAdmin)
admin_site.register(MatrixComponent, MatrixComponentAdmin)
admin_site.register(ClassGroup, ClassGroupAdmin)
