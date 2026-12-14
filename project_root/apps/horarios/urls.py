from django.urls import path

from . import views

app_name = 'horarios'

urlpatterns = [
    path('', views.ListaMatrizesView.as_view(), name='lista'),
    path('matriz/<int:pk>/', views.PlanejamentoView.as_view(), name='planejamento'),
    path('matriz/<int:pk>/validar/', views.ValidarGradeView.as_view(), name='validar'),
    path('matriz/<int:pk>/destinos/', views.DestinosView.as_view(), name='destinos'),
    path('matriz/<int:pk>/salvar/', views.SalvarGradeView.as_view(), name='salvar'),
    path('matriz/<int:pk>/finalizar/', views.FinalizarGradeView.as_view(), name='finalizar'),
    path('matriz/<int:pk>/reabrir/', views.ReabrirGradeView.as_view(), name='reabrir'),
    path('matriz/<int:pk>/alternativa/', views.CriarGradeAlternativaView.as_view(), name='alternativa'),
    path('matriz/<int:pk>/alternativa/excluir/', views.ExcluirGradeAlternativaView.as_view(), name='alternativa_excluir'),
    path('matriz/<int:pk>/xlsx/', views.ExportarXlsxMatrizView.as_view(), name='xlsx_matriz'),
    path('matriz/<int:pk>/imprimir/', views.ImprimirMatrizView.as_view(), name='imprimir_matriz'),
    path('plano/<int:pk>/xlsx/', views.ExportarXlsxPlanoView.as_view(), name='xlsx_plano'),
    path('plano/<int:pk>/imprimir/', views.ImprimirPlanoView.as_view(), name='imprimir_plano'),
]
