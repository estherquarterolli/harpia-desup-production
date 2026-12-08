import datetime

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

# Padrão inicial (editável no admin, por unidade): 50 min por tempo.
_TEMPOS_PADRAO = {
    'M': [('07:10', '08:00'), ('08:00', '08:50'), ('08:50', '09:40'),
          ('09:50', '10:40'), ('10:40', '11:30'), ('11:30', '12:20')],
    'T': [('13:10', '14:00'), ('14:00', '14:50'), ('14:50', '15:40'),
          ('15:50', '16:40'), ('16:40', '17:30'), ('17:30', '18:20')],
    'N': [('18:30', '19:20'), ('19:20', '20:10'), ('20:20', '21:10'), ('21:10', '22:00')],
}


def _hora(texto):
    h, m = texto.split(':')
    return datetime.time(int(h), int(m))


def semear_tempos_padrao(apps, schema_editor):
    TempoAula = apps.get_model('horarios', 'TempoAula')
    for turno, faixas in _TEMPOS_PADRAO.items():
        for numero, (inicio, fim) in enumerate(faixas, start=1):
            TempoAula.objects.get_or_create(
                unidade=None, turno=turno, numero=numero,
                defaults={'inicio': _hora(inicio), 'fim': _hora(fim)},
            )


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('core', '0026_tipocargodiretivo_segmento'),
        ('courses', '0012_cap_modalidade_turma_regencia'),
        ('professors', '0016_cargo_tecnico_especialista'),
    ]

    operations = [
        migrations.CreateModel(
            name='TempoAula',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('turno', models.CharField(choices=[('M', 'Manhã'), ('T', 'Tarde'), ('N', 'Noite')], max_length=1, verbose_name='Turno')),
                ('numero', models.PositiveSmallIntegerField(verbose_name='Nº do tempo')),
                ('inicio', models.TimeField(verbose_name='Início')),
                ('fim', models.TimeField(verbose_name='Fim')),
                ('unidade', models.ForeignKey(blank=True, help_text='Em branco = padrão para todas as unidades.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='tempos_aula', to='core.unidade', verbose_name='Unidade')),
            ],
            options={
                'verbose_name': 'Tempo de aula',
                'verbose_name_plural': 'Tempos de aula',
                'db_table': 'harpiadb_horarios_tempo_aula',
                'ordering': ['turno', 'numero'],
            },
        ),
        migrations.CreateModel(
            name='PlanejamentoHorario',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('periodo', models.CharField(help_text='Mesmo texto do período do componente na matriz (ex.: 1º Período, 3º Ano).', max_length=50, verbose_name='Período/série/ano')),
                ('turma_rotulo', models.CharField(blank=True, default='', help_text='Vazio = turma única do período.', max_length=80, verbose_name='Turma')),
                ('turno', models.CharField(choices=[('M', 'Manhã'), ('T', 'Tarde'), ('N', 'Noite')], max_length=1)),
                ('ano_semestre', models.CharField(max_length=20, verbose_name='Período letivo')),
                ('status', models.CharField(choices=[('RASCUNHO', 'Rascunho'), ('FINALIZADO', 'Finalizado')], default='RASCUNHO', max_length=12)),
                ('criado_em', models.DateTimeField(auto_now_add=True)),
                ('atualizado_em', models.DateTimeField(auto_now=True)),
                ('finalizado_em', models.DateTimeField(blank=True, null=True)),
                ('atualizado_por', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('matriz', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='planejamentos_horario', to='courses.curriculummatrix')),
                ('turma', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='planejamentos_horario', to='courses.classgroup', verbose_name='Turma (CAP)')),
                ('unidade', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='planejamentos_horario', to='core.unidade')),
            ],
            options={
                'verbose_name': 'Planejamento de horário',
                'verbose_name_plural': 'Planejamentos de horário',
                'db_table': 'harpiadb_horarios_planejamento',
                'ordering': ['matriz', 'periodo', 'turma_rotulo'],
            },
        ),
        migrations.CreateModel(
            name='HorarioAula',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('dia', models.PositiveSmallIntegerField(choices=[(2, 'Segunda-feira'), (3, 'Terça-feira'), (4, 'Quarta-feira'), (5, 'Quinta-feira'), (6, 'Sexta-feira'), (7, 'Sábado')])),
                ('sala', models.CharField(blank=True, default='', max_length=60, verbose_name='Sala/laboratório')),
                ('componente_matriz', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='horarios', to='courses.matrixcomponent')),
                ('docente', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='horarios_aula', to='professors.professor')),
                ('planejamento', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='aulas', to='horarios.planejamentohorario')),
                ('tempo', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='aulas', to='horarios.tempoaula')),
            ],
            options={
                'verbose_name': 'Aula no horário',
                'verbose_name_plural': 'Aulas no horário',
                'db_table': 'harpiadb_horarios_aula',
                'ordering': ['dia', 'tempo__numero'],
            },
        ),
        migrations.AddConstraint(
            model_name='tempoaula',
            constraint=models.UniqueConstraint(fields=('unidade', 'turno', 'numero'), name='harpia_tempoaula_unico'),
        ),
        migrations.AddConstraint(
            model_name='tempoaula',
            constraint=models.CheckConstraint(condition=models.Q(('fim__gt', models.F('inicio'))), name='harpia_tempoaula_fim_apos_inicio'),
        ),
        migrations.AddConstraint(
            model_name='planejamentohorario',
            constraint=models.UniqueConstraint(fields=('unidade', 'matriz', 'periodo', 'turma_rotulo', 'ano_semestre'), name='harpia_planejamento_unico'),
        ),
        migrations.AddIndex(
            model_name='planejamentohorario',
            index=models.Index(fields=['unidade', 'ano_semestre'], name='harpia_planej_unid_sem_idx'),
        ),
        migrations.AddConstraint(
            model_name='horarioaula',
            constraint=models.UniqueConstraint(fields=('planejamento', 'componente_matriz', 'docente', 'dia', 'tempo'), name='harpia_horarioaula_unica'),
        ),
        migrations.AddIndex(
            model_name='horarioaula',
            index=models.Index(fields=['docente', 'dia'], name='harpia_horarioaula_doc_dia_idx'),
        ),
        migrations.RunPython(semear_tempos_padrao, migrations.RunPython.noop),
    ]
