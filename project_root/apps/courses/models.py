from decimal import Decimal, ROUND_HALF_UP

from django.db import models

from . import niveis


def calcular_carga_horaria_semanal(carga_horaria, divisor=niveis.SEMANAS_SEMESTRE):
    """Calcula CH semanal em Decimal, sem resíduos de ponto flutuante.

    `divisor` são as semanas letivas: 20 no ensino superior (semestral) e 40 no CAP
    anual. O padrão mantém o comportamento anterior.
    """
    return (Decimal(str(carga_horaria)) / Decimal(str(divisor or niveis.SEMANAS_SEMESTRE))).quantize(
        Decimal('0.01'),
        rounding=ROUND_HALF_UP,
    )

def ch_semanal_componente(carga_horaria, carga_horaria_semanal, divisor=niveis.SEMANAS_SEMESTRE):
    """CH semanal (em horas inteiras) de um componente, a que conta nas somas.

    É o mesmo valor exibido na coluna HA/sem da matriz (arredondado para
    inteiro, meio para cima): 48 / 20 = 2,4 conta como 2h, não 2h24min.
    Prevalece o valor semanal registrado na matriz; se vazio, carga_horaria / divisor
    (20 no superior, 40 no CAP anual).
    """
    bruto = carga_horaria_semanal or (
        Decimal(str(carga_horaria or 0)) / Decimal(str(divisor or niveis.SEMANAS_SEMESTRE))
    )
    return float(Decimal(str(bruto)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


class Course(models.Model):
    """
    Modelo que representa um Curso no sistema.
    """
    nome = models.CharField(max_length=255, unique=True, verbose_name="Nome do Curso")
    sigla = models.CharField(max_length=20, unique=True, verbose_name="Sigla")
    modalidade = models.CharField(
        max_length=20,
        choices=niveis.MODALIDADE_CHOICES,
        default=niveis.SUPERIOR,
        db_index=True,
        verbose_name="Modalidade de ensino",
        help_text=(
            "Ensino Superior ou CAP (educação infantil, anos iniciais e finais, "
            "técnico etc.). Define periodicidade (semestral/anual), nomenclatura e "
            "as regras de alocação de professores."
        ),
    )

    class Meta:
        db_table = "harpiadb_cursos_curso"
        verbose_name = "Curso"
        verbose_name_plural = "Cursos"
        ordering = ['nome']

    @property
    def regras(self):
        return niveis.regras_de(self.modalidade)

    @property
    def is_cap(self):
        return self.regras.cap

    @property
    def divisor_semanal(self):
        return self.regras.divisor

    @property
    def rotulo_credito(self):
        return self.regras.rotulo_credito

    @property
    def ha_semanal(self):
        return 0

    @property
    def hr_semanal(self):
        return 0

    def __str__(self):
        return f"{self.sigla} - {self.nome}"

class CourseUnit(models.Model):
    """
    Representa um Curso oferecido em uma Unidade específica.
    """
    curso = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='course_units', verbose_name="Curso")
    unidade = models.ForeignKey('core.Unidade', on_delete=models.CASCADE, related_name='course_units', verbose_name="Unidade")
    ativo = models.BooleanField(default=True, verbose_name="Ativo")

    class Meta:
        db_table = "harpiadb_cursos_curso_unidade"
        verbose_name = "Curso na Unidade"
        verbose_name_plural = "Cursos na Unidade"
        unique_together = ('curso', 'unidade')
        ordering = ['curso__nome', 'unidade__nome']

    @property
    def nome(self):
        return self.curso.nome

    @property
    def sigla(self):
        return self.curso.sigla

    def __str__(self):
        return f"{self.curso.sigla} - {self.curso.nome} ({self.unidade.sigla})"

class CurricularComponent(models.Model):
    """
    Modelo que representa um Componente Curricular base.
    """
    nome = models.CharField(max_length=255, verbose_name="Nome do Componente Curricular")
    codigo = models.CharField(max_length=50, blank=True, db_index=True, verbose_name="Codigo")
    carga_horaria_padrao = models.PositiveIntegerField(verbose_name="Carga Horária Padrão")
    creditos = models.PositiveSmallIntegerField(default=0, verbose_name="Creditos")
    obrigatoria = models.BooleanField(default=True, verbose_name="Obrigatória")
    pre_requisitos = models.ManyToManyField(
        'self',
        symmetrical=False,
        blank=True,
        related_name='componentes_dependentes',
        verbose_name="Pre-requisitos padrao",
        db_table="harpiadb_cursos_componente_pre_requisitos",
    )
    ementa = models.TextField(blank=True, verbose_name="Ementa")

    class Meta:
        db_table = "harpiadb_cursos_componente_curricular"
        verbose_name = "Componente Curricular"
        verbose_name_plural = "Componentes Curriculares"
        ordering = ['nome']

    def __str__(self):
        codigo = f"{self.codigo} - " if self.codigo else ""
        return f"{codigo}{self.nome} ({self.carga_horaria_padrao}h)"

class CurriculumMatrix(models.Model):
    """
    Matriz Curricular (Ref. UC04).
    Agrupa os componentes curriculares de um Curso, Período Letivo e Turno.
    Referência base para alocações em sala de aula.
    """
    curso = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name='matrizes',
        verbose_name="Curso",
        null=True,
        blank=True,
    )
    unidades = models.ManyToManyField(
        'core.Unidade',
        blank=True,
        related_name='curriculum_matrices',
        verbose_name="Unidades",
        db_table="harpiadb_cursos_matriz_unidades",
    )
    nome = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name="Código da Matriz",
        help_text="Ex: MC-ADS-2026"
    )
    is_vigente = models.BooleanField(
        default=True,
        verbose_name="Vigente",
        help_text="Se True, esta é a matriz atual do curso."
    )
    is_rascunho = models.BooleanField(
        default=False,
        verbose_name="Rascunho",
        help_text="Se True, esta matriz ainda está em rascunho."
    )
    criada_em = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Criada em",
        null=True,
    )
    periodo_letivo = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        verbose_name="Período Letivo",
        help_text="Ex: 2026.1"
    )
    turno = models.CharField(
        max_length=1,
        choices=[('M', 'Manhã'), ('T', 'Tarde'), ('N', 'Noite')],
        blank=True,
        null=True,
        verbose_name="Turno"
    )
    componentes = models.ManyToManyField(
        CurricularComponent,
        through='MatrixComponent',
        related_name='matrizes',
        blank=True,
        verbose_name="Componentes Curriculares"
    )
    class Meta:
        db_table = "harpiadb_cursos_matriz_curricular"
        verbose_name = "Matriz Curricular"
        verbose_name_plural = "Matrizes Curriculares"
        ordering = ['curso__nome', 'nome']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(turno__isnull=True) | models.Q(turno__in=['M', 'T', 'N']),
                name='harpia_matriz_turno_valido',
            ),
        ]

    def __str__(self):
        label = self.nome if self.nome else f"Matriz - {self.curso.sigla if self.curso_id else '?'}"
        vigente = " (Vigente)" if self.is_vigente else " (Anterior)"
        return f"{label}{vigente}"

    @property
    def total_componentes(self):
        return self.componentes_da_matriz.count()

    @property
    def regras_modalidade(self):
        """Regras da modalidade do curso (ensino superior quando não há curso)."""
        return niveis.regras_de(self.curso.modalidade if self.curso_id else None)

    @property
    def rotulo_credito(self):
        return self.regras_modalidade.rotulo_credito

    @property
    def turma_unica(self):
        """CAP com um professor por turma (Infantil, Anos Iniciais, Especial)."""
        return self.regras_modalidade.professor_unico_por_turma


class MatrixComponent(models.Model):
    """
    Componente vinculado a uma matriz curricular.
    Guarda os atributos que podem variar por matriz/curso/turno.
    """

    class StatusChoices(models.TextChoices):
        COMPLETO = 'COMPLETO', 'Completo'
        INCOMPLETO = 'INCOMPLETO', 'Incompleto'
        SEM_PROFESSOR = 'SEM_PROFESSOR', 'Sem professor'
        NAO_OFERECIDA = 'NAO_OFERECIDA', 'Nao oferecida'

    matriz = models.ForeignKey(
        CurriculumMatrix,
        on_delete=models.CASCADE,
        related_name='componentes_da_matriz',
        verbose_name="Matriz Curricular"
    )
    componente_curricular = models.ForeignKey(
        CurricularComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='vinculos_matriz',
        verbose_name="Componente Curricular"
    )
    nome_temporario = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name="Disciplina temporária",
        help_text=(
            "Nome da disciplina quando ela ainda não existe no catálogo de "
            "Componentes Curriculares (uso pontual, só nesta matriz — não cria "
            "registro em CurricularComponent). Preenchido no lugar de "
            "`componente_curricular`, nunca junto."
        ),
    )
    codigo = models.CharField(max_length=50, blank=True, verbose_name="Codigo na matriz")
    periodo = models.CharField(
        max_length=50,
        blank=True,
        verbose_name="Periodo do componente",
        help_text="Ex: 1o periodo, 2o periodo"
    )
    carga_horaria = models.PositiveIntegerField(verbose_name="Carga Horaria")
    creditos = models.PositiveSmallIntegerField(default=0, verbose_name="Creditos")
    pre_requisitos = models.ManyToManyField(
        CurricularComponent,
        blank=True,
        related_name='requisito_em_matrizes',
        verbose_name="Pre-requisitos",
        db_table="harpiadb_cursos_matriz_pre_requisitos",
    )
    # O professor deixou de ser um campo do componente: a alocação por turma vive em
    # `allocations.AlocacaoTurmaDocente` (related_name `alocacoes_turma_docente`).
    quantidade_turmas = models.PositiveSmallIntegerField(
        default=1,
        verbose_name="Quantidade de turmas",
        help_text="Número de turmas ofertadas do componente (padrão: 1).",
    )
    compartilhado = models.BooleanField(default=False, verbose_name="Compartilhado com outro curso")
    curso_compartilhado = models.ForeignKey(
        CourseUnit,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='componentes_compartilhados',
        verbose_name="Curso compartilhado"
    )
    carga_horaria_semanal = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        verbose_name="Carga horaria por semana"
    )
    distribuicao_semanal = models.TextField(blank=True, verbose_name="Distribuicao semanal")
    status = models.CharField(
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.SEM_PROFESSOR,
        verbose_name="Status"
    )
    observacoes = models.TextField(blank=True, verbose_name="Observacoes")
    area_conhecimento = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name="Área de conhecimento",
        help_text=(
            "Área do conhecimento do componente (ex.: Linguagens, Matemática). Nos Anos "
            "Finais do CAP, o professor alocado deve ser da área. Em branco = não se aplica."
        ),
    )
    na_regencia = models.BooleanField(
        default=True,
        verbose_name="Entra no tempo de regência",
        help_text=(
            "CAP com professor único por turma: desmarque para componentes dados por "
            "professor específico (ex.: Arte, Educação Física, Inglês), que não "
            "entram no tempo de regência da turma."
        ),
    )

    @property
    def regras_modalidade(self):
        """Regras da modalidade do curso da matriz (superior quando não há curso)."""
        matriz = self.matriz if self.matriz_id else None
        curso = matriz.curso if matriz is not None and matriz.curso_id else None
        return niveis.regras_de(curso.modalidade if curso is not None else None)

    @property
    def divisor_semanal(self):
        return self.regras_modalidade.divisor

    @property
    def rotulo_credito(self):
        return self.regras_modalidade.rotulo_credito

    @property
    def nome_disciplina(self):
        """Nome de exibição da disciplina: do catálogo quando vinculada, ou o
        nome temporário digitado direto na matriz (disciplina que só existe
        aqui, sem registro em CurricularComponent)."""
        return self.componente_curricular.nome if self.componente_curricular_id else self.nome_temporario

    @property
    def is_temporario(self):
        return self.componente_curricular_id is None

    @property
    def ha_semanal(self):
        """Hora-Aula semanal exata: carga horária / semanas letivas (20 no semestral
        do superior; 40 no CAP anual). No CAP é o "tempos por semana"."""
        return (self.carga_horaria or 0) / float(self.divisor_semanal)

    @property
    def ch_semanal(self):
        """CH semanal em horas inteiras, igual à coluna HA/sem da matriz; é a
        que entra na soma de carga horária dos professores."""
        # O divisor só é necessário quando o valor semanal não foi gravado; calculá-lo
        # sempre abriria 1–2 consultas (matriz/curso) por componente nas somas de carga.
        if self.carga_horaria_semanal:
            return ch_semanal_componente(self.carga_horaria, self.carga_horaria_semanal)
        return ch_semanal_componente(self.carga_horaria, None, self.divisor_semanal)

    @property
    def hr_semanal(self):
        """Hora-Relógio semanal: HA semanal * 50min / 60min."""
        return self.ha_semanal * (50.0 / 60.0)

    @property
    def hr_total(self):
        """Hora-Relógio total do componente: carga horária (hora-aula) × 50/60."""
        return (self.carga_horaria or 0) * Decimal("50") / Decimal("60")

    class Meta:
        db_table = "harpiadb_cursos_componente_matriz"
        verbose_name = "Componente da Matriz"
        verbose_name_plural = "Componentes da Matriz"
        ordering = ['matriz', 'periodo', 'componente_curricular__nome']

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.compartilhado and not self.curso_compartilhado:
            raise ValidationError({
                'curso_compartilhado': 'Informe o curso quando o componente for compartilhado.'
            })

        if self.curso_compartilhado_id and self.matriz_id and self.curso_compartilhado.curso_id == self.matriz.curso_id:
            raise ValidationError({
                'curso_compartilhado': 'O curso compartilhado deve ser diferente do curso da matriz.'
            })

        # Cada linha da matriz precisa de EXATAMENTE uma fonte de disciplina:
        # ou vinculada ao catálogo (componente_curricular), ou temporária
        # (nome_temporario, digitada só para esta matriz). MatrixComponentForm.clean()
        # já resolve isso antes de chegar aqui — esta validação é o backstop pra
        # admin/import/shell, que não passam pelo form.
        if not self.componente_curricular_id and not self.nome_temporario:
            raise ValidationError({
                'componente_curricular': 'Selecione uma disciplina do catálogo ou informe o nome de uma disciplina temporária.'
            })
        if self.componente_curricular_id and self.nome_temporario:
            raise ValidationError({
                'nome_temporario': 'Escolha apenas uma opção: disciplina do catálogo OU nome temporário, não os dois.'
            })

    def preencher_antes_de_salvar(self):
        """Completa código/CH/créditos a partir da disciplina do catálogo.

        Separado do save() para que o formset possa gravar várias linhas de uma
        vez (bulk_create) aplicando exatamente a mesma regra.
        """
        from .periods import normalizar_periodo_matriz

        regras = self.regras_modalidade
        self.periodo = normalizar_periodo_matriz(self.periodo, regras.rotulo_etapa) or self.periodo
        cc = self.componente_curricular
        if cc is not None:
            if not self.codigo and cc.codigo:
                self.codigo = cc.codigo
            elif self.codigo and not cc.codigo:
                cc.codigo = self.codigo
                cc.save(update_fields=['codigo'])
            if self.carga_horaria is None:
                self.carga_horaria = cc.carga_horaria_padrao
        # Só preenche os calculados quando NÃO informados (respeita o que a DESUP digitou).
        if self.carga_horaria is not None:
            if self.creditos is None:
                self.creditos = self.carga_horaria // regras.divisor
            if self.carga_horaria_semanal is None:
                self.carga_horaria_semanal = round(self.carga_horaria / regras.divisor, 2)
        return cc

    def save(self, *args, **kwargs):
        cc = self.preencher_antes_de_salvar()
        super().save(*args, **kwargs)
        # Disciplina temporária não tem código de catálogo: gera um a partir do id
        # (autoincremento do banco) só para o campo não ficar vazio.
        if cc is None and not self.codigo and self.pk:
            self.codigo = f"TEMP-{self.pk:05d}"
            type(self).objects.filter(pk=self.pk).update(codigo=self.codigo)

    def __str__(self):
        return f"{self.matriz} - {self.nome_disciplina}"

class ClassGroup(models.Model):
    """
    Turma baseada na Matriz Curricular.
    """
    matriz_curricular = models.ForeignKey(
        CurriculumMatrix, 
        on_delete=models.CASCADE, 
        related_name='turmas',
        verbose_name="Matriz Curricular"
    )
    matriz_componente = models.ForeignKey(
        MatrixComponent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='turmas',
        verbose_name="Componente da Matriz"
    )
    ano_semestre = models.CharField(
        max_length=20, 
        verbose_name="Ano/Semestre",
        help_text="Ex: 2024.1, 2024.2"
    )
    identificador = models.CharField(
        max_length=50,
        verbose_name="Identificador da Turma",
        help_text="Ex: T01, A"
    )
    # --- CAP com professor único por turma (Educação Infantil, Anos Iniciais e
    # Educação Especial): a turma pertence a uma unidade, a uma etapa (1º ano...)
    # e tem um(a) professor(a) regente, que ocupa 24h semanais (carga completa).
    unidade = models.ForeignKey(
        'core.Unidade',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='turmas_cap',
        verbose_name="Unidade",
    )
    etapa = models.CharField(
        max_length=50,
        blank=True,
        default='',
        verbose_name="Etapa",
        help_text="Etapa da matriz da turma, ex.: 1º Ano.",
    )
    docente_regente = models.ForeignKey(
        'professors.Professor',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='turmas_regidas',
        verbose_name="Professor(a) regente",
    )

    class Meta:
        db_table = "harpiadb_cursos_turma"
        verbose_name = "Turma"
        verbose_name_plural = "Turmas"
        unique_together = ('matriz_curricular', 'ano_semestre', 'identificador')

    def __str__(self):
        componente = self.matriz_componente.nome_disciplina if self.matriz_componente_id else self.matriz_curricular.curso.sigla
        return f"{componente} - Turma {self.identificador} ({self.ano_semestre})"
