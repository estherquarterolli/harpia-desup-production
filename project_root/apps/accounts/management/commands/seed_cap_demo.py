"""Cria dados de demonstração (CAP + superior) e usuários de teste (SOMENTE ambiente local).

    python manage.py seed_cap_demo

Idempotente: pode ser executado de novo sem duplicar nada.

Monta um cenário parecido com o real: duas unidades CAP (ISERJ e ISEPAM), cursos de
todas as modalidades (infantil, anos iniciais, anos finais, especial, médio, técnico
integrado, técnico subsequente) e um curso superior para comparação, com professores,
turmas com regente, alocações e algumas carências (componentes "sem professor").
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.accounts.models import User
from apps.allocations import services as alloc
from apps.allocations.models import AlocacaoTurmaDocente
from apps.allocations.services import SEM_PROFESSOR, semestre_atual
from apps.core.models import JanelaEntrega, Unidade
from apps.courses import niveis
from apps.courses.models import (
    ClassGroup, Course, CourseUnit, CurricularComponent, CurriculumMatrix, MatrixComponent,
)
from apps.professors.models import ContractType, Professor

SENHA_DEMO = 'Harpia@Teste2026'
USUARIOS = [
    ('desup.teste@harpia.local', 'DESUP', None),
    ('coord.iserj@harpia.local', 'COORDENADOR_UNIDADE', 'ISERJ'),
    ('coord.isepam@harpia.local', 'COORDENADOR_UNIDADE', 'ISEPAM'),
]
UNIDADES = [
    ('ISERJ', 'Instituto Superior de Educação do Rio de Janeiro'),
    ('ISEPAM', 'Instituto Superior de Educação Professora Aurea Montenegro'),
]

# Componentes: (nome, carga horária total em h-aula, área do conhecimento, entra na regência)
# CAP anual: tempos/semana = carga ÷ 40 (400 → 10). Superior e subsequente: ÷ 20.
LP, MAT, CN = 'Língua Portuguesa', 'Matemática', 'Ciências e Natureza'
ARTE, EF, ING = 'Arte', 'Educação Física', 'Inglês'
REGENCIA_24 = [(f'{LP} (demo)', 400, '', True), (f'{MAT} (demo)', 400, '', True),
               (f'{CN} (demo)', 160, '', True)]  # 10 + 10 + 4 = 24 tempos

# (sigla, nome, modalidade, unidade, turno, {etapa: [componentes]})
CURSOS = [
    ('AI-DEMO', 'Ensino Fundamental — Anos Iniciais (demo)', niveis.FUND_INICIAIS, 'ISERJ', 'M', {
        '1º Ano': REGENCIA_24 + [(f'{ARTE} (demo)', 40, '', False), (f'{EF} (demo)', 80, '', False)],
        '2º Ano': REGENCIA_24 + [(f'{ARTE} (demo)', 40, '', False), (f'{EF} (demo)', 80, '', False),
                                 (f'{ING} (demo)', 40, '', False)],
    }),
    ('AF-DEMO', 'Ensino Fundamental — Anos Finais (demo)', niveis.FUND_FINAIS, 'ISERJ', 'M', {
        '6º Ano': [
            ('Língua Portuguesa 6º (demo)', 200, 'Linguagens', False),
            ('Matemática 6º (demo)', 200, 'Matemática', False),
            ('Ciências 6º (demo)', 120, 'Ciências da Natureza', False),
            ('História 6º (demo)', 80, 'Ciências Humanas', False),
            ('Geografia 6º (demo)', 80, 'Ciências Humanas', False),
            ('Inglês 6º (demo)', 80, 'Linguagens', False),
        ],
    }),
    ('EI-DEMO', 'Educação Infantil (demo)', niveis.INFANTIL, 'ISEPAM', 'M', {
        'Pré-escola I': [('Linguagens e Experiências (demo)', 400, '', True),
                         ('Corpo, Gestos e Movimentos (demo)', 400, '', True),
                         ('Espaços, Tempos e Quantidades (demo)', 160, '', True)],
    }),
    ('CC-DEMO', 'Casa da Criança (demo)', niveis.CASA_CRIANCA, 'ISEPAM', 'T', {
        'Creche II': [('Linguagens e Brincadeiras (demo)', 400, '', True),
                      ('Corpo e Movimento (demo)', 400, '', True),
                      ('Natureza e Sociedade (demo)', 160, '', True)],
    }),
    ('EE-DEMO', 'Educação Especial (demo)', niveis.ESPECIAL, 'ISEPAM', 'M', {
        '1º Ano': [('Alfabetização Adaptada (demo)', 400, '', True),
                   ('Matemática Adaptada (demo)', 400, '', True),
                   ('Autonomia e Vida Diária (demo)', 160, '', True),
                   ('Arte Adaptada (demo)', 40, '', False)],
    }),
    ('EM-DEMO', 'Ensino Médio (demo)', niveis.MEDIO, 'ISERJ', 'M', {
        '1º Ano': [('Língua Portuguesa EM (demo)', 160, 'Linguagens', False),
                   ('Matemática EM (demo)', 160, 'Matemática', False),
                   ('Biologia EM (demo)', 80, 'Ciências da Natureza', False),
                   ('Física EM (demo)', 80, 'Ciências da Natureza', False),
                   ('História EM (demo)', 80, 'Ciências Humanas', False)],
    }),
    ('TI-INF-DEMO', 'Técnico integrado em Informática (demo)', niveis.TEC_INTEGRADO, 'ISERJ', 'M', {
        '1º Ano': [('Língua Portuguesa TI (demo)', 80, 'Linguagens', False),
                   ('Matemática TI (demo)', 80, 'Matemática', False),
                   ('Lógica de Programação (demo)', 160, '', False),
                   ('Banco de Dados (demo)', 80, '', False)],
    }),
    ('TS-ADM-DEMO', 'Técnico subsequente em Administração (demo)', niveis.TEC_SUBSEQUENTE,
     'ISERJ', 'N', {
        '1º Semestre': [('Introdução à Administração (demo)', 80, '', False),
                        ('Matemática Financeira (demo)', 40, '', False),
                        ('Contabilidade Básica (demo)', 80, '', False)],
    }),
    ('PED-DEMO', 'Licenciatura em Pedagogia (demo)', niveis.SUPERIOR, 'ISERJ', 'N', {
        '1º Período': [('Fundamentos da Educação (demo)', 60, '', False),
                       ('Psicologia da Educação (demo)', 60, '', False),
                       ('Didática (demo)', 80, '', False),
                       ('Língua Portuguesa Instrumental (demo)', 40, '', False)],
    }),
]

# (id funcional, nome, unidade, área de atuação)
PROFESSORES = [
    ('DEMO-001', 'Ana Regente (demo)', 'ISERJ', ''),
    ('DEMO-002', 'Bruno Regente (demo)', 'ISERJ', ''),
    ('DEMO-003', 'Carla Arte (demo)', 'ISERJ', 'Linguagens'),
    ('DEMO-004', 'Diego Educação Física (demo)', 'ISERJ', 'Linguagens'),
    ('DEMO-005', 'Elisa Linguagens (demo)', 'ISERJ', 'Linguagens'),
    ('DEMO-006', 'Fábio Matemática (demo)', 'ISERJ', 'Matemática'),
    ('DEMO-007', 'Gabriela Ciências (demo)', 'ISERJ', 'Ciências da Natureza'),
    ('DEMO-008', 'Hugo História (demo)', 'ISERJ', 'Ciências Humanas'),
    ('DEMO-009', 'Irene Pedagoga (demo)', 'ISERJ', ''),
    ('DEMO-010', 'Jorge Informática (demo)', 'ISERJ', ''),
    ('DEMO-011', 'Karina Administração (demo)', 'ISERJ', ''),
    ('DEMO-012', 'Laura Infantil (demo)', 'ISEPAM', ''),
    ('DEMO-013', 'Marta Educação Especial (demo)', 'ISEPAM', ''),
    ('DEMO-014', 'Nilo Arte (demo)', 'ISEPAM', 'Linguagens'),
]


class Command(BaseCommand):
    help = 'Cria unidades, cursos/matrizes de todas as modalidades, professores, turmas, alocações e usuários de teste.'

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true', help='Permite rodar com DEBUG=False.')

    # ── utilitários ────────────────────────────────────────────────────────────
    def _tentar(self, descricao, funcao, *args, **kwargs):
        """Executa uma operação de serviço sem derrubar o seed se ela recusar."""
        try:
            return funcao(*args, **kwargs)
        except Exception as erro:  # AlocacaoError ou schema diferente do esperado
            self.stdout.write(self.style.WARNING(f'  [aviso] {descricao}: {erro}'))
            return None

    def _comp(self, matriz, nome, etapa):
        return MatrixComponent.objects.get(matriz=matriz, componente_curricular__nome=nome, periodo=etapa)

    def _linha(self, turma, componente):
        return AlocacaoTurmaDocente.objects.filter(turma=turma, componente_matriz=componente).first()

    def handle(self, *args, **options):
        if not settings.DEBUG and not options['force']:
            raise CommandError('Use apenas em ambiente local (DEBUG=True) ou passe --force.')

        unidades = {}
        for sigla, nome in UNIDADES:
            unidade, _ = Unidade.objects.get_or_create(sigla=sigla, defaults={'nome': nome, 'status': True})
            unidade.oferece_cap = True
            unidade.status = True
            unidade.save()
            unidades[sigla] = unidade

        contrato, _ = ContractType.objects.get_or_create(
            nome='Demo 40h', defaults={
                'max_class_hours': 24, 'max_total_hours': 40, 'max_classes': 10,
                'regime_trabalho': '40h', 'dias_presenca_obrigatorios': 3,
            },
        )
        professores = {}
        for id_func, nome, sigla, area in PROFESSORES:
            professor, _ = Professor.objects.get_or_create(
                id_funcional=id_func,
                defaults={'rh_nome': nome, 'unidade_principal': unidades[sigla],
                          'tipo_contrato': contrato, 'area_atuacao': area},
            )
            professores[id_func] = professor

        matrizes = {}
        for sigla_c, nome_c, modalidade, sigla_u, turno, etapas in CURSOS:
            unidade = unidades[sigla_u]
            curso, _ = Course.objects.get_or_create(sigla=sigla_c, defaults={'nome': nome_c})
            curso.modalidade = modalidade
            curso.save()
            CourseUnit.objects.get_or_create(curso=curso, unidade=unidade)
            matriz, _ = CurriculumMatrix.objects.get_or_create(
                curso=curso, nome=f'MC-{sigla_c}',
                defaults={'turno': turno, 'is_vigente': True, 'is_rascunho': False},
            )
            matriz.unidades.add(unidade)
            matrizes[sigla_c] = matriz
            for etapa, componentes in etapas.items():
                for nome_cc, ch, area, na_regencia in componentes:
                    cc, _ = CurricularComponent.objects.get_or_create(
                        nome=nome_cc, defaults={'carga_horaria_padrao': ch},
                    )
                    MatrixComponent.objects.get_or_create(
                        matriz=matriz, componente_curricular=cc, periodo=etapa,
                        defaults={'carga_horaria': ch, 'area_conhecimento': area,
                                  'na_regencia': na_regencia},
                    )

        self._alocar(unidades, matrizes, professores)
        self._equipe_diretiva(unidades, professores)
        self._janela()
        self._usuarios()

        self.stdout.write(self.style.SUCCESS('Dados de demonstração prontos.'))
        for email, perfil, _sigla in USUARIOS:
            self.stdout.write(f'  {perfil:<20} {email}  /  {SENHA_DEMO}')

    # ── alocações ──────────────────────────────────────────────────────────────
    def _turmas(self, matriz, unidade, etapa, quantidade):
        existentes = list(ClassGroup.objects.filter(
            matriz_curricular=matriz, unidade=unidade, etapa=etapa, ano_semestre=semestre_atual(),
        ).order_by('pk'))
        while len(existentes) < quantidade:
            resultado = self._tentar(f'criar turma {matriz.nome} {etapa}',
                                     alloc.criar_turma_cap, matriz, unidade, etapa)
            if not resultado:
                break
            existentes.append(resultado[0])
        return existentes

    def _regente(self, turma, professor, unidade):
        if professor is not None:
            self._tentar(f'regente {professor.nome}', alloc.definir_regente, turma, str(professor.pk), unidade)

    def _especifico(self, matriz, turma, etapa, nome_comp, professor, unidade):
        comp = self._comp(matriz, nome_comp, etapa)
        linha = self._linha(turma, comp)
        valor = SEM_PROFESSOR if professor is None else str(professor.pk)
        if linha is not None:
            self._tentar(f'{nome_comp}', alloc.definir_escolha, comp, unidade, valor, linha_id=linha.pk)

    def _simples(self, matriz, unidade, etapa, atribuicoes):
        """Cursos sem turma única: (nome do componente, professor | None = sem professor)."""
        for nome_comp, professor in atribuicoes:
            comp = self._comp(matriz, nome_comp, etapa)
            valor = SEM_PROFESSOR if professor is None else str(professor.pk)
            self._tentar(nome_comp, alloc.definir_escolha, comp, unidade, valor)

    def _alocar(self, unidades, matrizes, p):
        iserj, isepam = unidades['ISERJ'], unidades['ISEPAM']

        # Anos iniciais: 1º ano com duas turmas (regentes), 2º ano com uma turma sem regente.
        m = matrizes['AI-DEMO']
        turma_a, turma_b = (self._turmas(m, iserj, '1º Ano', 2) + [None, None])[:2]
        if turma_a:
            self._regente(turma_a, p['DEMO-001'], iserj)
            self._especifico(m, turma_a, '1º Ano', f'{ARTE} (demo)', p['DEMO-003'], iserj)
            self._especifico(m, turma_a, '1º Ano', f'{EF} (demo)', p['DEMO-004'], iserj)
        if turma_b:
            self._regente(turma_b, p['DEMO-002'], iserj)
            self._especifico(m, turma_b, '1º Ano', f'{ARTE} (demo)', p['DEMO-003'], iserj)
            self._especifico(m, turma_b, '1º Ano', f'{EF} (demo)', None, iserj)  # carência
        self._turmas(m, iserj, '2º Ano', 1)  # sem regente: aparece como carência

        # Anos finais: professor por área do conhecimento; Geografia sem professor.
        self._simples(matrizes['AF-DEMO'], iserj, '6º Ano', [
            ('Língua Portuguesa 6º (demo)', p['DEMO-005']), ('Matemática 6º (demo)', p['DEMO-006']),
            ('Ciências 6º (demo)', p['DEMO-007']), ('História 6º (demo)', p['DEMO-008']),
            ('Geografia 6º (demo)', None), ('Inglês 6º (demo)', p['DEMO-005']),
        ])

        # Educação infantil e especial (ISEPAM): uma turma cada, com regente.
        m = matrizes['EI-DEMO']
        for turma in self._turmas(m, isepam, 'Pré-escola I', 1):
            self._regente(turma, p['DEMO-012'], isepam)
        m = matrizes['EE-DEMO']
        for turma in self._turmas(m, isepam, '1º Ano', 1):
            self._regente(turma, p['DEMO-013'], isepam)
            self._especifico(m, turma, '1º Ano', 'Arte Adaptada (demo)', p['DEMO-014'], isepam)

        # Médio, técnicos e superior.
        self._simples(matrizes['EM-DEMO'], iserj, '1º Ano', [
            ('Língua Portuguesa EM (demo)', p['DEMO-005']), ('Matemática EM (demo)', p['DEMO-006']),
            ('Biologia EM (demo)', p['DEMO-007']), ('Física EM (demo)', None),
            ('História EM (demo)', p['DEMO-008']),
        ])
        self._simples(matrizes['TI-INF-DEMO'], iserj, '1º Ano', [
            ('Língua Portuguesa TI (demo)', p['DEMO-005']), ('Matemática TI (demo)', p['DEMO-006']),
            ('Lógica de Programação (demo)', p['DEMO-010']), ('Banco de Dados (demo)', p['DEMO-010']),
        ])
        self._simples(matrizes['TS-ADM-DEMO'], iserj, '1º Semestre', [
            ('Introdução à Administração (demo)', p['DEMO-011']),
            ('Matemática Financeira (demo)', p['DEMO-006']),
            ('Contabilidade Básica (demo)', p['DEMO-011']),
        ])
        self._simples(matrizes['PED-DEMO'], iserj, '1º Período', [
            ('Fundamentos da Educação (demo)', p['DEMO-009']),
            ('Psicologia da Educação (demo)', p['DEMO-009']),
            ('Didática (demo)', p['DEMO-009']),
            ('Língua Portuguesa Instrumental (demo)', p['DEMO-005']),
        ])

    # ── janela de entrega e usuários ───────────────────────────────────────────
    def _equipe_diretiva(self, unidades, professores):
        """Equipe diretiva separada em Ensino Superior e CAP (cargos e ocupantes de exemplo)."""
        from apps.core.models import OcupacaoEquipeDiretiva, TipoCargoDiretivo

        hoje = timezone.localdate()
        cargos = [
            ('Diretor(a) do CAP', TipoCargoDiretivo.SEGMENTO_CAP, 10),
            ('Coordenador(a) pedagógico(a) do CAP', TipoCargoDiretivo.SEGMENTO_CAP, 20),
            ('Orientador(a) educacional do CAP', TipoCargoDiretivo.SEGMENTO_CAP, 30),
            ('Coordenador(a) de curso — Ensino Superior', TipoCargoDiretivo.SEGMENTO_SUPERIOR, 40),
        ]
        tipos = []
        for nome, segmento, ordem in cargos:
            tipo, _ = TipoCargoDiretivo.objects.get_or_create(
                nome=nome, defaults={'segmento': segmento, 'ordem': ordem, 'carga_reducao_horas': 8},
            )
            if tipo.segmento != segmento:
                tipo.segmento = segmento
                tipo.save(update_fields=['segmento'])
            tipos.append(tipo)
        ids = [i for i, *_ in PROFESSORES]
        for unidade, indices in ((unidades['ISERJ'], (0, 1, 2)), (unidades['ISEPAM'], (3, 4, 5))):
            for tipo, indice in zip(tipos, indices):
                professor = professores.get(ids[indice])
                if professor is None:
                    continue
                self._tentar(
                    f'equipe diretiva {tipo.nome}',
                    OcupacaoEquipeDiretiva.objects.get_or_create,
                    unidade=unidade, cargo=tipo, professor=professor,
                    defaults={'data_inicio': hoje - timedelta(days=30),
                              'carga_reducao_horas': tipo.carga_reducao_horas,
                              'reducao_personalizada': False},
                )

    def _janela(self):
        hoje = timezone.localdate()
        if JanelaEntrega.objects.filter(
            semestre=semestre_atual(), data_inicio__lte=hoje, data_fim__gte=hoje,
        ).exists():
            return
        try:
            JanelaEntrega.objects.create(
                semestre=semestre_atual(),
                data_inicio=hoje - timedelta(days=30),
                data_fim=hoje + timedelta(days=60),
                status=JanelaEntrega.StatusChoices.ABERTO,
            )
        except Exception as erro:  # campos obrigatórios extras no seu schema
            self.stdout.write(self.style.WARNING(
                f'Não consegui criar a janela de entrega ({erro}). Crie uma pelo sistema '
                'se o coordenador não conseguir alocar.'
            ))

    def _usuarios(self):
        for email, perfil, sigla in USUARIOS:
            usuario, _ = User.objects.get_or_create(
                email=email, defaults={'username': email, 'perfil': perfil, 'is_active': True},
            )
            usuario.perfil = perfil
            usuario.unidade = Unidade.objects.filter(sigla=sigla).first() if sigla else None
            usuario.forcar_troca_senha = False
            usuario.set_password(SENHA_DEMO)
            usuario.save()
