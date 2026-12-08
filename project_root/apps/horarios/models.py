"""Planejamento de horários: distribui no calendário semanal os tempos que a
alocação curricular já definiu (docente x componente x turma).

Nada aqui substitui a alocação: o planejamento apenas *lê* matriz, componentes,
turmas e docentes existentes e grava ONDE (dia/tempo) cada componente acontece.
Uma célula da grade pode ter várias aulas (optativas, turmas paralelas...), por
isso não há unicidade por (dia, tempo) — só por (componente, docente, dia, tempo).
"""
from django.conf import settings
from django.db import models

TURNOS = [('M', 'Manhã'), ('T', 'Tarde'), ('N', 'Noite')]

# Mesmos códigos de `professors.Availability.DiaSemana` (2 = segunda ... 7 = sábado).
DIAS_SEMANA = [
    (2, 'Segunda-feira'),
    (3, 'Terça-feira'),
    (4, 'Quarta-feira'),
    (5, 'Quinta-feira'),
    (6, 'Sexta-feira'),
    (7, 'Sábado'),
]


class TempoAula(models.Model):
    """Faixa de horário de um tempo de aula (ex.: 1º tempo, 07:10–08:00).

    Configurável por turno e, opcionalmente, por unidade: se a unidade tiver
    tempos próprios para o turno, eles substituem os globais (`unidade` nula).
    """

    unidade = models.ForeignKey(
        'core.Unidade',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='tempos_aula',
        verbose_name='Unidade',
        help_text='Em branco = padrão para todas as unidades.',
    )
    turno = models.CharField(max_length=1, choices=TURNOS, verbose_name='Turno')
    numero = models.PositiveSmallIntegerField(verbose_name='Nº do tempo')
    inicio = models.TimeField(verbose_name='Início')
    fim = models.TimeField(verbose_name='Fim')

    class Meta:
        db_table = 'harpiadb_horarios_tempo_aula'
        verbose_name = 'Tempo de aula'
        verbose_name_plural = 'Tempos de aula'
        ordering = ['turno', 'numero']
        constraints = [
            models.UniqueConstraint(
                fields=['unidade', 'turno', 'numero'], name='harpia_tempoaula_unico',
            ),
            models.CheckConstraint(
                condition=models.Q(fim__gt=models.F('inicio')), name='harpia_tempoaula_fim_apos_inicio',
            ),
        ]

    def __str__(self):
        escopo = self.unidade.sigla if self.unidade_id else 'Padrão'
        return f'{escopo} · {self.get_turno_display()} · {self.numero}º ({self.inicio:%H:%M}–{self.fim:%H:%M})'

    @property
    def rotulo(self):
        return f'{self.inicio:%H:%M}–{self.fim:%H:%M}'


class PlanejamentoHorario(models.Model):
    """Grade semanal de UMA turma/período de uma matriz num período letivo."""

    class Status(models.TextChoices):
        RASCUNHO = 'RASCUNHO', 'Rascunho'
        FINALIZADO = 'FINALIZADO', 'Finalizado'

    unidade = models.ForeignKey(
        'core.Unidade', on_delete=models.CASCADE, related_name='planejamentos_horario',
    )
    matriz = models.ForeignKey(
        'courses.CurriculumMatrix', on_delete=models.CASCADE, related_name='planejamentos_horario',
    )
    periodo = models.CharField(
        max_length=50, verbose_name='Período/série/ano',
        help_text='Mesmo texto do período do componente na matriz (ex.: 1º Período, 3º Ano).',
    )
    turma = models.ForeignKey(
        'courses.ClassGroup', on_delete=models.CASCADE, null=True, blank=True,
        related_name='planejamentos_horario', verbose_name='Turma (CAP)',
    )
    turma_rotulo = models.CharField(
        max_length=80, blank=True, default='', verbose_name='Turma',
        help_text='Vazio = turma única do período.',
    )
    turno = models.CharField(max_length=1, choices=TURNOS, verbose_name='Turno')
    ano_semestre = models.CharField(max_length=20, verbose_name='Período letivo')
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RASCUNHO)
    atualizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)
    finalizado_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'harpiadb_horarios_planejamento'
        verbose_name = 'Planejamento de horário'
        verbose_name_plural = 'Planejamentos de horário'
        ordering = ['matriz', 'periodo', 'turma_rotulo']
        constraints = [
            models.UniqueConstraint(
                fields=['unidade', 'matriz', 'periodo', 'turma_rotulo', 'ano_semestre'],
                name='harpia_planejamento_unico',
            ),
        ]
        indexes = [
            models.Index(fields=['unidade', 'ano_semestre'], name='harpia_planej_unid_sem_idx'),
        ]

    def __str__(self):
        turma = f' · {self.turma_rotulo}' if self.turma_rotulo else ''
        return f'{self.matriz.nome} · {self.periodo}{turma} ({self.ano_semestre})'


class HorarioAula(models.Model):
    """Um componente (e docente) ocupando um tempo da grade."""

    planejamento = models.ForeignKey(
        PlanejamentoHorario, on_delete=models.CASCADE, related_name='aulas',
    )
    componente_matriz = models.ForeignKey(
        'courses.MatrixComponent', on_delete=models.CASCADE, related_name='horarios',
    )
    docente = models.ForeignKey(
        'professors.Professor', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='horarios_aula',
    )
    dia = models.PositiveSmallIntegerField(choices=DIAS_SEMANA)
    tempo = models.ForeignKey(TempoAula, on_delete=models.PROTECT, related_name='aulas')
    sala = models.CharField(max_length=60, blank=True, default='', verbose_name='Sala/laboratório')

    class Meta:
        db_table = 'harpiadb_horarios_aula'
        verbose_name = 'Aula no horário'
        verbose_name_plural = 'Aulas no horário'
        ordering = ['dia', 'tempo__numero']
        constraints = [
            # Várias aulas na mesma célula são permitidas; só a repetição exata é barrada.
            models.UniqueConstraint(
                fields=['planejamento', 'componente_matriz', 'docente', 'dia', 'tempo'],
                name='harpia_horarioaula_unica',
            ),
        ]
        indexes = [
            models.Index(fields=['docente', 'dia'], name='harpia_horarioaula_doc_dia_idx'),
        ]

    def __str__(self):
        return f'{self.componente_matriz_id} · {self.get_dia_display()} · {self.tempo_id}'
