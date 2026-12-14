"""Amplia as unidades TST com cenários de relatório e grades semanais."""
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.allocations import services as alocacoes
from apps.allocations.models import AlocacaoTurmaDocente
from apps.courses.models import Course, CourseUnit, CurricularComponent, CurriculumMatrix, MatrixComponent
from apps.extra_curricular.models import AtividadeExtensionista, OrientacaoTCC, PendenciaExtra
from apps.horarios import services as horarios
from apps.horarios.models import PlanejamentoHorario
from apps.professors.models import ContractType, Professor
from apps.core.models import (
    AtividadeEstagioSupervisao, ExcecaoCargaUnidade, OcupacaoEquipeDiretiva,
    ReadaptacaoProfessor, TipoCargoDiretivo, Unidade,
)
from .seed_dados_teste import NOMES


DISCIPLINAS = (
    'Fundamentos da Educação', 'Língua Portuguesa e Produção de Texto',
    'Psicologia do Desenvolvimento e da Aprendizagem', 'Didática e Práticas Pedagógicas',
    'Tecnologias Digitais na Educação', 'Metodologia da Pesquisa Científica',
    'História da Educação Brasileira', 'Educação Inclusiva e Acessibilidade',
    'Currículo, Cultura e Sociedade', 'Avaliação da Aprendizagem',
    'Gestão e Organização do Trabalho Pedagógico', 'Práticas de Leitura e Letramento',
)
HORAS_TCC = {0: 6, 2: 7, 5: Decimal('2.5'), 8: 8, 9: 6, 10: 6, 11: 6}


class Command(BaseCommand):
    help = 'Cria docentes DEMO-REL, atividades, RAT e grades nas unidades locais TST.'

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG or settings.DATABASES['default']['ENGINE'] != 'django.db.backends.sqlite3':
            raise CommandError('Este gerador usa o banco SQLite local de desenvolvimento.')
        unidades = list(Unidade.objects.filter(sigla__startswith='TST-').order_by('sigla'))
        if not unidades:
            raise CommandError('Cadastre primeiro as unidades com seed_dados_teste.')
        desup = User.objects.filter(perfil='DESUP', is_active=True).order_by('pk').first()
        if desup is None:
            raise CommandError('É necessário um usuário DESUP local para identificar as autorizações.')
        hoje = timezone.localdate()
        semestre = alocacoes.semestre_atual()
        inicio = hoje.replace(month=1 if hoje.month <= 6 else 7, day=1)
        contrato, _ = ContractType.objects.get_or_create(
            nome='DEMO RELATÓRIOS · 20h', defaults={
                'max_class_hours': 10, 'max_total_hours': 20, 'max_classes': 4,
                'regime_trabalho': '20h', 'dias_presenca_obrigatorios': 2,
            },
        )
        cargo, _ = TipoCargoDiretivo.objects.get_or_create(
            codigo='DEMO_REL_COORDENACAO',
            defaults={'nome': 'Coordenação pedagógica (Demo Relatórios)', 'carga_reducao_horas': 6},
        )
        for indice, unidade in enumerate(unidades):
            curso, _ = Course.objects.get_or_create(
                sigla=f'REL-{unidade.sigla}', defaults={'nome': f'Pedagogia e Educação (Demo {unidade.sigla})'},
            )
            CourseUnit.objects.get_or_create(unidade=unidade, curso=curso)
            professores = []
            for n in range(12):
                professor, _ = Professor.objects.get_or_create(
                    id_funcional=f'DEMO-REL-{unidade.sigla}-{n+1:02}',
                    defaults={
                        'rh_nome': f'{NOMES[(indice*12+n) % len(NOMES)]} (Demo {unidade.sigla})',
                        'rh_matricula': f'REL-{unidade.pk}-{n+1:02}',
                        'unidade_principal': unidade, 'tipo_contrato': contrato,
                        'nivel_ensino_origem': 'SUPERIOR', 'ha': 10,
                    },
                )
                professor.unidades.add(unidade)
                professor.cursos.add(curso)
                professores.append(professor)
                if n in HORAS_TCC or n == 4:
                    pendencia, _ = PendenciaExtra.objects.get_or_create(
                        professor=professor, semestre=semestre, defaults={
                            'unidade': unidade, 'status': 'APROVADO', 'criado_por': desup,
                            'sei_numero': f'SEI-999999/{indice*100+n+1:06}/{hoje.year}',
                        },
                    )
                    if n == 4:
                        AtividadeExtensionista.objects.get_or_create(
                            pendencia=pendencia, defaults={'num_estudantes': 8, 'horas_aprovadas': 4,
                                                         'parecer_desup': 'APROVADO', 'bloqueado': True},
                        )
                    else:
                        horas = Decimal(str(HORAS_TCC[n]))
                        OrientacaoTCC.objects.get_or_create(
                            pendencia=pendencia, defaults={
                                'num_orientandos': int(horas*2), 'horas_aprovadas': horas,
                                'parecer_desup': 'APROVADO', 'bloqueado': True,
                            },
                        )
                if n in (4, 9):
                    ExcecaoCargaUnidade.objects.get_or_create(
                        professor=professor, unidade=unidade, data_inicio=inicio,
                        defaults={'status': 'APROVADA', 'horas_adicionais': 8 if n == 4 else 2,
                                  'ingresso_externo': n == 4, 'solicitado_por': desup, 'decidido_por': desup,
                                  'decidido_em': timezone.now(),
                                  'justificativa': 'Autorização fictícia para visualização dos relatórios.'},
                    )
                if n == 3:
                    OcupacaoEquipeDiretiva.objects.get_or_create(
                        professor=professor, unidade=unidade, cargo=cargo, data_inicio=inicio,
                        defaults={'carga_reducao_horas': 6, 'criado_por': desup,
                                  'observacoes': 'Ocupação fictícia para demonstração.'},
                    )
                if n == 6:
                    AtividadeEstagioSupervisao.objects.get_or_create(
                        professor=professor, unidade=unidade, semestre=semestre, data_inicio=inicio,
                        defaults={'tipo': 'SUPERVISAO_ESTAGIO', 'num_estudantes': 12,
                                  'carga_horaria_semanal': 6, 'criado_por': desup,
                                  'observacoes': 'Supervisão fictícia para demonstração.'},
                    )
                if n == 11:
                    professor.unidades.add(unidades[(indice+1) % len(unidades)])
            self._grades(unidade, curso, professores, semestre, desup)
            self._carencia(unidade, semestre)
            readaptado, _ = Professor.objects.get_or_create(
                id_funcional=f'DEMO-REL-{unidade.sigla}-READ',
                defaults={'rh_nome': f'Mariana de Oliveira (Demo Readaptação {unidade.sigla})',
                          'unidade_principal': unidade, 'tipo_contrato': contrato},
            )
            readaptado.unidades.add(unidade)
            ReadaptacaoProfessor.objects.get_or_create(
                professor=readaptado, data_inicio=inicio,
                defaults={'criado_por': desup, 'justificativa_administrativa': 'Readaptação fictícia para demonstração.'},
            )
        self.stdout.write(self.style.SUCCESS(
            f'Demonstração pronta em {len(unidades)} unidades, semestre {semestre}. '
            'Docentes DEMO-REL, cursos REL- e grades finalizadas nos três turnos.'
        ))

    def _grades(self, unidade, curso, professores, semestre, desup):
        for grupo, turno in enumerate(('M', 'T', 'N')):
            matriz, _ = CurriculumMatrix.objects.get_or_create(
                nome=f'DEMO-REL-{unidade.sigla}-{turno}-{semestre}',
                defaults={'curso': curso, 'turno': turno, 'periodo_letivo': semestre,
                          'is_vigente': True, 'is_rascunho': False},
            )
            matriz.unidades.add(unidade)
            componentes = []
            for posicao in range(4):
                n = grupo*4+posicao
                catalogo, _ = CurricularComponent.objects.get_or_create(
                    codigo=f'DEMO-REL-{unidade.sigla}-{n+1:02}',
                    defaults={'nome': f'{DISCIPLINAS[n]} (Demo)', 'carga_horaria_padrao': 80},
                )
                componente, _ = MatrixComponent.objects.get_or_create(
                    matriz=matriz, componente_curricular=catalogo,
                    defaults={'periodo': '1º Período', 'codigo': catalogo.codigo, 'carga_horaria': 80,
                              'carga_horaria_semanal': 4, 'quantidade_turmas': 1},
                )
                if not AlocacaoTurmaDocente.objects.filter(
                    componente_matriz=componente, alocacao_curricular__unidade=unidade,
                    alocacao_curricular__semestre=semestre,
                ).exists():
                    alocacoes.definir_escolha(componente, unidade, str(professores[n].pk))
                componentes.append((componente, professores[n]))
            carga = horarios.CargaMatriz(matriz, unidade, semestre)
            periodo = carga.periodos[0]
            if PlanejamentoHorario.objects.filter(matriz=matriz, unidade=unidade, ano_semestre=semestre).exists():
                continue
            tempos = horarios.tempos_do_turno(unidade, turno)
            if len(tempos) < 4:
                raise CommandError(f'O turno {turno} de {unidade.sigla} precisa de quatro tempos configurados.')
            aulas = [
                {'c': componente.pk, 'd': professor.pk, 'dia': posicao+2, 't': tempo.pk,
                 'sala': f'Demo {unidade.sigla} · Sala {grupo+1}01'}
                for posicao, (componente, professor) in enumerate(componentes) for tempo in tempos[:4]
            ]
            horarios.finalizar(carga, periodo, None, '', aulas, usuario=desup)

    def _carencia(self, unidade, semestre):
        curso, _ = Course.objects.get_or_create(
            sigla=f'REL-CAR-{unidade.sigla}', defaults={'nome': f'Formação Docente (Demo Carência {unidade.sigla})'},
        )
        CourseUnit.objects.get_or_create(curso=curso, unidade=unidade)
        matriz, _ = CurriculumMatrix.objects.get_or_create(
            nome=f'DEMO-REL-CARENCIA-{unidade.sigla}-{semestre}',
            defaults={'curso': curso, 'turno': 'N', 'is_vigente': True, 'is_rascunho': False, 'periodo_letivo': semestre},
        )
        matriz.unidades.add(unidade)
        for n, nome in enumerate(('Prática de Ensino e Estágio Supervisionado', 'Pesquisa e Educação')):
            componente, criado = MatrixComponent.objects.get_or_create(
                matriz=matriz, nome_temporario=f'{nome} (Demo)',
                defaults={'periodo': '1º Período', 'carga_horaria': 60, 'carga_horaria_semanal': 3,
                          'quantidade_turmas': 1},
            )
            if criado and n == 0:
                alocacoes.definir_escolha(componente, unidade, alocacoes.SEM_PROFESSOR)
