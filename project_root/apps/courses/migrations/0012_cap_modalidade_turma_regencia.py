import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """CAP: modalidade do curso, área/regência do componente e turma com regente."""

    dependencies = [
        ('courses', '0011_remove_matrixcomponent_docente'),
        ('core', '0025_unidade_oferece_cap'),
        ('professors', '0016_cargo_tecnico_especialista'),
    ]

    operations = [
        migrations.AddField(
            model_name='course',
            name='modalidade',
            field=models.CharField(
                choices=[
                    ('SUPERIOR', 'Ensino Superior'),
                    ('INFANTIL', 'CAP — Educação Infantil'),
                    ('FUND_INICIAIS', 'CAP — Ensino Fundamental (anos iniciais)'),
                    ('FUND_FINAIS', 'CAP — Ensino Fundamental (anos finais)'),
                    ('ESPECIAL', 'CAP — Educação Especial'),
                    ('MEDIO', 'CAP — Ensino Médio'),
                    ('NORMAL', 'CAP — Curso Normal'),
                    ('EJA', 'CAP — EJA / EMEJA'),
                    ('TEC_INTEGRADO', 'CAP — Técnico integrado ao Ensino Médio'),
                    ('TEC_SUBSEQUENTE', 'CAP — Técnico subsequente ao Ensino Médio'),
                ],
                db_index=True,
                default='SUPERIOR',
                help_text=(
                    'Ensino Superior ou CAP (educação infantil, anos iniciais e finais, '
                    'técnico etc.). Define periodicidade (semestral/anual), nomenclatura e '
                    'as regras de alocação de professores.'
                ),
                max_length=20,
                verbose_name='Modalidade de ensino',
            ),
        ),
        migrations.AddField(
            model_name='matrixcomponent',
            name='area_conhecimento',
            field=models.CharField(
                blank=True,
                default='',
                help_text=(
                    'Área do conhecimento do componente (ex.: Linguagens, Matemática). Nos Anos '
                    'Finais do CAP, o professor alocado deve ser da área. Em branco = não se aplica.'
                ),
                max_length=100,
                verbose_name='Área de conhecimento',
            ),
        ),
        migrations.AddField(
            model_name='matrixcomponent',
            name='na_regencia',
            field=models.BooleanField(
                default=True,
                help_text=(
                    'CAP com professor único por turma: desmarque para componentes dados por '
                    'professor específico (ex.: Arte, Educação Física, Inglês), que não '
                    'entram no tempo de regência da turma.'
                ),
                verbose_name='Entra no tempo de regência',
            ),
        ),
        migrations.AddField(
            model_name='classgroup',
            name='unidade',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='turmas_cap',
                to='core.unidade',
                verbose_name='Unidade',
            ),
        ),
        migrations.AddField(
            model_name='classgroup',
            name='etapa',
            field=models.CharField(
                blank=True,
                default='',
                help_text='Etapa da matriz da turma, ex.: 1º Ano.',
                max_length=50,
                verbose_name='Etapa',
            ),
        ),
        migrations.AddField(
            model_name='classgroup',
            name='docente_regente',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='turmas_regidas',
                to='professors.professor',
                verbose_name='Professor(a) regente',
            ),
        ),
    ]
