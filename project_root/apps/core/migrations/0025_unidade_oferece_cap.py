from django.db import migrations, models

# Unidades que já oferecem CAP além do ensino superior.
SIGLAS_COM_CAP = ('ISERJ', 'ISEPAM')


def marcar_unidades_com_cap(apps, schema_editor):
    Unidade = apps.get_model('core', 'Unidade')
    for sigla in SIGLAS_COM_CAP:
        Unidade.objects.using(schema_editor.connection.alias).filter(
            sigla__iexact=sigla
        ).update(oferece_cap=True)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0024_excecao_carga_ingresso_externo'),
    ]

    operations = [
        migrations.AddField(
            model_name='unidade',
            name='oferece_cap',
            field=models.BooleanField(
                default=False,
                help_text=(
                    'Marque quando a unidade também oferece educação básica/técnica (CAP), '
                    'além do ensino superior. Permite escolher a modalidade de cada curso.'
                ),
                verbose_name='Oferece CAP',
            ),
        ),
        migrations.RunPython(marcar_unidades_com_cap, migrations.RunPython.noop),
    ]
